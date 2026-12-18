"""工作台主/子 Agent 协同工具集：全局依赖规划、前置鉴权取 Token、项目级配置与结构化失败诊断。

职责：在工作台多 URL 测试中分析接口依赖顺序、管理项目级写权限开关与测试账号、执行前置鉴权子 Agent
登录/注册取 Token、对用例去重以及对执行失败做精确根因分类与签名对比。
主要依赖：ProjectService、ProjectCatalogService、acceptance.evaluators、infrastructure.targets。
边界：所有账号密码与动态 Token 仅在服务端内存态传递或安全存库，
工具返回值与对话消息中绝不回显明文凭据。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select

from api_agent.acceptance.evaluators import is_mutating_method
from api_agent.acceptance.generators import (
    MAX_CASES_PER_ENDPOINT,
    _valid_body,
    _valid_value_for_schema,
)
from api_agent.acceptance.generators import (
    case_spec_fingerprint as case_spec_fingerprint,
)
from api_agent.acceptance.models import ProjectCase
from api_agent.infrastructure.http import bounded_send
from api_agent.infrastructure.live import invoke_callback
from api_agent.infrastructure.orm import utc_now
from api_agent.infrastructure.privacy import Context
from api_agent.infrastructure.targets import HEADER_NAME, RESERVED_HEADERS, validate_target
from api_agent.projects.catalog_models import ProjectTargetUrl
from api_agent.projects.catalog_schemas import CatalogEndpoint
from api_agent.projects.catalog_service import ProjectCatalogService
from api_agent.projects.schemas import ProjectConfigUpdate, ProjectTestAccountInput
from api_agent.projects.service import ProjectService

if TYPE_CHECKING:
    from api_agent.infrastructure.config import Settings
    from api_agent.infrastructure.database import Database

logger = logging.getLogger(__name__)

DEFAULT_CASES_PER_ENDPOINT = 3
MIN_CASES_PER_ENDPOINT = 1

_CASES_PER_EP_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"每(?:个)?接口[^\d]{0,12}(\d{1,2})\s*(?:条|个)?(?:测试)?用例"),
    re.compile(r"每(?:个)?接口(?:生成|测|跑)?\s*(\d{1,2})\s*(?:条|个)"),
    re.compile(r"(?:生成|准备)\s*(\d{1,2})\s*(?:条|个)(?:测试)?用例"),
    re.compile(r"cases_per_endpoint\s*[:=]\s*(\d{1,2})", re.IGNORECASE),
)

_AUTH_HEADER_NAMES: frozenset[str] = frozenset(
    {"authorization", "token", "x-token", "x-auth-token", "access-token", "x-api-key", "jwt"}
)

_LOGIN_PATH_RE = re.compile(r"/(?:login|signin|sign-in|auth/login|token|authenticate)(?:/|$)", re.I)
_REGISTER_PATH_RE = re.compile(r"/(?:register|signup|sign-up|auth/register)(?:/|$)", re.I)

_CONFIRM_PASSWORD_FIELDS: tuple[str, ...] = (
    "confirmPassword",
    "confirm_password",
    "passwordConfirm",
    "password_confirm",
    "rePassword",
    "re_password",
    "repeatPassword",
    "repeat_password",
    "password2",
)

_PASSWORD_FIELDS: tuple[str, ...] = ("password", "passwd", "pwd")
_TOKEN_FIELD_NAMES: tuple[str, ...] = ("token", "access_token", "accessToken", "jwt", "id_token")

_CONSENT_RE = re.compile(
    r"(?:同意|允许写入|开启写|打开写|批准写入|批准开启|确认开启|确认写入|可以开启|可以写入|授权写入|授权开启|"
    r"没问题|好[的呀吧]|行[啊吧呀]|"
    r"\b(?:yes|ok|okay|agree|enable|allow|confirm)\b)",
    re.IGNORECASE,
)
_DENY_CONSENT_TOKENS: tuple[str, ...] = (
    "不同意",
    "不允许",
    "不要开启",
    "不要写入",
    "不要改",
    "别开启",
    "别写入",
    "禁止写入",
    "禁止修改",
    "只读",
    "拒绝",
    "取消",
    "不批准",
    "不开启",
)

_RAW_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9_.+-])([A-Za-z0-9_.+-]{1,64}@(?:[A-Za-z0-9-]{1,63}\.)+[A-Za-z]{2,24})(?![A-Za-z0-9-])"
)
_RAW_USERNAME_RE = re.compile(
    r"(?:测试账号|账号|用户名|username|account)\s*(?:是|为|[：:=])?\s*[\"']?"
    r"([A-Za-z0-9_.@+-]{2,120})[\"']?",
    re.IGNORECASE,
)
_RAW_PASSWORD_RE = re.compile(
    r"(?:密码|口令|password|passwd|pwd)\s*(?:是|为|[：:=])?\s*[\"']?"
    r"([^\s\"'，。,；;）)]+)[\"']?",
    re.IGNORECASE,
)
_RAW_JWT_RE = re.compile(r"\b(eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{6,})\b")
_REDACTED_PLACEHOLDERS: frozenset[str] = frozenset(
    {"[EMAIL]", "[PHONE]", "[REDACTED]", "[redacted]", "***"}
)


def extract_ephemeral_workbench_credentials(raw_text: str) -> dict[str, str]:
    """从原始用户消息中提取仅存内存的测试账号/密码/Token（绝不写入对话库或发给外部模型）。"""
    text = (raw_text or "").strip()
    if not text:
        return {}
    creds: dict[str, str] = {}
    email_m = _RAW_EMAIL_RE.search(text)
    if email_m:
        creds["identifier"] = email_m.group(1).strip()
        creds["identifier_field"] = "email"
    else:
        user_m = _RAW_USERNAME_RE.search(text)
        if user_m:
            cand = user_m.group(1).strip()
            if cand not in _REDACTED_PLACEHOLDERS:
                creds["identifier"] = cand
                creds["identifier_field"] = "email" if "@" in cand else "username"
    pwd_m = _RAW_PASSWORD_RE.search(text)
    if pwd_m:
        pwd_val = pwd_m.group(1).strip()
        if pwd_val and pwd_val not in _REDACTED_PLACEHOLDERS:
            creds["password"] = pwd_val
    jwt_m = _RAW_JWT_RE.search(text)
    if jwt_m:
        creds["direct_token"] = jwt_m.group(1).strip()
    return creds


def clamp_cases_per_endpoint(raw: Any, default: int = DEFAULT_CASES_PER_ENDPOINT) -> int:
    """将每接口用例数量裁剪到合法区间 ``[MIN_CASES_PER_ENDPOINT, MAX_CASES_PER_ENDPOINT]``。"""
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return default
    return max(MIN_CASES_PER_ENDPOINT, min(MAX_CASES_PER_ENDPOINT, val))


def _has_explicit_no_regen_prohibition(text: str) -> bool:
    """识别明确的否定生成指令（如「不用生成」「不要重新生成」「don't regenerate」）。"""
    compact = re.sub(r"\s+", "", text or "")
    return bool(
        re.search(
            r"(?:无需|不必|不用|不要|别|禁止|不需要|不再|不)(?:再|去|重新|重复|新)?"
            r"(?:生成|刷新|重建|重做|覆盖|替换)",
            compact,
        )
        or re.search(
            r"\b(?:do not|don't|never|without)\s+(?:re)?generat",
            text or "",
            re.I,
        )
    )


def _has_explicit_regeneration_directive(text: str) -> bool:
    """识别显式且未被否定的重生成指令（优先于快捷提示尾部附带的默认「复用已有用例」模板句）。"""
    if not text or _has_explicit_no_regen_prohibition(text):
        return False
    return bool(
        re.search(
            r"(?<![未已没无])(?:重新|再次)(?:生成|重建|刷新)"
            r"(?!\s*(?:接口)?文档|\s*openapi|\s*swagger)"
            r"\s*(?:所有|全部|选中|当前|勾选|这些|该|此|新(?:的)?)?\s*(?:接口)?(?:的)?"
            r"\s*(?:新(?:的)?)?\s*(?:(?:测试)?用例|(?=$|[，,。.；;、\s]|并))|"
            r"(?<![未已没无])(?:重建|刷新)"
            r"\s*(?:所有|全部|选中|当前|勾选|这些|该|此|新(?:的)?)?\s*(?:接口)?(?:的)?"
            r"\s*(?:新(?:的)?)?\s*(?:测试)?用例|"
            r"\bregenerate\s+(?:all\s+|new\s+)?(?:endpoint\s+)?(?:test\s+)?cases?\b",
            text,
            re.I,
        )
    )


def has_reuse_only_case_intent(text: str) -> bool:
    """复用、仅补缺和否定生成的约束优先于同句中的用例数；显式「重新生成」优先于模板复用句。"""
    if _has_explicit_no_regen_prohibition(text):
        return True
    if _has_explicit_regeneration_directive(text):
        return False
    compact = re.sub(r"\s+", "", text or "")
    return bool(
        re.search(
            r"(?:复用|沿用|保留|使用已有|使用现有).{0,10}用例|仅补缺|只补缺|"
            r"(?:仅|只).{0,8}(?:未生成|没有|缺少|无|缺失).{0,6}用例",
            compact,
        )
        or re.search(
            r"\breuse\b.*\bcases?\b",
            text or "",
            re.I,
        )
    )


def extract_explicit_cases_per_endpoint_from_text(text: str) -> int | None:
    """仅识别按接口指定的数量，避免把目标 URL 总数或用例总数当成重建依据。"""
    match = re.search(
        r"(?:每(?:个)?|各)\s*接口\s*(?:各|需|要|先|首次|重新|新|再)*"
        r"(?:生成|准备|创建|设计|设置为|分配|测|跑)?\s*[:：=]?\s*(\d{1,4})\s*"
        r"(?:条|个|(?:测试)?用例)|"
        r"(?:每(?:个)?|各)\s*接口(?:的)?(?:测试)?用例(?:数(?:量)?)?"
        r"\s*(?:设置为|设为|改为|调整为|定为|为|是|[:：=])\s*(\d{1,4})\s*(?:条|个)?|"
        r"cases_per_endpoint\s*[:=]\s*(\d{1,4})\b|"
        r"(\d{1,4})\s+(?:test\s+)?cases?\s+per\s+endpoint\b",
        text or "",
        re.I,
    )
    if not match:
        return None
    return clamp_cases_per_endpoint(next(value for value in match.groups() if value))


def has_explicit_case_generation_intent(text: str) -> bool:
    """只将用户明确提出的生成要求或每接口数量视为重建授权。"""
    if not text or has_reuse_only_case_intent(text):
        return False
    if _has_explicit_regeneration_directive(text):
        return True
    return extract_explicit_cases_per_endpoint_from_text(text) is not None or bool(
        re.search(
            r"(?<![未已没无])(?:重新|再次|先|全部|统一)?(?:生成|重建|刷新)"
            r"(?!\s*(?:接口)?文档|\s*openapi|\s*swagger)"
            r"\s*(?:所有|全部|选中|当前|勾选|这些|该|此|新(?:的)?)?\s*(?:接口)?(?:的)?"
            r"\s*(?:新(?:的)?)?\s*(?:测试)?用例|"
            r"\b(?:re)?generate\s+(?:all\s+|new\s+)?(?:endpoint\s+)?(?:test\s+)?cases?\b",
            text,
            re.I,
        )
    )


def is_bare_confirmation_or_credential_reply(text: str) -> bool:
    """仅允许单纯的确认、继续或凭据回复承接上轮意图。"""
    text = (text or "").strip()
    if not text or has_reuse_only_case_intent(text) or has_explicit_case_generation_intent(text):
        return False
    if any(token in text for token in _DENY_CONSENT_TOKENS):
        return False
    if not re.search(r"[a-zA-Z0-9\u4e00-\u9fff]", text):
        return False
    if re.search(
        r"(?:再测|重测|复测|重新测|测试(?!账号|账户)|测一下|跑一遍|执行接口|\b(?:re)?test\b)",
        text.replace("继续测试", "继续"),
        re.I,
    ):
        return False
    if re.search(
        r"(?:账号|用户名|密码|口令|\b(?:username|password|token|jwt|pwd)\b)\s*[:：=是为]",
        text,
        re.I,
    ):
        return True
    if extract_ephemeral_workbench_credentials(text):
        return True
    return bool(
        re.fullmatch(
            r"(?:[\s,，。.!！、]|请|并|后|好[的吧]?|行|可以|是的?|没问题|确认|同意|允许|授权|"
            r"批准|开启|打开|写入?|权限|操作|自动|注册|登录|创建|测试账号|账号|继续|执行|"
            r"yes|ok(?:ay)?|confirm|continue|proceed|agree|allow)+",
            text.replace("继续测试", "继续"),
            re.I,
        )
    )


def resolve_effective_user_intent_message(
    latest_user_message: str | None, recent_user_messages: list[str] | None = None
) -> str:
    """沿连续确认回溯到最近一条独立指令，不跨过新的任务。"""
    latest = (latest_user_message or "").strip()
    if is_bare_confirmation_or_credential_reply(latest):
        for message in reversed(recent_user_messages or []):
            if message.strip() and not is_bare_confirmation_or_credential_reply(message):
                return message.strip()
    return latest


def parse_cases_per_endpoint(
    args: dict[str, Any],
    settings_context: dict[str, Any] | None = None,
    user_instruction: str = "",
) -> tuple[int, bool]:
    """解析本轮每接口生成用例数：(数量, 是否为本轮显式覆盖)。绝不回写全局默认设置。"""
    if args.get("cases_per_endpoint") is not None:
        return clamp_cases_per_endpoint(args.get("cases_per_endpoint")), True

    text = (user_instruction or "").strip()
    if text:
        for pat in _CASES_PER_EP_PATTERNS:
            m = pat.search(text)
            if m:
                return clamp_cases_per_endpoint(m.group(1)), True

    if isinstance(settings_context, dict):
        raw_cfg = settings_context.get("cases_per_endpoint")
        if raw_cfg is None:
            raw_cfg = settings_context.get("casesPerEndpoint")
        if raw_cfg is not None:
            return clamp_cases_per_endpoint(raw_cfg), False

    return DEFAULT_CASES_PER_ENDPOINT, False


def _endpoint_requires_auth(ep: CatalogEndpoint) -> tuple[bool, str | None, str]:
    """检测接口是否需要鉴权，并推断认证请求头名称与前缀。"""
    for param in ep.parameters:
        if param.location == "header" and param.name.lower() in _AUTH_HEADER_NAMES:
            if param.name.lower() == "authorization":
                return True, "Authorization", "Bearer "
            return True, param.name, ""
    for scheme in ep.auth_schemes:
        header = scheme.strip()
        if header.lower() in _AUTH_HEADER_NAMES and header.lower() != "authorization":
            return True, header, ""
    if ep.auth_required:
        return True, "Authorization", "Bearer "
    return False, None, ""


def _is_login_endpoint(ep: CatalogEndpoint) -> bool:
    if ep.method.upper() != "POST":
        return False
    if _LOGIN_PATH_RE.search(ep.path or ""):
        return True
    summary = (ep.summary or "").lower()
    return "登录" in summary or "login" in summary


def _is_register_endpoint(ep: CatalogEndpoint) -> bool:
    if ep.method.upper() != "POST":
        return False
    if _REGISTER_PATH_RE.search(ep.path or ""):
        return True
    summary = (ep.summary or "").lower()
    return "注册" in summary or "register" in summary


def _normalize_token_prefix(
    header_name: str,
    raw_prefix: Any,
    *,
    catalog_prefix: str | None = None,
) -> str:
    """规范化鉴权头前缀：保留空前缀，为 Authorization 补空格，阻止自定义头误带 Bearer。"""
    is_authz = header_name.strip().lower() == "authorization"
    if raw_prefix is None:
        if catalog_prefix is not None:
            return catalog_prefix
        return "Bearer " if is_authz else ""
    prefix_str = str(raw_prefix)
    if prefix_str == "":
        return ""
    if prefix_str.strip().lower() == "bearer":
        if is_authz:
            return "Bearer "
        if catalog_prefix == "":
            return ""
        return "Bearer "
    return prefix_str


def _infer_token_pointer_from_endpoint(ep: CatalogEndpoint | None) -> str | None:
    """从登录接口响应 Schema 中推断 Token 字段的 JSON Pointer（如 /data/token 或 /token）。"""
    if ep is None:
        return None
    for resp in ep.responses:
        if not (resp.status.isdigit() and 200 <= int(resp.status) < 300):
            continue
        schema = resp.body_schema if isinstance(resp.body_schema, dict) else {}
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        for key in _TOKEN_FIELD_NAMES:
            if key in props:
                return f"/{key}"
        data_schema = props.get("data")
        if isinstance(data_schema, dict):
            nested_props = data_schema.get("properties")
            if isinstance(nested_props, dict):
                for key in _TOKEN_FIELD_NAMES:
                    if key in nested_props:
                        return f"/data/{key}"
    return None


def _infer_identifier_field_from_endpoint(ep: CatalogEndpoint | None, identifier: str = "") -> str:
    """从登录接口请求 Schema / 示例推断账号标识字段名（优先匹配 email/username/account）。"""
    if ep is not None:
        schema = ep.request_schema if isinstance(ep.request_schema, dict) else {}
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        required = list(schema.get("required") or [])
        candidates = [*required, *props.keys()]
        for key in ("email", "username", "account", "phone", "mobile", "userName"):
            if key in candidates:
                return key
        example = ep.request_example if isinstance(ep.request_example, dict) else {}
        for key in ("email", "username", "account", "phone", "mobile", "userName"):
            if key in example:
                return key
    return "email" if "@" in (identifier or "") else "username"


def _infer_catalog_auth_profile(
    endpoints: list[CatalogEndpoint],
) -> tuple[str | None, str | None, CatalogEndpoint | None, CatalogEndpoint | None, str | None]:
    """扫描接口目录推断统一鉴权画像（header/prefix/login/register/token_pointer）。"""
    header_name: str | None = None
    header_prefix: str | None = None
    for ep in endpoints:
        req_auth, h_name, h_prefix = _endpoint_requires_auth(ep)
        if req_auth and h_name:
            header_name = h_name
            header_prefix = h_prefix
            break
    login_ep = next((ep for ep in endpoints if _is_login_endpoint(ep)), None)
    register_ep = next((ep for ep in endpoints if _is_register_endpoint(ep)), None)
    token_pointer = _infer_token_pointer_from_endpoint(login_ep)
    return header_name, header_prefix, login_ep, register_ep, token_pointer


def _summarize_prerequisite_endpoint(
    ep: CatalogEndpoint,
    *,
    kind: str,
    in_selected_scope: bool,
    target_url: str | None,
) -> dict[str, Any]:
    """生成给主 Agent 规划使用的脱敏前置接口摘要（含必填字段、格式约束与预期凭证路径）。"""
    schema = ep.request_schema if isinstance(ep.request_schema, dict) else {}
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    required = [str(f) for f in (schema.get("required") or [])]
    fields_brief: dict[str, dict[str, Any]] = {}
    for fname, fschema in list(props.items())[:12]:
        if not isinstance(fschema, dict):
            continue
        meta: dict[str, Any] = {"type": fschema.get("type") or "string"}
        if fschema.get("format"):
            meta["format"] = fschema["format"]
        if fschema.get("pattern"):
            meta["pattern"] = fschema["pattern"]
        if fschema.get("minLength") is not None:
            meta["minLength"] = fschema["minLength"]
        if fschema.get("maxLength") is not None:
            meta["maxLength"] = fschema["maxLength"]
        fields_brief[str(fname)] = meta
    summary: dict[str, Any] = {
        "kind": kind,
        "endpoint_key": ep.key,
        "method": ep.method,
        "path": ep.path,
        "service_key": ep.service_key or "default",
        "target_url": target_url,
        "summary": ep.summary,
        "in_selected_scope": in_selected_scope,
        "required_fields": required,
        "schema_fields": fields_brief,
    }
    if kind == "login":
        summary["inferred_identifier_field"] = _infer_identifier_field_from_endpoint(ep)
        summary["inferred_token_pointer"] = _infer_token_pointer_from_endpoint(ep)
    return summary


def _extract_token_from_payload(payload: Any, pointer: str | None = None) -> str | None:
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            return None
    if not isinstance(payload, dict):
        return None
    if pointer and pointer.startswith("/"):
        cur: Any = payload
        for part in pointer.strip("/").split("/"):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                cur = None
                break
        if isinstance(cur, str) and cur.strip():
            return cur.strip()
    for key in _TOKEN_FIELD_NAMES:
        val = payload.get(key)
        if isinstance(val, str) and len(val.strip()) >= 8:
            return val.strip()
    for container_key in ("data", "result", "payload"):
        nested = payload.get(container_key)
        if isinstance(nested, dict):
            for key in _TOKEN_FIELD_NAMES:
                val = nested.get(key)
                if isinstance(val, str) and len(val.strip()) >= 8:
                    return val.strip()
    return None


def _summarize_http_auth_response(
    resp: httpx.Response,
    parsed_body: Any,
    *,
    redactor: Context,
) -> dict[str, Any]:
    """提取脱敏后的注册/登录 HTTP 响应诊断要点，帮助主 Agent 定位失败根因。"""
    business_code: Any = None
    business_msg: str | None = None
    top_keys: list[str] = []
    data_keys: list[str] = []
    if isinstance(parsed_body, dict):
        top_keys = [str(k) for k in list(parsed_body.keys())[:10]]
        business_code = parsed_body.get("code")
        raw_msg = (
            parsed_body.get("msg") or parsed_body.get("message") or parsed_body.get("detail") or ""
        )
        if raw_msg:
            business_msg = redactor.text(str(raw_msg))[:240]
        nested = parsed_body.get("data")
        if isinstance(nested, dict):
            data_keys = [str(k) for k in list(nested.keys())[:10]]
        safe_preview = json.dumps(redactor.clean(parsed_body), ensure_ascii=False)[:400]
    else:
        safe_preview = redactor.text(str(parsed_body or resp.text or ""))[:400]
    return {
        "http_status": resp.status_code,
        "business_code": business_code,
        "business_msg": business_msg,
        "response_keys": top_keys,
        "data_keys": data_keys,
        "response_preview": safe_preview,
    }


def _build_login_body(ep: CatalogEndpoint, acct: dict[str, Any]) -> dict[str, Any]:
    """按登录接口契约（Schema + 示例 + 账号配置）构造精确登录请求体。"""
    schema = ep.request_schema if isinstance(ep.request_schema, dict) else {}
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    schema_keys = set(props.keys())

    id_field = str(acct.get("identifier_field") or "").strip()
    identifier = str(acct.get("identifier") or "").strip()
    password = str(acct.get("password") or "")
    extra = acct.get("extra_fields") if isinstance(acct.get("extra_fields"), dict) else {}

    base = _valid_body(ep)
    body: dict[str, Any] = dict(base) if isinstance(base, dict) else {}
    for k, v in extra.items():
        if not schema_keys or k in schema_keys:
            body[k] = v

    # Resolve target identifier field strictly against schema when declared
    target_id_field = ""
    if id_field and (not schema_keys or id_field in schema_keys):
        target_id_field = id_field
    elif "email" in schema_keys:
        target_id_field = "email"
    elif "username" in schema_keys:
        target_id_field = "username"
    elif "account" in schema_keys:
        target_id_field = "account"
    elif "phone" in schema_keys:
        target_id_field = "phone"
    elif id_field in body:
        target_id_field = id_field
    elif "email" in body and "@" in identifier:
        target_id_field = "email"
    elif "username" in body:
        target_id_field = "username"
    elif "account" in body:
        target_id_field = "account"
    else:
        target_id_field = id_field or ("email" if "@" in identifier else "username")

    if identifier:
        body[target_id_field] = identifier

    if password:
        pwd_field = next((k for k in _PASSWORD_FIELDS if k in schema_keys or k in body), "password")
        body[pwd_field] = password

    return body


def _build_register_body(ep: CatalogEndpoint, acct: dict[str, Any]) -> dict[str, Any]:
    """按注册接口契约构造完整合法注册请求体，自动补齐必填字段并同步确认密码字段。"""
    schema = ep.request_schema if isinstance(ep.request_schema, dict) else {}
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    required = list(schema.get("required") or [])

    base = _valid_body(ep)
    body: dict[str, Any] = dict(base) if isinstance(base, dict) else {}
    # Ensure every required schema property has a constraint-compliant default
    for req_field in required:
        if req_field not in body or body[req_field] in (None, ""):
            prop_schema = props.get(req_field) if isinstance(props.get(req_field), dict) else {}
            body[req_field] = _valid_value_for_schema(req_field, prop_schema)

    extra = acct.get("extra_fields") if isinstance(acct.get("extra_fields"), dict) else {}
    for k, v in extra.items():
        if v is not None:
            body[k] = v

    identifier = str(acct.get("identifier") or "").strip()
    id_field = str(acct.get("identifier_field") or "").strip()
    password = str(acct.get("password") or "")

    # Map identifier onto matching register schema field
    if identifier:
        if id_field and id_field in props:
            body[id_field] = identifier
        elif "email" in props and "@" in identifier:
            body["email"] = identifier
        elif "username" in props:
            body["username"] = identifier
        elif "account" in props:
            body["account"] = identifier
        elif id_field:
            body[id_field] = identifier

        # Derive a clean display name if name is required or still holds an example value
        prefix_name = identifier.split("@", 1)[0][:32] or "api_tester"
        if "name" in props and (not body.get("name") or body.get("name") == "接口测试用户"):
            body["name"] = f"测试_{prefix_name}"
        elif "name" not in body and "username" not in body:
            body["name"] = prefix_name

    # Synchronize password AND all confirmPassword aliases so registration never fails mismatch
    if password:
        pwd_field = next((k for k in _PASSWORD_FIELDS if k in props or k in body), "password")
        body[pwd_field] = password
        for confirm_key in _CONFIRM_PASSWORD_FIELDS:
            if confirm_key in props or confirm_key in body:
                body[confirm_key] = password

    return body


def has_explicit_user_consent(text: str) -> bool:
    """判断用户文本是否包含明确开启写权限/授权操作的语义，避免“执行/token/好评”等常见词误触发。"""
    cleaned = (text or "").strip()
    if not cleaned:
        return False
    if any(deny in cleaned for deny in _DENY_CONSENT_TOKENS):
        return False
    return bool(_CONSENT_RE.search(cleaned))


async def inspect_workbench_test_plan(
    database: Database,
    args: dict[str, Any],
    *,
    current_test: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """主 Agent 全局接口分析与规划工具：分析全部选中接口的鉴权/前置依赖、写权限与分阶段执行计划。"""
    ctx_map = current_test if isinstance(current_test, dict) else {}
    project_id = str(args.get("project_id") or ctx_map.get("project_id") or "").strip()
    if not project_id:
        return {
            "error": "project_required",
            "message": "当前为空项目，请先新建项目或导入接口文档。",
        }

    raw_url_ids = args.get("target_url_ids") or ctx_map.get("selected_target_url_ids") or []
    target_url_ids = [str(x).strip() for x in raw_url_ids if str(x).strip()]
    raw_ep_keys = args.get("endpoint_keys") or ctx_map.get("selected_endpoint_keys") or []
    endpoint_keys = [str(k).strip() for k in raw_ep_keys if str(k).strip()]

    async with database.session() as session:
        catalog = await ProjectCatalogService(session).get_catalog(project_id, None)
        t_rows = list(
            (
                await session.scalars(
                    select(ProjectTargetUrl)
                    .where(ProjectTargetUrl.project_id == project_id)
                    .order_by(ProjectTargetUrl.sort_order.asc())
                )
            ).all()
        )
        proj_cfg = await ProjectService(session).get_project_config(project_id)
        case_rows = list(
            (
                await session.scalars(
                    select(ProjectCase).where(
                        ProjectCase.project_id == project_id,
                        ProjectCase.approval_status == "approved",
                    )
                )
            ).all()
        )

    bound_rows = [r for r in t_rows if (r.base_url or "").strip()]
    if not target_url_ids:
        target_url_ids = [r.id for r in bound_rows if r.selected] or [r.id for r in bound_rows]
    selected_targets = [r for r in bound_rows if r.id in set(target_url_ids)]
    selected_services = {r.service_key for r in selected_targets}
    target_url_by_service = {
        r.service_key: str(r.base_url or "").strip() for r in bound_rows if r.base_url
    }

    selected_eps = [
        ep
        for ep in catalog.endpoints
        if (ep.service_key or "default") in selected_services or "default" in selected_services
    ]
    if endpoint_keys:
        ep_set = set(endpoint_keys)
        selected_eps = [ep for ep in selected_eps if ep.key in ep_set]
    selected_key_set = {ep.key for ep in selected_eps}

    auth_endpoints: list[dict[str, Any]] = []
    independent_endpoints: list[str] = []
    write_endpoints: list[str] = []
    all_selected_summary: list[dict[str, Any]] = []
    inferred_auth_header: str | None = None
    inferred_auth_prefix = ""

    for ep in selected_eps:
        req_auth, h_name, h_prefix = _endpoint_requires_auth(ep)
        is_login = _is_login_endpoint(ep)
        is_reg = _is_register_endpoint(ep)
        is_write = is_mutating_method(ep.method) and not is_login
        if req_auth:
            auth_endpoints.append(
                {
                    "endpoint_key": ep.key,
                    "service_key": ep.service_key or "default",
                    "header_name": h_name,
                    "header_prefix": h_prefix,
                }
            )
            if inferred_auth_header is None and h_name:
                inferred_auth_header = h_name
                inferred_auth_prefix = h_prefix
        elif not is_login and not is_reg:
            independent_endpoints.append(ep.key)
        if is_write:
            write_endpoints.append(ep.key)
        all_selected_summary.append(
            {
                "endpoint_key": ep.key,
                "method": ep.method,
                "path": ep.path,
                "service_key": ep.service_key or "default",
                "requires_auth": req_auth,
                "auth_header": h_name,
                "auth_prefix": h_prefix if req_auth else "",
                "is_write": is_write,
                "is_prerequisite_login": is_login,
                "is_prerequisite_register": is_reg,
            }
        )

    selected_login_eps = [ep.key for ep in selected_eps if _is_login_endpoint(ep)]
    catalog_login_objs = [ep for ep in catalog.endpoints if _is_login_endpoint(ep)]
    catalog_register_objs = [ep for ep in catalog.endpoints if _is_register_endpoint(ep)]
    catalog_login_eps = [ep.key for ep in catalog_login_objs]
    catalog_register_eps = [ep.key for ep in catalog_register_objs]

    prerequisite_endpoints: list[dict[str, Any]] = []
    for reg_ep in catalog_register_objs:
        prerequisite_endpoints.append(
            _summarize_prerequisite_endpoint(
                reg_ep,
                kind="register",
                in_selected_scope=reg_ep.key in selected_key_set,
                target_url=target_url_by_service.get(reg_ep.service_key or "default"),
            )
        )
    for log_ep in catalog_login_objs:
        prerequisite_endpoints.append(
            _summarize_prerequisite_endpoint(
                log_ep,
                kind="login",
                in_selected_scope=log_ep.key in selected_key_set,
                target_url=target_url_by_service.get(log_ep.service_key or "default"),
            )
        )

    ready_counts: dict[str, int] = {}
    for row in case_rows:
        if row.endpoint_key in selected_key_set:
            ready_counts[row.endpoint_key] = ready_counts.get(row.endpoint_key, 0) + 1

    has_env_auth = any(bool(r.auth_ref) for r in selected_targets)
    saved_acct = proj_cfg.test_account.model_dump(mode="json") if proj_cfg.test_account else None
    has_valid_token = bool(proj_cfg.has_runtime_token) or has_env_auth
    needs_auth = bool(auth_endpoints) and not has_valid_token
    has_usable_saved_account = bool(
        saved_acct
        and saved_acct.get("identifier")
        and saved_acct.get("has_password")
        and saved_acct.get("status") != "invalid"
    )
    needs_account_from_user = needs_auth and not has_usable_saved_account
    needs_login_scan_approval = needs_auth and not selected_login_eps and bool(catalog_login_eps)
    needs_write_permission = bool(write_endpoints) and not bool(proj_cfg.allow_writes)

    if not auth_endpoints or has_valid_token:
        credential_status = "ready"
    elif needs_login_scan_approval:
        credential_status = "needs_scan_approval"
    elif has_usable_saved_account:
        credential_status = "needs_login_execution"
    else:
        credential_status = "needs_account_or_token"

    execution_phases: list[dict[str, Any]] = []
    if auth_endpoints:
        execution_phases.append(
            {
                "phase": 1,
                "name": "前置鉴权获取凭证（子 Agent 执行登录）",
                "required": not has_valid_token,
                "status": "completed" if has_valid_token else credential_status,
                "tool": "acquire_project_auth_token",
                "prerequisite_endpoints": [p["endpoint_key"] for p in prerequisite_endpoints],
                "target_header": inferred_auth_header,
                "target_prefix": inferred_auth_prefix,
                "detail": (
                    "项目已持有有效运行态凭据，可直接进入阶段 2。"
                    if has_valid_token
                    else (
                        "先指挥子 Agent 调用登录接口（授权时可先自动注册）提取并校验 Token，"
                        f"绑定至请求头 `{inferred_auth_header}`"
                        f"（前缀 `{inferred_auth_prefix}`）后再执行业务接口。"
                    )
                ),
            }
        )
    execution_phases.append(
        {
            "phase": len(execution_phases) + 1,
            "name": "全量接口用例生成与执行（子 Agent 携带凭证执行）",
            "required": True,
            "status": "blocked_by_write_permission" if needs_write_permission else "pending",
            "tool": "run_workbench_collaborative_test",
            "endpoint_count": len(selected_eps),
            "dependent_auth_count": len(auth_endpoints),
            "independent_count": len(independent_endpoints),
            "write_endpoint_count": len(write_endpoints),
        }
    )
    execution_phases.append(
        {
            "phase": len(execution_phases) + 1,
            "name": "主 Agent 失败根因思考、针对性复测与全局总结",
            "required": True,
            "status": "pending",
            "tool": "retry_failed_workbench_endpoints",
            "detail": (
                "检查子 Agent 上报的 failure_diagnostics：区分鉴权失效、写权限拦截、"
                "真实后端缺陷（如堆栈/内部类型泄露）与可修复用例问题，仅对可修复问题复测，收敛后输出总结。"
            ),
        }
    )

    return {
        "project_id": project_id,
        "target_url_count": len(selected_targets),
        "selected_endpoint_count": len(selected_eps),
        "available_targets": [
            {
                "id": r.id,
                "label": r.label,
                "base_url": r.base_url,
                "service_key": r.service_key,
                "service_name": r.service_name,
                "selected": bool(r.selected),
            }
            for r in bound_rows
        ],
        "all_catalog_endpoints": [
            {
                "key": ep.key,
                "service_key": ep.service_key or "default",
                "summary": (ep.summary or "")[:80],
                "selected": ep.key in selected_key_set,
            }
            for ep in catalog.endpoints[:120]
        ],
        "allow_writes": bool(proj_cfg.allow_writes),
        "saved_test_account": saved_acct,
        "has_runtime_token": bool(proj_cfg.has_runtime_token),
        "has_env_auth": has_env_auth,
        "credential_status": credential_status,
        "auth_endpoints": auth_endpoints,
        "independent_endpoints": independent_endpoints,
        "all_selected_endpoints": all_selected_summary,
        "inferred_auth_header": inferred_auth_header,
        "inferred_auth_prefix": inferred_auth_prefix,
        "write_endpoints": write_endpoints,
        "selected_login_endpoints": selected_login_eps,
        "catalog_login_endpoints": catalog_login_eps,
        "catalog_register_endpoints": catalog_register_eps,
        "prerequisite_analysis": {
            "needs_prerequisite_auth": bool(auth_endpoints),
            "credential_status": credential_status,
            "prerequisite_endpoints": prerequisite_endpoints,
            "dependent_endpoints": [a["endpoint_key"] for a in auth_endpoints],
            "independent_endpoints": independent_endpoints,
            "inferred_auth_header": inferred_auth_header,
            "inferred_auth_prefix": inferred_auth_prefix,
        },
        "execution_phases": execution_phases,
        "ready_case_counts": ready_counts,
        "needs_account_from_user": needs_account_from_user,
        "needs_login_scan_approval": needs_login_scan_approval,
        "needs_write_permission_approval": needs_write_permission,
        "ready_to_run_immediately": (
            not needs_account_from_user
            and not needs_login_scan_approval
            and not needs_write_permission
            and credential_status in {"ready", "needs_login_execution"}
        ),
    }


def _match_endpoints_for_target(
    catalog_endpoints: list[CatalogEndpoint], target_service_key: str
) -> list[str]:
    """与前端 ProjectWorkbenchView.matchEndpointsForTarget 保持一致的服务接口匹配规则。"""
    svc = target_service_key or "default"
    exact = [ep.key for ep in catalog_endpoints if (ep.service_key or "default") == svc]
    if exact:
        return exact
    if svc == "default":
        return [ep.key for ep in catalog_endpoints]
    return []


def _resolve_target_ids_fuzzy(
    raw_targets: list[str], bound_rows: list[ProjectTargetUrl]
) -> list[str]:
    """将目标 URL ID、service_key、标签或 base_url 解析为规范的 bound target ID 列表。"""
    resolved: list[str] = []
    seen: set[str] = set()
    for raw in raw_targets:
        token = str(raw or "").strip()
        if not token:
            continue
        low = token.lower().rstrip("/")
        for row in bound_rows:
            candidates = {
                row.id.lower(),
                (row.service_key or "").lower(),
                (row.label or "").lower(),
                (row.service_name or "").lower(),
                (row.base_url or "").strip().lower().rstrip("/"),
            }
            if low in candidates and row.id not in seen:
                seen.add(row.id)
                resolved.append(row.id)
    return resolved


def _resolve_endpoint_keys_fuzzy(
    raw_keys: list[str], catalog_endpoints: list[CatalogEndpoint]
) -> tuple[list[str], list[str]]:
    """解析接口键（支持精确键、大小写不敏感键及仅传 path 匹配），返回 (匹配键, 未匹配项)。"""
    by_exact = {ep.key: ep.key for ep in catalog_endpoints}
    by_lower = {ep.key.lower(): ep.key for ep in catalog_endpoints}
    by_path: dict[str, list[str]] = {}
    for ep in catalog_endpoints:
        p = (ep.path or "").strip().lower()
        if p:
            by_path.setdefault(p, []).append(ep.key)

    matched: list[str] = []
    seen: set[str] = set()
    unmatched: list[str] = []
    for raw in raw_keys:
        token = str(raw or "").strip()
        if not token:
            continue
        found: list[str] = []
        if token in by_exact:
            found = [by_exact[token]]
        elif token.lower() in by_lower:
            found = [by_lower[token.lower()]]
        elif token.lower() in by_path:
            found = list(by_path[token.lower()])
        if found:
            for key in found:
                if key not in seen:
                    seen.add(key)
                    matched.append(key)
        else:
            unmatched.append(token)
    return matched, unmatched


async def sync_workbench_selection_in_db(
    database: Database,
    project_id: str,
    *,
    mode: str = "replace",
    target_url_ids: list[str] | None = None,
    endpoint_keys: list[str] | None = None,
    selected_endpoints_by_url: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    """持久化更新工作台目标 URL 勾选与逐接口取消勾选表，并返回可供前端实时同步的 form_patch。"""
    norm_mode = str(mode or "replace").strip().lower()
    if norm_mode not in {"replace", "add", "remove", "select_all", "clear_all"}:
        norm_mode = "replace"

    async with database.session() as session:
        catalog = await ProjectCatalogService(session).get_catalog(project_id, None)
        t_rows = list(
            (
                await session.scalars(
                    select(ProjectTargetUrl)
                    .where(ProjectTargetUrl.project_id == project_id)
                    .order_by(ProjectTargetUrl.sort_order.asc())
                )
            ).all()
        )
        proj_cfg = await ProjectService(session).get_project_config(project_id)
        bound_rows = [r for r in t_rows if (r.base_url or "").strip()]
        if not bound_rows:
            return {
                "ok": False,
                "error": "target_url_required",
                "message": "当前项目没有已绑定基址的目标 URL，请先在顶部绑定目标地址。",
            }

        ep_keys_for_target: dict[str, list[str]] = {
            r.id: _match_endpoints_for_target(catalog.endpoints, r.service_key) for r in bound_rows
        }
        raw_unchecked = (
            (proj_cfg.workbench_selection or {}).get("unchecked_endpoints_by_url")
            if isinstance(proj_cfg.workbench_selection, dict)
            else {}
        )
        cur_unchecked_map: dict[str, set[str]] = {
            r.id: {str(k) for k in (raw_unchecked.get(r.id) or []) if str(k)}
            if isinstance(raw_unchecked, dict)
            else set()
            for r in bound_rows
        }
        cur_selected_tids: set[str] = {r.id for r in bound_rows if r.selected}
        cur_checked_by_url: dict[str, list[str]] = {
            r.id: (
                [k for k in ep_keys_for_target[r.id] if k not in cur_unchecked_map[r.id]]
                if r.id in cur_selected_tids
                else []
            )
            for r in bound_rows
        }

        resolved_tids = _resolve_target_ids_fuzzy(target_url_ids or [], bound_rows)
        resolved_ep_keys, unmatched_keys = _resolve_endpoint_keys_fuzzy(
            endpoint_keys or [], catalog.endpoints
        )

        if (
            (endpoint_keys or [])
            and not resolved_ep_keys
            and norm_mode in {"replace", "add", "remove"}
        ):
            return {
                "ok": False,
                "error": "endpoint_not_found",
                "unmatched_endpoint_keys": unmatched_keys,
                "available_endpoints": [ep.key for ep in catalog.endpoints[:80]],
                "message": f"未在当前项目目录中匹配到指定接口：{', '.join(unmatched_keys[:8])}",
            }

        next_selected_tids: set[str] = set(cur_selected_tids)
        next_checked_by_url: dict[str, list[str]] = {
            r.id: list(cur_checked_by_url[r.id]) for r in bound_rows
        }

        if norm_mode == "select_all":
            scope_tids = set(resolved_tids) if resolved_tids else {r.id for r in bound_rows}
            for r in bound_rows:
                if r.id in scope_tids:
                    next_selected_tids.add(r.id)
                    next_checked_by_url[r.id] = list(ep_keys_for_target[r.id])
        elif norm_mode == "clear_all":
            scope_tids = set(resolved_tids) if resolved_tids else {r.id for r in bound_rows}
            for r in bound_rows:
                if r.id in scope_tids:
                    next_checked_by_url[r.id] = []
        elif norm_mode == "add":
            ep_set = set(resolved_ep_keys)
            scope_tids = set(resolved_tids) if resolved_tids else {r.id for r in bound_rows}
            if resolved_tids and not ep_set:
                for tid in resolved_tids:
                    next_selected_tids.add(tid)
                    if not next_checked_by_url[tid]:
                        next_checked_by_url[tid] = list(ep_keys_for_target[tid])
            for r in bound_rows:
                if r.id not in scope_tids:
                    continue
                matching = [k for k in ep_keys_for_target[r.id] if k in ep_set]
                if matching:
                    next_selected_tids.add(r.id)
                    existing_set = set(next_checked_by_url[r.id])
                    next_checked_by_url[r.id] = [
                        k for k in ep_keys_for_target[r.id] if k in existing_set or k in ep_set
                    ]
        elif norm_mode == "remove":
            ep_set = set(resolved_ep_keys)
            if resolved_tids and not ep_set:
                for tid in resolved_tids:
                    next_selected_tids.discard(tid)
            else:
                scope_tids = set(resolved_tids) if resolved_tids else {r.id for r in bound_rows}
                for r in bound_rows:
                    if r.id in scope_tids:
                        next_checked_by_url[r.id] = [
                            k for k in next_checked_by_url[r.id] if k not in ep_set
                        ]
        else:  # replace
            if isinstance(selected_endpoints_by_url, dict) and selected_endpoints_by_url:
                next_selected_tids = set()
                explicit_tid_set = set(resolved_tids)
                for r in bound_rows:
                    raw_for_tid = selected_endpoints_by_url.get(r.id)
                    if isinstance(raw_for_tid, list):
                        tid_matched, _ = _resolve_endpoint_keys_fuzzy(
                            [str(k) for k in raw_for_tid], catalog.endpoints
                        )
                        tid_ep_set = set(tid_matched)
                        checked = [k for k in ep_keys_for_target[r.id] if k in tid_ep_set]
                        next_checked_by_url[r.id] = checked
                        if checked or r.id in explicit_tid_set:
                            next_selected_tids.add(r.id)
                    else:
                        next_checked_by_url[r.id] = []
            elif resolved_ep_keys:
                ep_set = set(resolved_ep_keys)
                scope_tids = set(resolved_tids) if resolved_tids else {r.id for r in bound_rows}
                next_selected_tids = set()
                for r in bound_rows:
                    if r.id in scope_tids:
                        checked = [k for k in ep_keys_for_target[r.id] if k in ep_set]
                        next_checked_by_url[r.id] = checked
                        if checked or (resolved_tids and r.id in scope_tids):
                            next_selected_tids.add(r.id)
                    else:
                        next_checked_by_url[r.id] = []
            elif resolved_tids:
                next_selected_tids = set(resolved_tids)
                for r in bound_rows:
                    if r.id in next_selected_tids:
                        if not next_checked_by_url[r.id]:
                            next_checked_by_url[r.id] = list(ep_keys_for_target[r.id])
                    else:
                        next_checked_by_url[r.id] = []

        selected_target_url_ids = [r.id for r in bound_rows if r.id in next_selected_tids]
        unchecked_by_url: dict[str, list[str]] = {}
        selected_by_url: dict[str, list[str]] = {}
        selected_ep_union: list[str] = []
        seen_union: set[str] = set()

        for r in bound_rows:
            r.selected = r.id in next_selected_tids
            checked_set = set(next_checked_by_url[r.id])
            unchecked_by_url[r.id] = [k for k in ep_keys_for_target[r.id] if k not in checked_set]
            if r.selected:
                selected_by_url[r.id] = list(next_checked_by_url[r.id])
                for k in next_checked_by_url[r.id]:
                    if k not in seen_union:
                        seen_union.add(k)
                        selected_ep_union.append(k)

        await ProjectService(session).update_project_config(
            project_id,
            ProjectConfigUpdate(
                workbench_selection={"unchecked_endpoints_by_url": unchecked_by_url}
            ),
        )
        await session.commit()

    form_patch = {
        "action": "selection_updated",
        "project_id": project_id,
        "selected_target_url_ids": selected_target_url_ids,
        "unchecked_endpoints_by_url": unchecked_by_url,
        "selected_endpoint_keys": selected_ep_union,
    }
    return {
        "ok": True,
        "project_id": project_id,
        "mode": norm_mode,
        "selected_target_url_ids": selected_target_url_ids,
        "selected_endpoint_keys": selected_ep_union,
        "selected_endpoints_by_url": selected_by_url,
        "unchecked_endpoints_by_url": unchecked_by_url,
        "unmatched_endpoint_keys": unmatched_keys,
        "matched_targets": [
            {
                "id": r.id,
                "label": r.label,
                "base_url": r.base_url,
                "service_key": r.service_key,
            }
            for r in bound_rows
            if r.id in next_selected_tids
        ],
        "message": (
            f"已同步更新工作台勾选状态：当前已勾选 {len(selected_target_url_ids)} 个目标 URL、"
            f"共 {len(selected_ep_union)} 个接口。"
        ),
        "form_patch": form_patch,
    }


async def update_workbench_selection_tool(
    database: Database,
    args: dict[str, Any],
    *,
    current_test: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """工作台 UI 勾选同步工具：持久化并实时同步前端目标 URL 与逐接口勾选框状态。"""
    ctx_map = current_test if isinstance(current_test, dict) else {}
    project_id = str(args.get("project_id") or ctx_map.get("project_id") or "").strip()
    if not project_id:
        return {"ok": False, "error": "project_required", "message": "未找到当前项目 ID"}

    raw_tids = args.get("target_url_ids")
    target_url_ids = (
        [str(x).strip() for x in raw_tids if str(x).strip()] if isinstance(raw_tids, list) else None
    )
    raw_eps = args.get("endpoint_keys")
    endpoint_keys = (
        [str(x).strip() for x in raw_eps if str(x).strip()] if isinstance(raw_eps, list) else None
    )
    raw_by_url = args.get("selected_endpoints_by_url")
    by_url = raw_by_url if isinstance(raw_by_url, dict) else None

    return await sync_workbench_selection_in_db(
        database,
        project_id,
        mode=str(args.get("mode") or "replace"),
        target_url_ids=target_url_ids,
        endpoint_keys=endpoint_keys,
        selected_endpoints_by_url=by_url,
    )


async def set_project_allow_writes_tool(
    database: Database,
    args: dict[str, Any],
    *,
    current_test: dict[str, Any] | None = None,
    latest_user_message: str = "",
) -> dict[str, Any]:
    """在获得用户明确同意后持久化修改当前项目的「允许写入」权限，并实时同步前端顶栏开关。"""
    ctx_map = current_test if isinstance(current_test, dict) else {}
    project_id = str(args.get("project_id") or ctx_map.get("project_id") or "").strip()
    if not project_id:
        return {"ok": False, "error": "project_required", "message": "未找到当前项目 ID"}

    desired = bool(args.get("allow_writes", False))
    user_confirmed = bool(args.get("user_confirmed", False))
    if desired and (not user_confirmed or not has_explicit_user_consent(latest_user_message)):
        return {
            "ok": False,
            "error": "user_confirmation_required",
            "message": (
                "开启项目「允许写入」权限必须先向用户说明涉及的写接口风险并获得用户明确同意，"
                "不可未经用户回复确认直接开启。"
            ),
        }

    async with database.session() as session:
        cfg = await ProjectService(session).update_project_config(
            project_id, ProjectConfigUpdate(allow_writes=desired)
        )
    return {
        "ok": True,
        "project_id": project_id,
        "allow_writes": cfg.allow_writes,
        "message": (
            "已获得授权并开启当前项目「允许写入」权限（已持久化为项目配置）。"
            if cfg.allow_writes
            else "已关闭当前项目「允许写入」权限。"
        ),
        "form_patch": {
            "action": "project_config_updated",
            "project_id": project_id,
            "allow_writes": cfg.allow_writes,
        },
    }


async def save_project_test_account_tool(
    database: Database,
    args: dict[str, Any],
    *,
    current_test: dict[str, Any] | None = None,
    ephemeral_creds: dict[str, str] | None = None,
) -> dict[str, Any]:
    """保存或更新项目级测试账号配置（结合接口目录自动推断鉴权头、前缀与登录字段，以后自动复用）。"""
    ctx_map = current_test if isinstance(current_test, dict) else {}
    project_id = str(args.get("project_id") or ctx_map.get("project_id") or "").strip()
    if not project_id:
        return {"ok": False, "error": "project_required", "message": "未找到当前项目 ID"}

    creds_map = ephemeral_creds if isinstance(ephemeral_creds, dict) else {}
    raw_identifier = str(
        args.get("identifier") or args.get("email") or args.get("username") or ""
    ).strip()
    if (not raw_identifier or raw_identifier in _REDACTED_PLACEHOLDERS) and creds_map.get(
        "identifier"
    ):
        identifier = str(creds_map["identifier"]).strip()
    else:
        identifier = raw_identifier

    raw_password = args.get("password")
    pwd_str = str(raw_password).strip() if raw_password is not None else ""
    if (not pwd_str or pwd_str in _REDACTED_PLACEHOLDERS) and creds_map.get("password"):
        password: Any = str(creds_map["password"])
    else:
        password = raw_password

    if not identifier:
        return {
            "ok": False,
            "error": "identifier_required",
            "message": "请提供测试账号标识（例如邮箱或用户名）。",
        }

    catalog_header: str | None = None
    catalog_prefix: str | None = None
    catalog_login_ep: CatalogEndpoint | None = None
    catalog_reg_ep: CatalogEndpoint | None = None
    catalog_token_ptr: str | None = None
    async with database.session() as session:
        try:
            catalog = await ProjectCatalogService(session).get_catalog(project_id, None)
            (
                catalog_header,
                catalog_prefix,
                catalog_login_ep,
                catalog_reg_ep,
                catalog_token_ptr,
            ) = _infer_catalog_auth_profile(catalog.endpoints)
        except Exception:  # noqa: BLE001 - 无目录时退回默认推断
            pass

        inferred_id_field = _infer_identifier_field_from_endpoint(catalog_login_ep, identifier)
        id_field = (
            str(args.get("identifier_field") or inferred_id_field).strip() or inferred_id_field
        )

        raw_header = str(args.get("token_header_name") or "").strip()
        resolved_header = raw_header or catalog_header or "Authorization"
        resolved_prefix = _normalize_token_prefix(
            resolved_header,
            args.get("token_prefix"),
            catalog_prefix=(
                catalog_prefix
                if (catalog_header and resolved_header.lower() == catalog_header.lower())
                else None
            ),
        )
        selected_ep_keys = set(ctx_map.get("selected_endpoint_keys") or [])
        auto_login_key = (
            catalog_login_ep.key
            if (
                catalog_login_ep is not None
                and (not selected_ep_keys or catalog_login_ep.key in selected_ep_keys)
            )
            else None
        )
        resolved_login_key = str(args.get("login_endpoint_key") or "").strip() or auto_login_key
        resolved_reg_key = str(args.get("register_endpoint_key") or "").strip() or (
            catalog_reg_ep.key if catalog_reg_ep else None
        )
        resolved_token_ptr = str(args.get("token_pointer") or "").strip() or catalog_token_ptr

        extra = args.get("extra_fields") if isinstance(args.get("extra_fields"), dict) else {}
        explicit_source = str(args.get("source") or "").strip().lower()
        used_ephemeral_user_creds = bool(
            creds_map.get("identifier") and identifier == str(creds_map["identifier"]).strip()
        )
        raw_note = str(args.get("note") or "项目级测试账号").strip()[:300]
        if explicit_source in {"user", "agent"}:
            acct_source = explicit_source
        elif used_ephemeral_user_creds:
            acct_source = "user"
        elif any(
            kw in f"{identifier} {raw_note}".lower()
            for kw in ("autotest", "自动注册", "自动创建", "agent")
        ):
            acct_source = "agent"
        else:
            acct_source = "user"
        acct_input = ProjectTestAccountInput(
            source="agent" if acct_source == "agent" else "user",
            identifier_field=id_field,
            identifier=identifier,
            password=str(password) if password is not None else None,
            extra_fields=extra,
            login_endpoint_key=resolved_login_key,
            register_endpoint_key=resolved_reg_key,
            token_header_name=resolved_header,
            token_prefix=resolved_prefix,
            token_pointer=resolved_token_ptr,
            status="unverified",
            note=raw_note,
            set_active=True,
        )
        cfg = await ProjectService(session).update_project_config(
            project_id, ProjectConfigUpdate(test_account=acct_input)
        )
    return {
        "ok": True,
        "project_id": project_id,
        "test_account": cfg.test_account.model_dump(mode="json") if cfg.test_account else None,
        "message": (
            f"已将测试账号「{identifier}」保存为当前项目级配置"
            f"（标识字段 `{id_field}`，鉴权头 `{resolved_header}`，前缀 `{resolved_prefix}`）。"
        ),
        "form_patch": {
            "action": "project_config_updated",
            "project_id": project_id,
            "allow_writes": cfg.allow_writes,
        },
    }


async def acquire_project_auth_token_tool(
    database: Database,
    settings: Settings,
    args: dict[str, Any],
    *,
    current_test: dict[str, Any] | None = None,
    on_status: Callable[[str, str], Awaitable[None] | None] | None = None,
    ephemeral_creds: dict[str, str] | None = None,
) -> dict[str, Any]:
    """子 Agent 前置鉴权执行工具：按契约执行注册（按需）与登录获取 Token 并绑定运行态。"""
    ctx_map = current_test if isinstance(current_test, dict) else {}
    project_id = str(args.get("project_id") or ctx_map.get("project_id") or "").strip()
    if not project_id:
        return {"ok": False, "error": "project_required", "message": "未找到当前项目 ID"}

    creds_map = ephemeral_creds if isinstance(ephemeral_creds, dict) else {}
    allow_full_scan = bool(args.get("allow_full_catalog_scan", False))
    create_account_if_needed = bool(args.get("create_account_if_needed", False))
    explicit_login_key = str(args.get("login_endpoint_key") or "").strip()

    async with database.session() as session:
        catalog = await ProjectCatalogService(session).get_catalog(project_id, None)
        t_rows = list(
            (
                await session.scalars(
                    select(ProjectTargetUrl)
                    .where(ProjectTargetUrl.project_id == project_id)
                    .order_by(ProjectTargetUrl.sort_order.asc())
                )
            ).all()
        )
        raw_cfg = await ProjectService(session).get_raw_project_config(project_id)

    acct = (
        dict(raw_cfg.test_account_json)
        if raw_cfg is not None and isinstance(raw_cfg.test_account_json, dict)
        else {}
    )
    (
        catalog_header,
        catalog_prefix,
        _catalog_login_ep,
        catalog_reg_ep,
        catalog_token_ptr,
    ) = _infer_catalog_auth_profile(catalog.endpoints)

    raw_direct = str(args.get("direct_token") or "").strip()
    if (not raw_direct or raw_direct in _REDACTED_PLACEHOLDERS) and creds_map.get("direct_token"):
        direct_token = str(creds_map["direct_token"]).strip()
    else:
        direct_token = "" if raw_direct in _REDACTED_PLACEHOLDERS else raw_direct
    inferred_header = (
        str(args.get("token_header_name") or "").strip()
        or str(acct.get("token_header_name") or "").strip()
        or catalog_header
        or "Authorization"
    )
    if not HEADER_NAME.fullmatch(inferred_header) or inferred_header.lower() in RESERVED_HEADERS:
        return {
            "ok": False,
            "error": "invalid_token_header_name",
            "message": f"非法的鉴权请求头名称：{inferred_header}",
        }
    raw_prefix_arg = (
        args.get("token_prefix")
        if args.get("token_prefix") is not None
        else acct.get("token_prefix")
    )
    inferred_prefix = _normalize_token_prefix(
        inferred_header,
        raw_prefix_arg,
        catalog_prefix=(
            catalog_prefix
            if (catalog_header and inferred_header.lower() == catalog_header.lower())
            else None
        ),
    )
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in inferred_prefix):
        return {
            "ok": False,
            "error": "invalid_token_prefix",
            "message": "鉴权前缀不可包含控制字符",
        }

    if direct_token:
        async with database.session() as session:
            await ProjectService(session).save_project_runtime_auth(
                project_id,
                {
                    "header_name": inferred_header,
                    "prefix": inferred_prefix,
                    "token": direct_token,
                    "acquired_at": utc_now().isoformat(),
                    "source": "user_provided",
                },
                account_status="valid",
            )
        return {
            "ok": True,
            "subagent_role": "auth_subagent",
            "has_token": True,
            "header_name": inferred_header,
            "token_prefix": inferred_prefix,
            "message": (
                f"已保存用户提供的鉴权凭据（注入头 `{inferred_header}`，"
                f"前缀 `{inferred_prefix}`），可立即进入阶段 2 测试受保护接口。"
            ),
        }

    # Locate login endpoint (respecting full-catalog scan approval boundary)
    selected_ep_keys = set(ctx_map.get("selected_endpoint_keys") or [])
    candidate_pool = (
        list(catalog.endpoints)
        if allow_full_scan or not selected_ep_keys
        else [ep for ep in catalog.endpoints if ep.key in selected_ep_keys]
    )
    login_ep: CatalogEndpoint | None = None
    if explicit_login_key:
        login_ep = next((ep for ep in catalog.endpoints if ep.key == explicit_login_key), None)
    if login_ep is None and acct.get("login_endpoint_key"):
        saved_key = str(acct["login_endpoint_key"])
        if allow_full_scan or not selected_ep_keys or saved_key in selected_ep_keys:
            login_ep = next((ep for ep in catalog.endpoints if ep.key == saved_key), None)
    if login_ep is None:
        login_ep = next((ep for ep in candidate_pool if _is_login_endpoint(ep)), None)

    if login_ep is None:
        full_logins = [ep.key for ep in catalog.endpoints if _is_login_endpoint(ep)]
        if full_logins and not allow_full_scan:
            return {
                "ok": False,
                "error": "login_scan_approval_required",
                "catalog_login_endpoints": full_logins,
                "message": (
                    "当前勾选的接口中不包含登录接口，但项目全量目录中检测到登录接口候选；"
                    "请先询问用户是否批准扫描全部接口以定位登录接口并登录获取 JWT。"
                ),
            }
        return {
            "ok": False,
            "error": "login_endpoint_not_found",
            "message": (
                "项目接口目录中未发现登录接口，请直接向用户询问测试用 JWT/Token 或登录路径。"
            ),
        }

    if not acct.get("identifier") or not acct.get("password"):
        return {
            "ok": False,
            "error": "test_account_required",
            "login_endpoint_key": login_ep.key,
            "login_schema_required": list((login_ep.request_schema or {}).get("required") or []),
            "message": (
                f"已找到前置登录接口 `{login_ep.key}`，但当前项目尚未保存可用测试账号；"
                "请先询问用户提供测试账号或授权创建测试账号。"
            ),
        }

    # Resolve target URL matching login_ep's service_key
    bound_rows = [r for r in t_rows if (r.base_url or "").strip()]
    target_row = next(
        (r for r in bound_rows if r.service_key == (login_ep.service_key or "default")), None
    ) or (bound_rows[0] if bound_rows else None)
    if target_row is None or not target_row.base_url:
        return {
            "ok": False,
            "error": "target_url_required",
            "message": "登录接口所属服务尚未绑定目标 URL，请先在工作台顶部绑定服务地址。",
        }

    parsed = urlsplit(target_row.base_url.strip())
    origin = f"{parsed.scheme}://{parsed.netloc}"
    base_prefix = parsed.path.rstrip("/")
    allowed_origins = list(settings.target_allowed_origins)

    redactor = Context([str(acct.get("password") or "")])
    register_attempt: dict[str, Any] | None = None
    register_note = ""

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(15.0),
        trust_env=settings.trust_system_proxy,
        follow_redirects=False,
    ) as http_client:
        if create_account_if_needed:
            reg_ep = None
            if acct.get("register_endpoint_key"):
                reg_ep = next(
                    (ep for ep in catalog.endpoints if ep.key == acct["register_endpoint_key"]),
                    None,
                )
            if reg_ep is None:
                reg_ep = catalog_reg_ep or next(
                    (ep for ep in catalog.endpoints if _is_register_endpoint(ep)), None
                )
            if reg_ep is not None:
                if on_status is not None:
                    await invoke_callback(
                        on_status,
                        "testing",
                        f"子 Agent 正在调用注册接口 {reg_ep.key} 创建测试账号",
                    )
                reg_path = f"{base_prefix}{reg_ep.path}" if base_prefix else reg_ep.path
                reg_url = f"{origin}{reg_path}"
                reg_body = _build_register_body(reg_ep, acct)
                try:
                    validate_target(reg_url, allowed_origins)
                    reg_req = http_client.build_request(
                        "POST",
                        reg_url,
                        headers={"Content-Type": "application/json"},
                        json=reg_body,
                    )
                    reg_resp = await bounded_send(http_client, reg_req, max_bytes=262_144)
                    try:
                        reg_parsed = reg_resp.json()
                    except Exception:  # noqa: BLE001
                        reg_parsed = reg_resp.text
                    register_attempt = {
                        "endpoint_key": reg_ep.key,
                        "request_fields_sent": sorted(reg_body.keys()),
                        **_summarize_http_auth_response(reg_resp, reg_parsed, redactor=redactor),
                    }
                    b_msg = register_attempt.get("business_msg") or ""
                    register_note = (
                        f"已通过 `{reg_ep.key}` 尝试注册（HTTP {reg_resp.status_code}"
                        + (f"，响应：{b_msg}" if b_msg else "")
                        + "）。"
                    )
                except Exception as exc:  # noqa: BLE001
                    register_attempt = {
                        "endpoint_key": reg_ep.key,
                        "error": redactor.text(str(exc))[:240],
                    }
                    register_note = (
                        f"注册调用异常（{redactor.text(str(exc))[:120]}），继续尝试登录。"
                    )

        # Execute login request via Sub-Agent
        if on_status is not None:
            await invoke_callback(
                on_status,
                "testing",
                f"子 Agent 正在执行前置登录接口 {login_ep.key} 获取 Token",
            )
        login_path = f"{base_prefix}{login_ep.path}" if base_prefix else login_ep.path
        login_url = f"{origin}{login_path}"
        login_body = _build_login_body(login_ep, acct)
        try:
            validate_target(login_url, allowed_origins)
            login_req = http_client.build_request(
                "POST",
                login_url,
                headers={"Content-Type": "application/json"},
                json=login_body,
            )
            login_resp = await bounded_send(http_client, login_req, max_bytes=262_144)
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "subagent_role": "auth_subagent",
                "error": "login_request_failed",
                "login_endpoint_key": login_ep.key,
                "register_attempt": register_attempt,
                "message": f"调用登录接口 `{login_ep.key}` 失败：{redactor.text(str(exc))[:240]}",
            }

    http_status = login_resp.status_code
    resp_body: Any = None
    try:
        resp_body = login_resp.json()
    except Exception:  # noqa: BLE001
        resp_body = login_resp.text

    effective_pointer = (
        acct.get("token_pointer")
        or _infer_token_pointer_from_endpoint(login_ep)
        or catalog_token_ptr
    )
    token = _extract_token_from_payload(resp_body, effective_pointer)
    if not token:
        for hdr_key in ("authorization", "token", "x-token", "x-auth-token"):
            hdr_val = login_resp.headers.get(hdr_key)
            if hdr_val and hdr_val.strip():
                token = hdr_val.strip().removeprefix("Bearer ").removeprefix("bearer ").strip()
                break

    if token and len(token) >= 4:
        redactor.redactor.secrets = tuple(
            sorted({*redactor.redactor.secrets, token}, key=len, reverse=True)
        )
    login_diag = _summarize_http_auth_response(login_resp, resp_body, redactor=redactor)

    if not token:
        async with database.session() as session:
            await ProjectService(session).save_project_runtime_auth(
                project_id, None, account_status="invalid"
            )
        diag_msg = login_diag.get("business_msg") or login_diag.get("response_preview") or ""
        return {
            "ok": False,
            "subagent_role": "auth_subagent",
            "error": "account_invalid",
            "http_status": http_status,
            "login_endpoint_key": login_ep.key,
            "request_fields_sent": sorted(login_body.keys()),
            "login_schema_required": list((login_ep.request_schema or {}).get("required") or []),
            "response_code": login_diag.get("business_code"),
            "response_msg": login_diag.get("business_msg"),
            "response_keys": login_diag.get("response_keys"),
            "data_keys": login_diag.get("data_keys"),
            "response_preview": login_diag.get("response_preview"),
            "register_attempt": register_attempt,
            "message": (
                f"{register_note}子 Agent 调用登录接口 `{login_ep.key}`（HTTP {http_status}）"
                "未能提取到有效 JWT/Token"
                + (f"（服务端返回：{diag_msg[:180]}）" if diag_msg else "")
                + "；请先根据响应详情分析原因或向用户确认可用测试账号，"
                "不要在无有效 Token 时盲目执行受保护接口。"
            ),
        }

    # Persist valid runtime auth + login_endpoint_key onto project config
    resolved_id_field = _infer_identifier_field_from_endpoint(
        login_ep, str(acct.get("identifier") or "")
    )
    acct["identifier_field"] = str(acct.get("identifier_field") or resolved_id_field)
    acct["login_endpoint_key"] = login_ep.key
    acct["token_header_name"] = inferred_header
    acct["token_prefix"] = inferred_prefix
    acct["token_pointer"] = effective_pointer
    acct["status"] = "valid"
    acct_source = (
        "agent"
        if (create_account_if_needed or str(acct.get("source") or "").strip().lower() == "agent")
        else "user"
    )
    async with database.session() as session:
        svc = ProjectService(session)
        await svc.update_project_config(
            project_id,
            ProjectConfigUpdate(
                test_account=ProjectTestAccountInput(
                    id=str(acct.get("id") or "").strip() or None,
                    source=acct_source,
                    identifier_field=str(acct.get("identifier_field") or "email"),
                    identifier=str(acct.get("identifier") or ""),
                    password=acct.get("password"),
                    extra_fields=acct.get("extra_fields") or {},
                    login_endpoint_key=login_ep.key,
                    register_endpoint_key=acct.get("register_endpoint_key")
                    or (catalog_reg_ep.key if catalog_reg_ep else None),
                    token_header_name=inferred_header,
                    token_prefix=inferred_prefix,
                    token_pointer=effective_pointer,
                    status="valid",
                    note=str(acct.get("note") or ""),
                    set_active=True,
                )
            ),
        )
        cfg_after = await svc.save_project_runtime_auth(
            project_id,
            {
                "header_name": inferred_header,
                "prefix": inferred_prefix,
                "token": token,
                "acquired_at": utc_now().isoformat(),
                "source_url": target_row.base_url,
                "source_origin": origin,
                "service_key": login_ep.service_key or target_row.service_key or "default",
                "login_endpoint_key": login_ep.key,
            },
            account_status="valid",
        )
    return {
        "ok": True,
        "subagent_role": "auth_subagent",
        "has_token": True,
        "token_extracted": True,
        "http_status": http_status,
        "login_endpoint_key": login_ep.key,
        "service_key": login_ep.service_key or target_row.service_key or "default",
        "header_name": inferred_header,
        "token_prefix": inferred_prefix,
        "token_pointer": effective_pointer,
        "register_attempt": register_attempt,
        "message": (
            f"{register_note}子 Agent 已通过前置接口 `{login_ep.key}` 成功登录获取 JWT，"
            f"并自动绑定至本项目请求头 `{inferred_header}`"
            + (
                f"（前缀 `{inferred_prefix}`）"
                if inferred_prefix
                else "（无 Bearer 前缀，裸 Token 直传）"
            )
            + "，现可进入阶段 2 测试其余接口。"
        ),
        "form_patch": {
            "action": "project_config_updated",
            "project_id": project_id,
            "allow_writes": cfg_after.allow_writes,
        },
    }


def diagnose_execution_failures(url_summaries: list[dict[str, Any]]) -> dict[str, Any]:
    """子 Agent 上报的结构化失败诊断摘要（区分鉴权、写权限、后端泄露缺陷与可复测问题）。"""
    failed_endpoints: list[dict[str, Any]] = []
    needs_auth_endpoints: list[str] = []
    write_blocked_endpoints: list[str] = []
    real_defect_endpoints: list[str] = []
    retryable_case_endpoints: list[str] = []
    sig_parts: list[str] = []

    for u in url_summaries or []:
        t_url = str(u.get("base_url") or "")
        t_label = str(u.get("label") or "")
        for ep in u.get("endpoints") or []:
            ek = str(ep.get("endpoint_key") or "")
            passed = int(ep.get("passed") or 0)
            failed = int(ep.get("failed") or 0)
            skipped = int(ep.get("skipped") or 0)
            cases_list = ep.get("cases") or []
            total = len(cases_list)

            if failed == 0 and skipped == 0:
                continue

            # 仅对失败/跳过接口构造诊断签名，确保全量运行与失败子集复测的签名可比、不会误判变化。
            sig_parts.append(f"{t_url}|{ek}:{passed}/{total}:{failed}:{skipped}")

            has_write_block = False
            has_auth_fail = False
            has_transport_fail = False
            has_leak_defect = False
            has_other_assertion_fail = False
            sample_msgs: list[str] = []
            http_statuses: list[int] = []

            for c in cases_list:
                c_status = str(c.get("status") or "")
                c_category = str(c.get("category") or "")
                h_st = c.get("http_status")
                if isinstance(h_st, int):
                    http_statuses.append(h_st)
                for rd in [c, *(c.get("rounds") or [])]:
                    err_k = str(rd.get("error_kind") or "").lower()
                    if err_k == "write_not_allowed":
                        has_write_block = True
                    if (
                        err_k
                        in {
                            "request_failed",
                            "timeout",
                            "request_timeout",
                            "target_rejected",
                            "invalid_url",
                            "connection_error",
                            "plan_rejected",
                        }
                        or "timeout" in err_k
                    ):
                        has_transport_fail = True
                    rd_failed = c_status == "failed" or str(rd.get("status") or "") == "failed"
                    if rd_failed and c_category != "auth" and rd.get("http_status") in {401, 403}:
                        has_auth_fail = True
                    for a in rd.get("assertions") or []:
                        if a.get("passed") is False:
                            a_kind = str(a.get("kind") or "")
                            msg = str(a.get("message") or "")
                            actual_txt = str(a.get("actual") or "")
                            combined = f"{msg} {actual_txt}".lower()
                            if a_kind == "transport":
                                has_transport_fail = True
                            elif a_kind == "no_stacktrace_leak":
                                has_leak_defect = True
                            elif any(
                                kw in combined
                                for kw in ("401", "未登录", "token", "unauthorized", "jwt", "鉴权")
                            ):
                                has_auth_fail = True
                            else:
                                has_other_assertion_fail = True
                            short_msg = msg[:160]
                            if short_msg and short_msg not in sample_msgs and len(sample_msgs) < 3:
                                sample_msgs.append(short_msg)

            if has_auth_fail:
                root_cause = "auth_needed"
                if ek not in needs_auth_endpoints:
                    needs_auth_endpoints.append(ek)
            elif has_write_block and failed == 0:
                root_cause = "write_permission_blocked"
                if ek not in write_blocked_endpoints:
                    write_blocked_endpoints.append(ek)
            elif has_transport_fail:
                root_cause = "transport_or_service_unreachable"
            elif has_leak_defect and not has_other_assertion_fail:
                root_cause = "backend_security_or_error_leak"
                if ek not in real_defect_endpoints:
                    real_defect_endpoints.append(ek)
            elif any(s >= 500 for s in http_statuses):
                root_cause = "server_5xx_or_case_issue"
                if ek not in retryable_case_endpoints:
                    retryable_case_endpoints.append(ek)
            else:
                root_cause = "case_or_assertion_mismatch"
                if ek not in retryable_case_endpoints:
                    retryable_case_endpoints.append(ek)

            failed_endpoints.append(
                {
                    "target_label": t_label,
                    "target_url": t_url,
                    "endpoint_key": ek,
                    "passed": passed,
                    "total": total,
                    "failed": failed,
                    "skipped": skipped,
                    "http_statuses": sorted(set(http_statuses)),
                    "root_cause": root_cause,
                    "sample_messages": sample_msgs,
                }
            )

    sig_digest = hashlib.sha256("\n".join(sorted(sig_parts)).encode("utf-8")).hexdigest()[:16]
    return {
        "has_failures_or_skips": bool(failed_endpoints),
        "failed_endpoint_count": len(failed_endpoints),
        "needs_auth_endpoints": needs_auth_endpoints,
        "write_blocked_endpoints": write_blocked_endpoints,
        "real_defect_endpoints": real_defect_endpoints,
        "retryable_case_endpoints": retryable_case_endpoints,
        "failed_endpoints": failed_endpoints[:24],
        "failure_signature": sig_digest,
    }

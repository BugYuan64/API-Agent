"""工作台主/子 Agent 协同编排：逐接口流式用例生成子 Agent、协同测试执行、失败定向复测与精炼总结。

职责：向助手工具注册表提供工作台专属工具定义，编排用例生成子 Agent（逐接口实时状态推送与指纹去重）、
启动受控多 URL 验收执行并同步前端勾选状态，在失败时提供定向补测入口与结构化总结。
主要依赖：AcceptanceRunManager、acceptance.workbench_collab、acceptance.generators、TestSkillService。
边界：严禁修改代码外持久化凭据或绕过写权限门禁；单次执行用例 ID 列表按契约上限（200）裁剪保护。
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError
from sqlalchemy import select

from api_agent.acceptance.generators import (
    _concrete_path,
    _is_sse_endpoint,
    build_deterministic_drafts,
    select_balanced_drafts,
)
from api_agent.acceptance.models import ProjectCase, ProjectCaseVersion
from api_agent.acceptance.schemas import (
    AcceptanceBudget,
    AcceptanceRunCreate,
    CaseRequestSpec,
    TestCategory,
)
from api_agent.acceptance.skills import TestSkillService
from api_agent.acceptance.workbench_collab import (
    DEFAULT_CASES_PER_ENDPOINT,
    case_spec_fingerprint,
    clamp_cases_per_endpoint,
    diagnose_execution_failures,
    extract_explicit_cases_per_endpoint_from_text,
    has_explicit_case_generation_intent,
    parse_cases_per_endpoint,
    resolve_effective_user_intent_message,
    sync_workbench_selection_in_db,
)
from api_agent.execution.schemas import Assertion
from api_agent.infrastructure.live import await_task_done, invoke_callback
from api_agent.infrastructure.orm import new_id, utc_now
from api_agent.infrastructure.privacy import Context
from api_agent.llm.schemas import (
    ChatCompletionRequest,
    ChatMessage,
    FunctionDefinition,
    ToolDefinition,
)
from api_agent.projects.catalog_models import ProjectTargetUrl
from api_agent.projects.catalog_schemas import CatalogEndpoint
from api_agent.projects.catalog_service import ProjectCatalogService
from api_agent.projects.models import ProjectConfig

if TYPE_CHECKING:
    from api_agent.acceptance.runner import AcceptanceRunManager
    from api_agent.agent.service import AgentService
    from api_agent.infrastructure.database import Database

logger = logging.getLogger(__name__)


CASE_GENERATOR_SUBAGENT_PROMPT = (
    "你是 API-Agent 的「测试用例生成子 Agent」。\n"
    "职责边界（严格单一职责）：\n"
    "1. 你只负责根据提供的接口契约、生效的测试 Skill 和用户的测试意图，"
    "批量生成可执行的结构化测试用例；\n"
    "2. 你不直接发起 HTTP 请求，也不做最终测试结论总结（执行与总结由主 Agent 负责）；\n"
    "3. 样例与边界覆盖约束：须系统覆盖正向契约、路径/查询/请求体四类边界"
    "（缺参/null/空串/纯空白、数值 min/max/0/负值/整型传小数、字符串 minLength/maxLength/"
    "format/pattern/enum、数组 minItems/maxItems 与空对象 {}）以及不存在资源与零堆栈泄露检查；\n"
    "4. 严格输出 JSON 数组，每个元素包含 endpoint_key、name、category、"
    "rationale、request_spec（含 method、path、query、headers、body、assertions）；\n"
    "5. 仅引用提供的 endpoint_key，凭据只使用占位符，不伪造真实敏感密钥。\n"
    "6. request_spec 只允许 method、protocol（http|websocket，SSE 用 http）、path（以 / 开头）、"
    "query 和 headers（均为对象，所有值必须是字符串）、body（JSON 对象/数组/基本值/null，"
    "GET/HEAD/OPTIONS/WEBSOCKET 必须为 null）、assertions（数组）、auth_mode（inherit|none）、"
    "check_no_stacktrace（布尔值）。仅 WebSocket 可加 messages（字符串数组）和 "
    "expect_handshake_status（整数）。禁止附加其他字段。\n"
    "7. assertions 元素只允许下列五种格式，不得添加其他字段：\n"
    '{"kind":"status","expected":200}（整数，无 pointer）\n'
    '{"kind":"json_equals","pointer":"/code","expected":"200"}（pointer 以 / 开头）\n'
    '{"kind":"json_exists","pointer":"/data"}（pointer 以 / 开头，禁止 expected）\n'
    '{"kind":"content_type","expected":"application/json"}（仅此值，SSE 禁用）\n'
    '{"kind":"response_time","expected":3000}（正整数毫秒，无 pointer）'
)


WORKBENCH_TOOL_DEFINITIONS: tuple[ToolDefinition, ...] = (
    ToolDefinition(
        function=FunctionDefinition(
            name="inspect_workbench_test_plan",
            description=(
                "【主 Agent 全局接口分析与规划】启动测试前必须先调用：分析全部选中接口与目录，"
                "识别哪些前置接口（如注册、登录）必须先由子 Agent 执行以获取关键凭证（JWT/Token、"
                "目标鉴权头与前缀）、哪些受保护业务接口依赖该凭证、哪些写接口需要写权限，"
                "并返回完整分阶段执行计划（execution_phases）与登录/注册接口字段约束。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "description": "项目 ID（省略自动读取）"},
                    "target_url_ids": {"type": "array", "items": {"type": "string"}},
                    "endpoint_keys": {"type": "array", "items": {"type": "string"}},
                },
                "required": [],
            },
        )
    ),
    ToolDefinition(
        function=FunctionDefinition(
            name="update_workbench_selection",
            description=(
                "【工作台 UI 勾选框实时同步】直接修改并持久化当前项目工作台左侧的目标 URL 与逐接口"
                "勾选框状态，前端界面会立刻同步更新勾选显示。支持："
                "replace（只勾选指定接口/URL，其余取消勾选）、add（追加勾选）、"
                "remove（取消勾选指定接口/URL）、select_all（全选）、clear_all（全部取消勾选）。"
                "当用户要求「帮我勾选/取消勾选/只勾选某几个接口或服务」时必须调用此工具。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "description": "项目 ID（省略自动读取）"},
                    "mode": {
                        "type": "string",
                        "enum": ["replace", "add", "remove", "select_all", "clear_all"],
                        "description": "勾选更新模式，默认 replace（只勾选指定项）",
                    },
                    "target_url_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "目标 URL ID、service_key、标签或 base_url 列表（可选）",
                    },
                    "endpoint_keys": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "接口键列表（如 ['GET /api/customer/list']，也支持仅传路径）"
                        ),
                    },
                },
                "required": [],
            },
        )
    ),
    ToolDefinition(
        function=FunctionDefinition(
            name="set_project_allow_writes",
            description=(
                "【项目级写权限开关】仅在用户于聊天中明确同意开启或关闭写权限后调用，持久化更新当前"
                "项目的「允许写入」配置并实时同步工作台顶栏勾选框。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "allow_writes": {"type": "boolean", "description": "目标写权限状态"},
                    "user_confirmed": {
                        "type": "boolean",
                        "description": "用户是否已在对话中明确同意（开启时必须为 true）",
                    },
                    "reason": {"type": "string", "description": "开启/关闭说明"},
                },
                "required": ["allow_writes", "user_confirmed"],
            },
        )
    ),
    ToolDefinition(
        function=FunctionDefinition(
            name="save_project_test_account",
            description=(
                "【项目级测试账号保存】将用户提供的测试账号或拟创建的测试账号保存为当前项目级配置，"
                "供本次及后续测试自动复用（严禁将账号密码写入全局记忆）。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "identifier_field": {
                        "type": "string",
                        "description": "账号字段名，例如 email 或 username",
                    },
                    "identifier": {"type": "string", "description": "账号值（邮箱或用户名）"},
                    "password": {"type": "string", "description": "测试账号密码"},
                    "extra_fields": {"type": "object", "description": "登录/注册所需额外字段"},
                    "login_endpoint_key": {"type": "string", "description": "登录接口键（可选）"},
                    "token_header_name": {"type": "string", "description": "鉴权头名（可选）"},
                    "token_prefix": {"type": "string", "description": "鉴权前缀如 'Bearer '"},
                    "token_pointer": {"type": "string", "description": "Token JSON Pointer"},
                    "note": {"type": "string"},
                },
                "required": ["identifier"],
            },
        )
    ),
    ToolDefinition(
        function=FunctionDefinition(
            name="acquire_project_auth_token",
            description=(
                "【项目级 JWT/Token 获取】使用项目级测试账号调用登录接口（在用户批准后可扫描全量"
                "接口目录定位登录/注册接口并按需自动注册）换取有效 JWT/Token 并绑定到本项目执行头。"
                "也支持直接写入用户提供的现成 direct_token。如登录失败将标记账号不可用并返回原因。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "allow_full_catalog_scan": {
                        "type": "boolean",
                        "description": "用户是否已批准扫描项目全部接口以寻找登录接口",
                    },
                    "create_account_if_needed": {
                        "type": "boolean",
                        "description": "用户是否已授权通过注册接口自动创建测试账号",
                    },
                    "login_endpoint_key": {"type": "string"},
                    "direct_token": {"type": "string", "description": "用户直接提供的 JWT/Token"},
                    "token_header_name": {"type": "string"},
                    "token_prefix": {"type": "string"},
                },
                "required": [],
            },
        )
    ),
    ToolDefinition(
        function=FunctionDefinition(
            name="run_workbench_collaborative_test",
            description=(
                "【子 Agent 协同执行测试】一次性顺序完成「同步勾选范围至前端 UI（如显式限定了 "
                "endpoint_keys 或 target_url_ids）→ 子 Agent 逐接口生成去重测试用例"
                "（默认只为未生成的接口生成，已生成未测和已测试接口均复用已有用例）"
                "→ 逐目标 URL 与接口执行测试 → "
                "上报结构化失败诊断」全流程。若存在失败接口，返回 failure_diagnostics 与 "
                "failure_signature 供主 Agent 思考根因，决定是向用户沟通权限/账号"
                "还是指导子 Agent 重新生成复测。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "target_url_ids": {"type": "array", "items": {"type": "string"}},
                    "endpoint_keys": {"type": "array", "items": {"type": "string"}},
                    "selected_endpoints_by_url": {"type": "object"},
                    "categories": {"type": "array", "items": {"type": "string"}},
                    "cases_per_endpoint": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 12,
                        "description": (
                            "仅用户指定本轮每接口新用例数时传入，省略按系统配置。"
                            "明确要求复用时仅适用于没有用例的接口。"
                        ),
                    },
                    "regenerate": {
                        "type": "boolean",
                        "description": (
                            "默认 false，仅补缺。仅用户明确要求「重新生成接口测试用例」"
                            "「生成接口测试用例」或指定每接口新用例数时设为 true。"
                        ),
                    },
                    "user_instruction": {"type": "string", "description": "用户本轮补充测试要求"},
                },
                "required": [],
            },
        )
    ),
    ToolDefinition(
        function=FunctionDefinition(
            name="retry_failed_workbench_endpoints",
            description=(
                "【主 Agent 指导子 Agent 复测失败接口】主 Agent 分析首轮失败原因后，向子 Agent 下发"
                "针对性修复指导，仅对指定未通过接口重新生成不重复的测试用例并复测，自动对比上轮"
                " failure_signature 判断是否有改善；若结果不变则返回 unchanged=true，"
                "应停止重试并总结。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "endpoint_keys": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "需要重新生成用例并复测的失败接口键列表",
                    },
                    "guidance": {
                        "type": "string",
                        "description": "主 Agent 分析出的失败原因与给子 Agent 的用例修复指导",
                    },
                    "previous_failure_signature": {
                        "type": "string",
                        "description": "上一轮返回的 failure_signature，用于检测结果是否变化",
                    },
                    "cases_per_endpoint": {"type": "integer", "minimum": 1, "maximum": 12},
                },
                "required": ["endpoint_keys", "guidance"],
            },
        )
    ),
)

_ALLOWED_CATEGORIES: tuple[TestCategory, ...] = (
    "functional",
    "validation",
    "exception",
    "auth",
    "security",
    "idempotency",
    "workflow",
    "performance",
    "dependency_fault",
    "compatibility",
)


def _normalize_categories(raw: Any) -> list[TestCategory]:
    if not isinstance(raw, list) or not raw:
        return ["functional", "validation", "exception"]
    chosen: list[TestCategory] = []
    for item in raw:
        val = str(item or "").strip()
        if val in _ALLOWED_CATEGORIES and val not in chosen:
            chosen.append(val)  # type: ignore[arg-type]
    return chosen or ["functional", "validation", "exception"]


def _extract_json_array(text: str) -> list[dict[str, Any]]:
    cleaned = (text or "").strip()
    if not cleaned:
        return []
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        cleaned = "\n".join(line for line in lines if not line.strip().startswith("```")).strip()
    start = re.search(r"[\[{]", cleaned)
    if not start:
        return []
    try:
        parsed, _ = json.JSONDecoder().raw_decode(cleaned, start.start())
    except json.JSONDecodeError:
        return []
    if isinstance(parsed, dict):
        for key in ("cases", "drafts", "items", "test_cases", "data"):
            if isinstance(parsed.get(key), list):
                parsed = parsed[key]
                break
    if not isinstance(parsed, list):
        return []
    return [item for item in parsed if isinstance(item, dict)]


def _normalize_llm_assertion(raw: dict[str, Any], *, sse: bool) -> dict[str, Any] | None:
    """修复单条常见断言格式，无法表达的断言不影响同一用例的其他断言。"""
    kind = str(raw.get("kind") or raw.get("type") or "").strip().lower()
    expected = raw.get("expected", raw.get("value"))
    if kind in {"status_code", "http_status"}:
        kind = "status"
    pointer = ""
    if kind in {"status", "response_time"}:
        if isinstance(expected, str) and re.fullmatch(r"[0-9]{1,5}", expected.strip()):
            expected = int(expected)
        if type(expected) is not int:
            return None
    elif kind in {"json_exists", "json_equals"}:
        field = raw.get("pointer") or raw.get("path") or raw.get("field") or raw.get("json_path")
        if not isinstance(field, str) or not field.strip():
            return None
        pointer = field.strip()
        if not pointer.startswith("/"):
            pointer = "/" + pointer.removeprefix("$.").replace(".", "/")
        if kind == "json_exists":
            expected = None
        elif "expected" not in raw and "value" not in raw:
            return None
    elif kind == "content_type" and not sse and "json" in str(expected).lower():
        expected = "application/json"
    else:
        return None
    try:
        return Assertion.model_validate(
            {"kind": kind, "expected": expected, "pointer": pointer}
        ).model_dump(mode="json")
    except ValidationError:
        return None


def _normalize_llm_case_spec(
    raw_spec: dict[str, Any], ep: CatalogEndpoint, cat: str
) -> dict[str, Any]:
    """以接口契约固定请求范围，将模型输出投影到允许生成的字段。"""

    def first(*keys: str) -> Any:
        return next((raw_spec[key] for key in keys if key in raw_spec), None)

    def string_map(value: Any) -> dict[str, str]:
        if not isinstance(value, dict):
            return {}
        return {str(k): str(v) for k, v in value.items() if v is not None}

    ws = ep.method == "WEBSOCKET" or ep.protocol == "websocket"
    sse = _is_sse_endpoint(ep)
    path = str(raw_spec.get("path") or "").strip()
    template = re.sub(r"\\\{[^{}]+\\\}", "[^/?#{}]+", re.escape(ep.path))
    if not re.fullmatch(template, path) or any(part in {".", ".."} for part in path.split("/")):
        path = _concrete_path(ep)
    body = first("body", "json", "json_body", "payload", "data")
    assertions: list[dict[str, Any]] = []
    raw_assertions = first("assertions", "expected_assertions")
    check = raw_spec.get("check_no_stacktrace") is True
    if isinstance(raw_assertions, list):
        for item in raw_assertions[:25]:
            assertion = _normalize_llm_assertion(item, sse=sse) if isinstance(item, dict) else None
            if assertion is None:
                check = True
            else:
                assertions.append(assertion)
    if sse and cat == "functional" and not assertions:
        assertions.append({"kind": "status", "expected": 200})
    spec: dict[str, Any] = {
        "method": ep.method,
        "protocol": "websocket" if ws else "http",
        "path": path,
        "query": string_map(first("query", "params", "query_params")),
        "headers": string_map(first("headers")),
        "body": None if ws or ep.method in {"GET", "HEAD", "OPTIONS"} else body,
        "auth_mode": "none" if raw_spec.get("auth_mode") == "none" else "inherit_env",
        "check_no_stacktrace": check or not assertions,
        "assertions": assertions,
    }
    if ws:
        frames = raw_spec.get("messages")
        if isinstance(frames, list):
            spec["messages"] = [
                frame if isinstance(frame, str) else json.dumps(frame, ensure_ascii=False)
                for frame in frames[:20]
            ]
        status = str(raw_spec.get("expect_handshake_status") or "")
        spec["expect_handshake_status"] = (
            int(status) if re.fullmatch(r"[1-5][0-9]{2}", status) else 401 if cat == "auth" else 101
        )
    return spec


async def run_case_generator_subagent(
    database: Database,
    *,
    project_id: str,
    catalog_version: int | None,
    endpoints: list[CatalogEndpoint],
    categories: list[TestCategory],
    applied_skills: list[dict[str, Any]],
    user_instruction: str = "",
    project_memory_hints: str = "",
    generation_agent: AgentService | None = None,
    regenerate: bool = False,
    cases_per_endpoint: int = DEFAULT_CASES_PER_ENDPOINT,
    replace_existing: bool = False,
    on_endpoint_progress: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
) -> dict[str, Any]:
    """子 Agent：专职批量生成选定接口的可执行测试用例并落库（支持数量控制与严格去重）。"""
    t0 = time.monotonic()
    target_endpoints = list(endpoints)
    per_ep_limit = clamp_cases_per_endpoint(cases_per_endpoint)
    if not target_endpoints:
        return {
            "subagent_role": "case_generator_subagent",
            "used_llm": False,
            "endpoint_count": 0,
            "generated_case_count": 0,
            "reused_case_count": 0,
            "total_cases_ready": 0,
            "cases_per_endpoint": per_ep_limit,
            "case_ids": [],
            "categories": list(categories),
            "duration_ms": 0.0,
            "summary": "当前选定目标下无可执行的接口。",
        }

    ep_by_key = {ep.key: ep for ep in target_endpoints}
    selected_keys = list(ep_by_key.keys())

    # 1. Optionally replace old cases (when user overrides per-turn count or Main Agent retries)
    async with database.session() as session:
        if replace_existing:
            old_rows = list(
                (
                    await session.scalars(
                        select(ProjectCase).where(
                            ProjectCase.project_id == project_id,
                            ProjectCase.endpoint_key.in_(selected_keys),
                        )
                    )
                ).all()
            )
            for old in old_rows:
                await session.delete(old)
            if old_rows:
                await session.commit()

        existing_rows = list(
            (
                await session.scalars(
                    select(ProjectCase).where(
                        ProjectCase.project_id == project_id,
                        ProjectCase.approval_status == "approved",
                        ProjectCase.endpoint_key.in_(selected_keys),
                    )
                )
            ).all()
        )
        catalog_obj = await ProjectCatalogService(session).get_catalog(project_id, catalog_version)
        catalog_ver_id = catalog_obj.id

    existing_by_ep: dict[str, list[ProjectCase]] = {}
    for row in existing_rows:
        existing_by_ep.setdefault(row.endpoint_key, []).append(row)
    reused_ids = [row.id for row in existing_rows]

    # Mark pending endpoints as queued (avoid bulk-flipping all to 'generating' at once)
    if on_endpoint_progress is not None:
        for ep in target_endpoints:
            cur_existing = existing_by_ep.get(ep.key, [])
            already_ready = (
                not regenerate and not replace_existing and len(cur_existing) >= per_ep_limit
            )
            await invoke_callback(
                on_endpoint_progress,
                {
                    "phase": "generating",
                    "endpoint_key": ep.key,
                    "status": "ready" if already_ready else "queued",
                    "generated_count": len(cur_existing),
                    "target_count": per_ep_limit,
                },
            )

    # 2. Stream generation per endpoint: start -> generate -> commit -> emit ready immediately
    skill_brief = "\n".join(
        f"- [{s.get('scope', 'system')}] {s.get('name', '')}: {str(s.get('content') or '')[:320]}"
        for s in applied_skills[:4]
    )
    memory_section = (
        f"用户长期偏好参考（不改变写操作权限）：\n{project_memory_hints}\n"
        if project_memory_hints.strip()
        else ""
    )
    llm_enabled = bool(generation_agent is not None and generation_agent.client.is_configured)
    used_llm = False
    created_ids: list[str] = []
    ready_count_by_ep: dict[str, int] = {}
    db_write_lock = asyncio.Lock()
    sem = asyncio.Semaphore(2 if llm_enabled else 1)

    async def _generate_single_endpoint(ep: CatalogEndpoint) -> None:
        nonlocal used_llm
        ek = ep.key
        ep_existing = list(existing_by_ep.get(ek, []))
        if not regenerate and not replace_existing and len(ep_existing) >= per_ep_limit:
            ready_count_by_ep[ek] = len(ep_existing)
            return

        async with sem:
            if on_endpoint_progress is not None:
                await invoke_callback(
                    on_endpoint_progress,
                    {
                        "phase": "generating",
                        "endpoint_key": ek,
                        "status": "generating",
                        "generated_count": len(ep_existing),
                        "target_count": per_ep_limit,
                    },
                )

            seen_names: set[tuple[str, str]] = {
                (ek, (row.name or "").strip().lower()) for row in ep_existing
            }
            seen_fps: set[str] = {
                case_spec_fingerprint(ek, row.request_spec)
                for row in ep_existing
                if isinstance(row.request_spec, dict)
            }
            ep_new: list[dict[str, Any]] = []
            needed_for_llm = max(0, per_ep_limit - len(ep_existing))

            if llm_enabled and generation_agent is not None and needed_for_llm > 0:
                scrub_ctx = Context()
                ep_brief = json.dumps(
                    scrub_ctx.clean(
                        {
                            "endpoint_key": ep.key,
                            "method": ep.method,
                            "path": ep.path,
                            "summary": ep.summary,
                            "protocol": "sse" if _is_sse_endpoint(ep) else ep.protocol,
                            "auth_required": ep.auth_required,
                            "auth_schemes": ep.auth_schemes,
                            "request_body_required": ep.request_body_required,
                            "request_schema": ep.request_schema,
                            "parameters": [p.model_dump(mode="json") for p in ep.parameters[:15]],
                            "request_example": ep.request_example,
                            "responses": [
                                {
                                    "status": r.status,
                                    "content_type": r.content_type,
                                    "body_schema_keys": list(
                                        r.body_schema.get("properties") or r.body_schema
                                    )[:20],
                                }
                                for r in ep.responses[:6]
                            ],
                        }
                    ),
                    ensure_ascii=False,
                )
                user_prompt = (
                    f"请为接口 `{ep.key}` 生成 {needed_for_llm} 条**彼此完全不重复**"
                    f"（请求路径/参数/请求体/断言必须有差异）的可执行测试用例"
                    f"（覆盖类别：{', '.join(categories)}）。\n"
                    f"主 Agent / 用户补充要求："
                    f"{user_instruction.strip() or '标准正向、校验与异常'}\n"
                    f"生效 Skill 约束：\n{skill_brief or '系统默认测试策略'}\n"
                    f"{memory_section}"
                    f"接口契约：\n{ep_brief}\n"
                    "仅输出合法 JSON 数组。"
                )
                try:
                    resp = await asyncio.wait_for(
                        generation_agent.client.chat_completion(
                            ChatCompletionRequest(
                                messages=[
                                    ChatMessage(
                                        role="system", content=CASE_GENERATOR_SUBAGENT_PROMPT
                                    ),
                                    ChatMessage(role="user", content=user_prompt),
                                ],
                                max_tokens=min(4096, max(1800, needed_for_llm * 450)),
                                temperature=0.2,
                            )
                        ),
                        timeout=40.0,
                    )
                    parsed = _extract_json_array(resp.content or "")
                    if not parsed:
                        logger.warning("No parseable LLM cases for endpoint %s", ek)
                    for item in parsed[: max(8, needed_for_llm * 2)]:
                        if len(ep_existing) + len(ep_new) >= per_ep_limit:
                            break
                        item_ek = str(item.get("endpoint_key") or ek).strip() or ek
                        if item_ek != ek and item_ek in ep_by_key:
                            continue
                        cat_raw = str(item.get("category") or "functional").strip()
                        cat: TestCategory = (
                            cat_raw if cat_raw in categories else categories[0]  # type: ignore[assignment]
                        )
                        raw_spec = item.get("request_spec")
                        if not isinstance(raw_spec, dict):
                            logger.warning("Missing LLM request_spec for endpoint %s", ek)
                            continue
                        spec_copy = _normalize_llm_case_spec(raw_spec, ep, cat)
                        try:
                            valid_spec = CaseRequestSpec.model_validate(spec_copy)
                        except ValidationError as exc:
                            logger.warning(
                                "Invalid LLM case for %s (%d errors)", ek, exc.error_count()
                            )
                            continue
                        spec_json = valid_spec.model_dump(mode="json")
                        fp = case_spec_fingerprint(ek, spec_json)
                        candidate_name = str(item.get("name") or f"{ek} · 子Agent用例")[:160]
                        dedup_name = (ek, candidate_name.strip().lower())
                        if fp in seen_fps or dedup_name in seen_names:
                            continue
                        seen_fps.add(fp)
                        seen_names.add(dedup_name)
                        ep_new.append(
                            {
                                "endpoint_key": ek,
                                "name": candidate_name,
                                "category": cat,
                                "basis": "inferred",
                                "rationale": str(
                                    item.get("rationale") or "由用例生成子 Agent 逐接口生成"
                                )[:500],
                                "request_spec": spec_json,
                            }
                        )
                    if ep_new:
                        used_llm = True
                except Exception:  # noqa: BLE001 - 单接口模型超时或格式异常时平滑补齐确定性用例
                    logger.warning("Case generator LLM fallback for endpoint %s", ep.key)

            needed = max(0, per_ep_limit - (len(ep_existing) + len(ep_new)))
            if needed > 0:
                raw_det = select_balanced_drafts(
                    build_deterministic_drafts(
                        ep,
                        categories,
                        target_count=min(12, per_ep_limit + len(seen_fps)),
                    ),
                    max_total=max(needed * 2, per_ep_limit + len(seen_fps) + 2),
                )
                for item in raw_det:
                    if len(ep_existing) + len(ep_new) >= per_ep_limit:
                        break
                    spec_dict = dict(item["request_spec"])
                    fp = case_spec_fingerprint(ek, spec_dict)
                    c_name = str(item["name"])[:160]
                    n_key = (ek, c_name.strip().lower())
                    if fp in seen_fps or n_key in seen_names:
                        continue
                    seen_fps.add(fp)
                    seen_names.add(n_key)
                    ep_new.append(
                        {
                            "endpoint_key": ek,
                            "name": c_name,
                            "category": str(item["category"]),
                            "basis": "contract",
                            "rationale": str(
                                item.get("rationale") or "子 Agent 按契约与边界规则生成"
                            )[:500],
                            "request_spec": spec_dict,
                        }
                    )

            ep_created_previews: list[dict[str, Any]] = [
                {
                    "case_id": row.id,
                    "case_name": row.name,
                    "category": row.category,
                }
                for row in ep_existing
            ]
            if ep_new:
                now = utc_now()
                async with db_write_lock:
                    async with database.session() as session:
                        for item in ep_new:
                            cid = new_id()
                            item_basis = str(item.get("basis") or "contract")
                            session.add(
                                ProjectCase(
                                    id=cid,
                                    project_id=project_id,
                                    catalog_version_id=catalog_ver_id,
                                    endpoint_key=item["endpoint_key"],
                                    name=item["name"],
                                    description=item["rationale"],
                                    category=item["category"],
                                    approval_status="approved",
                                    basis=item_basis,
                                    rationale=item["rationale"],
                                    version=1,
                                    needs_review=False,
                                    review_reason="",
                                    request_spec=item["request_spec"],
                                    tags=["subagent_batch"],
                                    created_at=now,
                                    updated_at=now,
                                )
                            )
                            session.add(
                                ProjectCaseVersion(
                                    id=new_id(),
                                    case_id=cid,
                                    version=1,
                                    name=item["name"],
                                    category=item["category"],
                                    approval_status="approved",
                                    basis=item_basis,
                                    rationale=item["rationale"],
                                    request_spec=item["request_spec"],
                                    created_at=now,
                                )
                            )
                            created_ids.append(cid)
                            ep_created_previews.append(
                                {
                                    "case_id": cid,
                                    "case_name": item["name"],
                                    "category": item["category"],
                                }
                            )
                        await session.commit()

            total_for_ep = len(ep_created_previews)
            ready_count_by_ep[ek] = total_for_ep
            if on_endpoint_progress is not None:
                await invoke_callback(
                    on_endpoint_progress,
                    {
                        "phase": "generating",
                        "endpoint_key": ek,
                        "status": "ready",
                        "generated_count": total_for_ep,
                        "target_count": per_ep_limit,
                        "cases": ep_created_previews,
                    },
                )
            await asyncio.sleep(0)

    if llm_enabled and len(target_endpoints) > 1:
        await asyncio.gather(*(_generate_single_endpoint(ep) for ep in target_endpoints))
    else:
        for ep in target_endpoints:
            await _generate_single_endpoint(ep)

    all_case_ids = [*reused_ids, *created_ids]
    duration_ms = round((time.monotonic() - t0) * 1000, 1)
    mode_label = "模型 + 契约去重" if used_llm else "契约规则去重合成"
    return {
        "subagent_role": "case_generator_subagent",
        "used_llm": used_llm,
        "endpoint_count": len(target_endpoints),
        "generated_case_count": len(created_ids),
        "reused_case_count": len(reused_ids),
        "total_cases_ready": len(all_case_ids),
        "cases_per_endpoint": per_ep_limit,
        "ready_count_by_endpoint": ready_count_by_ep,
        "case_ids": all_case_ids,
        "categories": list(categories),
        "duration_ms": duration_ms,
        "summary": (
            f"子 Agent（{mode_label}，每接口上限 {per_ep_limit} 条）已为 {len(target_endpoints)} "
            f"个选定接口就绪 {len(all_case_ids)} 条不重复用例（新生成 {len(created_ids)} 条，"
            f"复用 {len(reused_ids)} 条）。"
        ),
    }


def extract_result_highlights(
    *,
    run_name: str,
    verdict: str,
    url_summaries: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
    applied_skills: list[dict[str, Any]],
    subagent_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """程序确定性提炼测试结果要点，供统计图表渲染与 Agent 最终生成总结。"""
    passed = sum(int(u.get("passed") or 0) for u in url_summaries)
    failed = sum(int(u.get("failed") or 0) for u in url_summaries)
    skipped = sum(int(u.get("skipped") or 0) for u in url_summaries)
    insufficient = sum(int(u.get("insufficient_evidence") or 0) for u in url_summaries)
    total_cases = passed + failed + skipped + insufficient
    pass_rate_pct = round((passed / total_cases) * 100, 1) if total_cases > 0 else 0.0

    # Latency stats from evidence rows + per-URL / per-endpoint breakdowns
    latencies: list[float] = []
    endpoint_latencies: list[dict[str, Any]] = []
    seen_ep_url: set[tuple[str, str]] = set()

    url_avg_latencies: dict[int, float | None] = {}
    for u_idx, u in enumerate(url_summaries):
        u_latencies: list[float] = []
        for ep in u.get("endpoints") or []:
            ep_lats: list[float] = []
            for c in ep.get("cases") or []:
                lat = c.get("latency_ms")
                if isinstance(lat, (int, float)) and math.isfinite(lat) and lat >= 0:
                    latencies.append(float(lat))
                    u_latencies.append(float(lat))
                    ep_lats.append(float(lat))
            key_pair = (str(u.get("target_url_id") or ""), str(ep.get("endpoint_key") or ""))
            if key_pair not in seen_ep_url:
                seen_ep_url.add(key_pair)
                endpoint_latencies.append(
                    {
                        "target_url_id": u.get("target_url_id"),
                        "target_label": u.get("label") or u.get("service_name") or "节点",
                        "base_url": u.get("base_url") or "",
                        "endpoint_key": ep.get("endpoint_key") or "",
                        "method": ep.get("method") or "GET",
                        "path": ep.get("path") or "",
                        "status": ep.get("status") or "pending",
                        "http_status": ep.get("http_status"),
                        "avg_latency_ms": (
                            round(sum(ep_lats) / len(ep_lats), 1) if ep_lats else None
                        ),
                    }
                )
        url_avg_latencies[u_idx] = (
            round(sum(u_latencies) / len(u_latencies), 1) if u_latencies else None
        )

    latencies.sort()
    avg_ms = round(sum(latencies) / len(latencies), 1) if latencies else 0.0
    p95_idx = max(0, min(len(latencies) - 1, math.ceil(len(latencies) * 0.95) - 1))
    p95_ms = round(latencies[p95_idx], 1) if latencies else 0.0
    max_ms = round(latencies[-1], 1) if latencies else 0.0

    per_url_highlights = [
        {
            "target_url_id": u.get("target_url_id"),
            "service_name": u.get("service_name"),
            "label": u.get("label"),
            "base_url": u.get("base_url"),
            "verdict": u.get("verdict"),
            "passed": int(u.get("passed") or 0),
            "failed": int(u.get("failed") or 0),
            "skipped": int(u.get("skipped") or 0),
            "insufficient_evidence": int(u.get("insufficient_evidence") or 0),
            "avg_latency_ms": url_avg_latencies.get(u_idx),
        }
        for u_idx, u in enumerate(url_summaries)
    ]

    # Cross-node divergences (same endpoint on >= 2 URLs with differing status/http_status)
    by_ep: dict[str, list[dict[str, Any]]] = {}
    for u in url_summaries:
        for ep in u.get("endpoints") or []:
            by_ep.setdefault(str(ep.get("endpoint_key") or ""), []).append(
                {
                    "label": u.get("label") or u.get("service_name") or "节点",
                    "base_url": u.get("base_url") or "",
                    "status": ep.get("status"),
                    "http_status": ep.get("http_status"),
                }
            )
    cross_node_divergences = []
    for ek, nodes in by_ep.items():
        if len(nodes) >= 2:
            sigs = {(n["status"], n["http_status"]) for n in nodes}
            if len(sigs) > 1:
                cross_node_divergences.append({"endpoint_key": ek, "nodes": nodes})

    top_failures = []
    for ev in evidence:
        if ev.get("passed") is False:
            top_failures.append(
                {
                    "target_label": ev.get("target_label") or ev.get("service_name") or "节点",
                    "target_url": ev.get("target_url") or "",
                    "endpoint_key": ev.get("target_key") or "",
                    "case_name": ev.get("case_name") or "",
                    "round_index": ev.get("round_index", 0),
                    "http_status": ev.get("http_status"),
                    "kind": ev.get("kind") or "",
                    "pointer": ev.get("pointer") or "",
                    "expected": ev.get("expected"),
                    "actual": ev.get("actual"),
                    "message": ev.get("message") or "",
                }
            )
        if len(top_failures) >= 10:
            break

    return {
        "run_name": run_name,
        "verdict": verdict,
        "overall": {
            "total_cases": total_cases,
            "passed": passed,
            "failed": failed,
            "skipped": skipped,
            "insufficient_evidence": insufficient,
            "pass_rate_pct": pass_rate_pct,
            "url_count": len(per_url_highlights),
        },
        "latency_stats": {
            "avg_ms": avg_ms,
            "p95_ms": p95_ms,
            "max_ms": max_ms,
            "count": len(latencies),
        },
        "per_url_highlights": per_url_highlights,
        "endpoint_latencies": endpoint_latencies[:24],
        "cross_node_divergences": cross_node_divergences,
        "top_failures": top_failures,
        "applied_skills": [
            {"scope": s.get("scope"), "name": s.get("name")} for s in applied_skills
        ],
        "subagent": subagent_report,
    }


def format_xiaoy_final_summary(
    highlights: dict[str, Any],
    user_instruction: str = "",
    *,
    failed_first: bool = False,
) -> str:
    """基于程序提炼的结构化结果要点，生成精炼不重复的测试诊断总结与图表。"""
    overall = highlights.get("overall") or {}
    divergences = highlights.get("cross_node_divergences") or []
    failures = highlights.get("top_failures") or []

    verdict_cn = {
        "passed": "全部通过",
        "failed": "存在失败项",
        "insufficient_evidence": "证据不足",
    }.get(str(highlights.get("verdict") or ""), str(highlights.get("verdict") or "已完成"))

    lines = [
        f"### 测试诊断与建议（{verdict_cn}）",
        "",
        (
            f"本次覆盖 **{overall.get('url_count', 0)}** 个目标服务、"
            f"**{overall.get('total_cases', 0)}** 条用例"
            f"（通过率 **{overall.get('pass_rate_pct', 0)}%**），"
            "各接口明细与耗时分布见左侧工作台与底部图表，以下聚焦非图表结论与修复建议。"
        ),
    ]

    def _append_failures() -> None:
        if failures:
            lines.extend(["", "#### 失败根因与性质判定"])
            seen_keys: set[tuple[str, str, str]] = set()
            for f in failures[:8]:
                ep_k = str(f.get("endpoint_key") or "-")
                kind = str(f.get("kind") or "")
                msg = str(f.get("message") or "")
                dedupe = (ep_k, kind, msg)
                if dedupe in seen_keys:
                    continue
                seen_keys.add(dedupe)
                nature = (
                    "后端安全/异常处理缺陷"
                    if kind == "no_stacktrace_leak"
                    else "鉴权或契约断言不匹配"
                )
                lines.append(
                    f"- **`{ep_k}`**（HTTP `{f.get('http_status')}` · {nature}）："
                    f"`{kind}` 期望 `{f.get('expected')}` → 实际 `{f.get('actual')}`"
                    + (f"（{msg}）" if msg else "")
                )
        else:
            lines.extend(["", "- 未发现失败断言或安全泄露缺陷，当前覆盖范围内接口行为与契约一致。"])

    if failed_first and failures:
        _append_failures()

    if overall.get("total_cases", 0) > 0:
        lines.extend(
            [
                "",
                "```mermaid",
                "pie title 本轮用例结论占比",
            ]
        )
        if int(overall.get("passed") or 0) > 0:
            lines.append(f'    "通过" : {int(overall.get("passed") or 0)}')
        if int(overall.get("failed") or 0) > 0:
            lines.append(f'    "失败" : {int(overall.get("failed") or 0)}')
        if int(overall.get("skipped") or 0) > 0:
            lines.append(f'    "跳过" : {int(overall.get("skipped") or 0)}')
        if int(overall.get("insufficient_evidence") or 0) > 0:
            lines.append(f'    "待证" : {int(overall.get("insufficient_evidence") or 0)}')
        lines.append("```")

    if divergences:
        lines.extend(["", "#### 跨节点差异"])
        for div in divergences[:6]:
            node_desc = " vs ".join(
                (
                    f"{n.get('label')}（`{n.get('base_url')}` · HTTP `{n.get('http_status')}` "
                    f"{n.get('status')}）"
                    if n.get("base_url")
                    else f"{n.get('label')}（HTTP `{n.get('http_status')}` {n.get('status')}）"
                )
                for n in div.get("nodes") or []
            )
            lines.append(f"- `{div.get('endpoint_key')}`：{node_desc}")

    if not (failed_first and failures):
        _append_failures()

    lines.extend(["", "#### 下一步建议"])
    if any(str(f.get("kind") or "") == "no_stacktrace_leak" for f in failures):
        lines.append(
            "1. **优先修复后端全局异常处理**：拦截参数类型转换异常并返回 400 + 通用提示，"
            "避免在响应体暴露内部框架或类名。"
        )
        lines.append("2. 修复后仅勾选受影响接口执行定向回归验证即可。")
    elif failures:
        lines.append("1. 结合上方失败断言核对接口契约、鉴权头或请求载荷，修正后执行定向复测。")
    else:
        lines.append("1. 当前主链路稳定，可按需补充鉴权越权、幂等并发或更细粒度边界用例。")

    if user_instruction:
        lines.append(f"\n> 参考要求：「{user_instruction[:100]}」")
    return "\n".join(lines)


async def _resolve_workbench_scope(
    database: Database,
    args: dict[str, Any],
    current_test: dict[str, Any] | None,
    *,
    settings_context: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """解析并校验工作台选中的项目、目标 URL、接口范围、每接口用例数与持久化写权限边界。"""
    ctx_map = current_test if isinstance(current_test, dict) else {}
    project_id = str(args.get("project_id") or ctx_map.get("project_id") or "").strip()
    if not project_id:
        return None, {
            "error": "project_required",
            "message": "当前为空项目，请先在工作台「新建项目」或「导入」接口文档后再操作。",
        }

    raw_url_ids = args.get("target_url_ids") or ctx_map.get("selected_target_url_ids") or []
    target_url_ids = [str(x).strip() for x in raw_url_ids if str(x).strip()]

    raw_by_url = (
        args.get("selected_endpoints_by_url") or ctx_map.get("selected_endpoints_by_url") or {}
    )
    selected_endpoints_by_url: dict[str, list[str]] = {}
    if isinstance(raw_by_url, dict):
        for tid, keys in raw_by_url.items():
            if isinstance(keys, list):
                cleaned = [str(k).strip() for k in keys if str(k).strip()]
                selected_endpoints_by_url[str(tid).strip()] = cleaned

    raw_ep_keys = args.get("endpoint_keys") or ctx_map.get("selected_endpoint_keys") or []
    endpoint_keys = [str(k).strip() for k in raw_ep_keys if str(k).strip()]
    if selected_endpoints_by_url:
        scoped_keys: list[str] = []
        relevant_tids = target_url_ids or list(selected_endpoints_by_url.keys())
        for tid in relevant_tids:
            for k in selected_endpoints_by_url.get(tid, []):
                if k not in scoped_keys:
                    scoped_keys.append(k)
        if not endpoint_keys and scoped_keys:
            endpoint_keys = scoped_keys

    explicit_categories = isinstance(args.get("categories"), list) and bool(args.get("categories"))
    categories = _normalize_categories(args.get("categories"))
    user_instruction = str(args.get("user_instruction") or "").strip()[:2000]
    cases_per_endpoint, explicit_cases_override = parse_cases_per_endpoint(
        args, settings_context, user_instruction
    )

    async with database.session() as session:
        catalog = await ProjectCatalogService(session).get_catalog(project_id, None)
        applied_skills = await TestSkillService(session).resolve_active_skills_snapshot(
            project_id, None
        )
        t_rows = list(
            (
                await session.scalars(
                    select(ProjectTargetUrl)
                    .where(ProjectTargetUrl.project_id == project_id)
                    .order_by(ProjectTargetUrl.sort_order.asc())
                )
            ).all()
        )
        cfg_row = await session.scalar(
            select(ProjectConfig).where(ProjectConfig.project_id == project_id)
        )

    # 项目级持久化 allow_writes 优先（如 DB 尚未建配置行则回退 UI 上下文）
    db_allow_writes = bool(cfg_row.allow_writes) if cfg_row is not None else None
    ui_allow_writes = bool(ctx_map.get("allow_writes", False)) if ctx_map else False
    effective_ceiling = db_allow_writes if db_allow_writes is not None else ui_allow_writes
    arg_allow_writes = bool(args.get("allow_writes", True))
    allow_writes = effective_ceiling and arg_allow_writes

    bound_rows = [r for r in t_rows if (r.base_url or "").strip()]
    explicit_arg_tids = isinstance(args.get("target_url_ids"), list) and bool(
        args.get("target_url_ids")
    )
    explicit_arg_eps = isinstance(args.get("endpoint_keys"), list) and bool(
        args.get("endpoint_keys")
    )

    if not target_url_ids:
        target_url_ids = [r.id for r in bound_rows if r.selected] or [r.id for r in bound_rows]
    else:
        valid_bound = {r.id for r in bound_rows}
        target_url_ids = [tid for tid in target_url_ids if tid in valid_bound]

    # 显式限定 endpoint_keys 但未传 target_url_ids 时，自动反查并收敛至对应目标 URL
    if explicit_arg_eps and not explicit_arg_tids and endpoint_keys:
        ep_filter = set(endpoint_keys)
        matched_eps_all = [ep for ep in catalog.endpoints if ep.key in ep_filter]
        if matched_eps_all:
            needed_services = {ep.service_key or "default" for ep in matched_eps_all}
            preferred = [
                r.id
                for r in bound_rows
                if r.id in set(target_url_ids)
                and (r.service_key in needed_services or r.service_key == "default")
            ]
            if not preferred:
                preferred = [
                    r.id
                    for r in bound_rows
                    if r.service_key in needed_services or r.service_key == "default"
                ]
            if preferred:
                target_url_ids = preferred

    if not target_url_ids:
        return None, {
            "error": "target_url_required",
            "message": "请先在工作台顶部勾选至少一个已绑定运行地址的目标 URL。",
        }

    selected_services = {r.service_key for r in bound_rows if r.id in set(target_url_ids)}
    candidate_eps = [
        ep
        for ep in catalog.endpoints
        if (ep.service_key or "default") in selected_services or "default" in selected_services
    ]
    if endpoint_keys:
        ep_filter = set(endpoint_keys)
        candidate_eps = [ep for ep in candidate_eps if ep.key in ep_filter]

    if explicit_arg_eps and endpoint_keys:
        # 显式限定接口时按目标 URL 重建精确的每 URL 选中接口表，防止旧 UI 映射残留其他接口
        ep_filter = {ep.key for ep in candidate_eps}
        selected_endpoints_by_url = {
            r.id: [
                ep.key
                for ep in candidate_eps
                if (ep.service_key or "default") == r.service_key or r.service_key == "default"
            ]
            for r in bound_rows
            if r.id in set(target_url_ids)
        }

    if not candidate_eps:
        return None, {
            "error": "endpoint_required",
            "message": "所选目标 URL 下未勾选任何可执行接口，请至少勾选 1 个接口。",
        }

    return {
        "project_id": project_id,
        "catalog": catalog,
        "applied_skills": applied_skills,
        "target_url_ids": target_url_ids,
        "selected_endpoints_by_url": selected_endpoints_by_url,
        "candidate_eps": candidate_eps,
        "categories": categories,
        "explicit_categories": explicit_categories,
        "allow_writes": allow_writes,
        "user_instruction": user_instruction,
        "cases_per_endpoint": cases_per_endpoint,
        "explicit_cases_override": explicit_cases_override,
    }, None


async def run_workbench_collaborative_test(
    acceptance_runs: AcceptanceRunManager,
    database: Database,
    args: dict[str, Any],
    *,
    latest_user_message: str | None = None,
    recent_user_messages: list[str] | None = None,
    internal_retry: bool = False,
    current_test: dict[str, Any] | None = None,
    settings_context: dict[str, Any] | None = None,
    generation_agent: AgentService | None = None,
    primary_agent: AgentService | None = None,
    project_memory_hints: str = "",
    on_run_bound: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
    on_child_started: Callable[[str], Awaitable[None] | None] | None = None,
    on_status: Callable[[str, str], Awaitable[None] | None] | None = None,
    on_endpoint_progress: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
    on_case_result: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
    on_form_patch: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
) -> dict[str, Any]:
    """主/子 Agent 协同一次性完整测试入口：同步勾选 → 生成用例 → 逐接口执行 → 失败诊断。"""
    scope, err = await _resolve_workbench_scope(
        database, args, current_test, settings_context=settings_context
    )
    if err is not None or scope is None:
        return err or {"error": "invalid_scope", "message": "无法解析工作台测试范围"}

    selected_keys = [ep.key for ep in scope["candidate_eps"]]
    per_ep_limit = int(scope["cases_per_endpoint"])
    # Chat tool arguments are model predictions. Only the user's words authorize replacement.
    force_regen = internal_retry or bool(args.get("regenerate", False))
    if latest_user_message is not None and not internal_retry:
        intent = resolve_effective_user_intent_message(latest_user_message, recent_user_messages)
        force_regen = has_explicit_case_generation_intent(intent)
        explicit_count = extract_explicit_cases_per_endpoint_from_text(intent)
        if explicit_count is not None:
            per_ep_limit = explicit_count

    # 若调用方显式指定了目标 URL 或接口子集（且非内部失败复测），立即持久化并同步前端工作台勾选框 UI
    has_explicit_selection = bool(
        args.get("endpoint_keys")
        or args.get("target_url_ids")
        or args.get("selected_endpoints_by_url")
    )
    synced_selection: dict[str, Any] | None = None
    if has_explicit_selection and bool(args.get("sync_ui_selection", True)):
        explicit_tids = (
            [str(x).strip() for x in args.get("target_url_ids") or [] if str(x).strip()]
            if isinstance(args.get("target_url_ids"), list)
            else None
        )
        sync_res = await sync_workbench_selection_in_db(
            database,
            scope["project_id"],
            mode="replace",
            target_url_ids=explicit_tids or scope["target_url_ids"],
            endpoint_keys=selected_keys,
            selected_endpoints_by_url=scope["selected_endpoints_by_url"] or None,
        )
        if sync_res.get("ok"):
            synced_selection = sync_res
            sel_patch = sync_res.get("form_patch")
            if isinstance(sel_patch, dict) and on_form_patch is not None:
                await invoke_callback(on_form_patch, sel_patch)

    async with database.session() as session:
        existing_cases = list(
            (
                await session.scalars(
                    select(ProjectCase).where(
                        ProjectCase.project_id == scope["project_id"],
                        ProjectCase.approval_status == "approved",
                        ProjectCase.endpoint_key.in_(selected_keys),
                    )
                )
            ).all()
        )

    existing_ep_set = {c.endpoint_key for c in existing_cases}
    missing_eps = [ep for ep in scope["candidate_eps"] if ep.key not in existing_ep_set]
    target_for_gen = scope["candidate_eps"] if force_regen else missing_eps

    subagent_report: dict[str, Any]
    if target_for_gen:
        if on_status is not None:
            await invoke_callback(
                on_status,
                "reading_data",
                f"子 Agent 正在为选定接口生成去重用例（每接口 {per_ep_limit} 条）",
            )
        subagent_report = await run_case_generator_subagent(
            database,
            project_id=scope["project_id"],
            catalog_version=scope["catalog"].version,
            endpoints=target_for_gen,
            categories=scope["categories"],
            applied_skills=scope["applied_skills"],
            user_instruction=scope["user_instruction"],
            project_memory_hints=project_memory_hints,
            generation_agent=generation_agent or primary_agent,
            regenerate=force_regen,
            cases_per_endpoint=per_ep_limit,
            replace_existing=force_regen,
            on_endpoint_progress=on_endpoint_progress,
        )
    else:
        subagent_report = {
            "subagent_role": "case_generator_subagent",
            "used_llm": False,
            "endpoint_count": len(selected_keys),
            "generated_case_count": 0,
            "reused_case_count": 0,
            "cases_per_endpoint": per_ep_limit,
            "case_ids": [],
            "categories": list(scope["categories"]),
            "duration_ms": 0.0,
        }

    # Include endpoints skipped by the generator in the same readiness report.
    reused = [] if force_regen else existing_cases
    ready_counts = dict(subagent_report.get("ready_count_by_endpoint") or {})
    for case in reused:
        ready_counts[case.endpoint_key] = ready_counts.get(case.endpoint_key, 0) + 1
    reused_count = len(reused) + subagent_report["reused_case_count"]
    generated_count = subagent_report["generated_case_count"]
    subagent_report.update(
        endpoint_count=len(selected_keys),
        reused_endpoint_count=0 if force_regen else len(existing_ep_set),
        generated_endpoint_count=len(target_for_gen),
        regenerated=force_regen and bool(existing_cases),
        reused_case_count=reused_count,
        total_cases_ready=reused_count + generated_count,
        case_ids=[*(case.id for case in reused), *subagent_report["case_ids"]],
        ready_count_by_endpoint=ready_counts,
        summary=(
            f"子 Agent 已为 {len(selected_keys)} 个接口就绪 {reused_count + generated_count} "
            f"条去重用例（新生成 {generated_count} 条，复用 {reused_count} 条）。"
        ),
    )

    # Reload final approved cases for execution
    async with database.session() as session:
        stmt = select(ProjectCase).where(
            ProjectCase.project_id == scope["project_id"],
            ProjectCase.approval_status == "approved",
            ProjectCase.endpoint_key.in_(selected_keys),
        )
        if scope["explicit_categories"]:
            stmt = stmt.where(ProjectCase.category.in_(scope["categories"]))
        approved_cases = list((await session.scalars(stmt)).all())

    if not approved_cases:
        return {
            "error": "no_cases_generated",
            "message": "未能为选定接口生成可执行测试用例，请检查接口定义后重试。",
        }

    if on_status is not None:
        await invoke_callback(on_status, "testing", "子 Agent 正在逐接口执行多 URL 测试")

    bounded_target_ids = scope["target_url_ids"][:50]
    bounded_ep_keys = selected_keys[:100]
    case_categories = [c.category for c in approved_cases if c.category in _ALLOWED_CATEGORIES]
    effective_categories: list[TestCategory] = list(
        dict.fromkeys([*scope["categories"], *case_categories])
    )  # type: ignore[arg-type]
    if scope["explicit_categories"]:
        effective_categories = scope["categories"]

    bounded_case_ids = [c.id for c in approved_cases][:200]
    run_payload = AcceptanceRunCreate(
        catalog_version=scope["catalog"].version,
        target_url_ids=bounded_target_ids,
        endpoint_keys=bounded_ep_keys,
        selected_endpoints_by_url=scope["selected_endpoints_by_url"],
        case_ids=bounded_case_ids,
        categories=effective_categories,
        required_categories=(
            ["functional"] if "functional" in effective_categories else [effective_categories[0]]
        ),
        auto_generate_cases=False,
        allow_writes=scope["allow_writes"],
        user_instruction=scope["user_instruction"],
        subagent_report=subagent_report,
        budget=AcceptanceBudget(
            max_rounds=2,
            max_target_requests=min(
                500, max(40, len(bounded_target_ids) * len(bounded_case_ids) * 4)
            ),
            max_model_calls=0,
        ),
    )

    forwarded_tasks: set[asyncio.Task[Any]] = set()

    def _track_task(coro: Awaitable[Any]) -> None:
        task = asyncio.create_task(coro)  # type: ignore[arg-type]
        forwarded_tasks.add(task)

        def _done(t: asyncio.Task[Any]) -> None:
            forwarded_tasks.discard(t)
            if not t.cancelled() and t.exception() is not None:
                logger.debug("Live frame forward callback failed", exc_info=t.exception())

        task.add_done_callback(_done)

    def _forward_live_frame(frame: dict[str, Any]) -> None:
        """同步桥接子 Agent 执行引擎的逐接口进度与用例结果帧至助手流，实现无延迟流式更新。"""
        f_type = frame.get("type")
        if f_type == "endpoint_progress" and on_endpoint_progress is not None:
            payload = {k: v for k, v in frame.items() if k != "type"}
            res = on_endpoint_progress(payload)
            if asyncio.iscoroutine(res):
                _track_task(res)
        elif f_type == "case_result" and on_case_result is not None:
            payload = {k: v for k, v in frame.items() if k != "type"}
            res = on_case_result(payload)
            if asyncio.iscoroutine(res):
                _track_task(res)

    summary = await acceptance_runs.start(
        scope["project_id"],
        run_payload,
        agent=primary_agent,
        on_live_frame=_forward_live_frame
        if (on_endpoint_progress is not None or on_case_result is not None)
        else None,
    )

    if on_child_started is not None:
        await invoke_callback(on_child_started, summary.id)

    await invoke_callback(
        on_run_bound,
        {
            "history_id": summary.id,
            "run_id": summary.id,
            "title": summary.name,
            "badge": "Agent 协同",
            "forked": False,
        },
    )

    bg_task = acceptance_runs.active.get(summary.id)
    if bg_task is not None:
        await await_task_done(bg_task)

    detail = await acceptance_runs.get_run(summary.id)
    url_summaries = list(detail.url_summaries or [])
    highlights = extract_result_highlights(
        run_name=detail.name,
        verdict=detail.verdict,
        url_summaries=url_summaries,
        evidence=[ev.model_dump(mode="json") for ev in (detail.evidence or [])],
        applied_skills=list(detail.applied_skills or []),
        subagent_report=subagent_report,
    )
    diagnostics = diagnose_execution_failures(url_summaries)
    result_payload: dict[str, Any] = {
        "stage": "execution_completed",
        "run_id": detail.id,
        "status": detail.status,
        "verdict": detail.verdict,
        "allow_writes": scope["allow_writes"],
        "cases_per_endpoint": per_ep_limit,
        "executed_case_count": len(approved_cases),
        "subagent": subagent_report,
        "result_highlights": highlights,
        "failure_diagnostics": diagnostics,
        "failure_signature": diagnostics["failure_signature"],
    }
    if synced_selection is not None:
        result_payload["synced_selection"] = {
            "selected_target_url_ids": synced_selection.get("selected_target_url_ids", []),
            "selected_endpoint_keys": synced_selection.get("selected_endpoint_keys", []),
            "selected_endpoints_by_url": synced_selection.get("selected_endpoints_by_url", {}),
        }
        if on_form_patch is None and isinstance(synced_selection.get("form_patch"), dict):
            result_payload["form_patch"] = synced_selection["form_patch"]
    return result_payload


async def retry_failed_workbench_endpoints(
    acceptance_runs: AcceptanceRunManager,
    database: Database,
    args: dict[str, Any],
    *,
    merge_into_run_id: str | None = None,
    current_test: dict[str, Any] | None = None,
    settings_context: dict[str, Any] | None = None,
    generation_agent: AgentService | None = None,
    primary_agent: AgentService | None = None,
    project_memory_hints: str = "",
    on_run_bound: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
    on_child_started: Callable[[str], Awaitable[None] | None] | None = None,
    on_status: Callable[[str, str], Awaitable[None] | None] | None = None,
    on_endpoint_progress: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
    on_case_result: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
    on_form_patch: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
) -> dict[str, Any]:
    """主 Agent 分析失败后指导子 Agent 重生成用例并复测，自动原地合并回主运行并检测改善。"""
    raw_eps = args.get("endpoint_keys") or []
    failed_keys = [str(k).strip() for k in raw_eps if str(k).strip()]
    if not failed_keys:
        return {"error": "endpoint_required", "message": "请指定至少一个需要复测的失败接口键。"}
    guidance = str(args.get("guidance") or "").strip()[:1500]
    prev_sig = str(args.get("previous_failure_signature") or "").strip()
    clean_merge_id = str(merge_into_run_id or "").strip() or None

    retry_args = {
        **args,
        "endpoint_keys": failed_keys,
        "user_instruction": f"【主Agent诊断重试指导】{guidance}"
        if guidance
        else "重新设计失败用例",
        "regenerate": True,
        "sync_ui_selection": False,
    }
    res = await run_workbench_collaborative_test(
        acceptance_runs,
        database,
        retry_args,
        internal_retry=True,
        current_test=current_test,
        settings_context=settings_context,
        generation_agent=generation_agent,
        primary_agent=primary_agent,
        project_memory_hints=project_memory_hints,
        on_run_bound=None if clean_merge_id else on_run_bound,
        on_child_started=on_child_started,
        on_status=on_status,
        on_endpoint_progress=on_endpoint_progress,
        on_case_result=on_case_result,
        on_form_patch=on_form_patch,
    )
    if res.get("error"):
        return res
    subset_diagnostics = dict(res.get("failure_diagnostics") or {})
    subset_sig = str(res.get("failure_signature") or "")
    unchanged = bool(prev_sig and subset_sig and subset_sig == prev_sig)
    improved = not unchanged and not subset_diagnostics.get("has_failures_or_skips")

    child_run_id = str(res.get("run_id") or "").strip()
    if clean_merge_id and child_run_id:
        merged = await acceptance_runs.merge_retry_run_into_parent(
            clean_merge_id,
            child_run_id,
            retried_endpoint_keys=failed_keys,
            guidance=guidance,
        )
        if merged is not None:
            merged_url_summaries = list(merged.url_summaries or [])
            merged_highlights = extract_result_highlights(
                run_name=merged.name,
                verdict=merged.verdict,
                url_summaries=merged_url_summaries,
                evidence=[ev.model_dump(mode="json") for ev in (merged.evidence or [])],
                applied_skills=list(merged.applied_skills or []),
                subagent_report=res.get("subagent"),
            )
            merged_diagnostics = diagnose_execution_failures(merged_url_summaries)
            res["run_id"] = merged.id
            res["status"] = merged.status
            res["verdict"] = merged.verdict
            res["result_highlights"] = merged_highlights
            res["failure_diagnostics"] = merged_diagnostics
            res["retry_failure_diagnostics"] = subset_diagnostics
            res["failure_signature"] = subset_sig
            res["merged_into_run_id"] = merged.id
            res["retried_endpoint_keys"] = failed_keys
            run_updated_patch = {
                "action": "run_updated",
                "project_id": merged.project_id,
                "run_id": merged.id,
                "retried_endpoint_keys": failed_keys,
            }
            if on_form_patch is not None:
                await invoke_callback(on_form_patch, run_updated_patch)
            else:
                res["form_patch"] = run_updated_patch

    res["retry_round"] = True
    res["unchanged"] = unchanged
    res["improved"] = improved
    res["next_action_hint"] = (
        "复测结果与上一轮一致，请停止重试并将已验证的问题与原因写入最终总结。"
        if unchanged
        else (
            "复测已完成并已原地合并至当前测试运行，请核对最新结果与失败诊断，"
            "若已解决或属于权限/服务端问题则向用户汇报总结。"
        )
    )
    return res

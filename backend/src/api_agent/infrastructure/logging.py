"""Structured application logs with credential redaction at the output boundary."""

import json
import logging
import re
from collections.abc import Iterable
from copy import copy
from datetime import UTC, datetime
from functools import lru_cache

from api_agent.infrastructure.config import Settings

REDACTED = "[REDACTED]"
_REDACTION_PLACEHOLDERS = frozenset({REDACTED, "[redacted]", "[PHONE]", "[EMAIL]"})
_NON_SECRET_BOOL_PREFIXES = ("has", "is")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]")
SENSITIVE_KEYS = {
    "authorization",
    "proxyauthorization",
    "cookie",
    "setcookie",
    "apikey",
    "xapikey",
    "password",
    "confirmpassword",
    "passwd",
    "secret",
    "token",
    "accesstoken",
    "refreshtoken",
    "llmapikey",
}
_SENSITIVE_SUFFIXES = tuple(key for key in SENSITIVE_KEYS if len(key) >= 5)


@lru_cache(maxsize=1024)
def _normalize_key_str(name: str) -> str:
    return _NON_ALNUM_RE.sub("", name.lower())


def normalize_key(name) -> str:
    """把头名/字段名归一化成“只含小写字母数字”的形式用于敏感判定。

    作用：``Authorization``、``x-api-key``、``X-Auth-Token`` 等写法各异，
    但语义都是凭据；归一化后统一比对 ``SENSITIVE_KEYS``，
    避免每个调用点各写一遍 ``re.sub``。
    """
    return _normalize_key_str(name if isinstance(name, str) else str(name))


@lru_cache(maxsize=1024)
def _is_sensitive_key_str(name: str) -> bool:
    normalized = _normalize_key_str(name)
    if normalized in SENSITIVE_KEYS:
        return True
    return any(normalized.endswith(key) for key in _SENSITIVE_SUFFIXES)


def is_sensitive_key(name) -> bool:
    """判断键名是否承载凭据。

    实现：归一化后先做精确匹配；再做「词尾匹配长度 ≥5 的敏感键」，
    使 ``X-Auth-Token``→``xauthtoken``、``X-Access-Token``→``xaccesstoken``
    也能命中，同时不误伤 ``X-Trace``、``X-Request-Id`` 这类排障头。
    """
    return _is_sensitive_key_str(name if isinstance(name, str) else str(name))


def is_sensitive_field(name, value=None) -> bool:
    """判断结构化字段 ``(name, value)`` 是否需要按敏感键整值脱敏。

    实现：复用 ``is_sensitive_key`` 覆盖 ``x-auth-token``/``client_secret`` 等词尾键，
    同时豁免形如 ``has_api_key: true``/``has_custom_api_key: false`` 的布尔存在性标记，
    防止把非秘密配置元数据误覆写为 ``[REDACTED]``。
    """
    key_str = name if isinstance(name, str) else str(name)
    if not _is_sensitive_key_str(key_str):
        return False
    if isinstance(value, bool):
        normalized = _normalize_key_str(key_str)
        if normalized not in SENSITIVE_KEYS and normalized.startswith(_NON_SECRET_BOOL_PREFIXES):
            return False
    return True


HEADER_CREDENTIAL = re.compile(
    r"(?im)\b(authorization|proxy-authorization|cookie|set-cookie)[\"']?\s*[:=]\s*[^\r\n]+"
)
# 形如 “password=xxx”“confirmPassword=xxx”“auth_token=xxx”“X-Auth-Token: xxx” 的赋值式凭据。
# 约束：
#   ① 允许带前缀的敏感词尾（含驼峰、下划线与连字符，如 confirmPassword /
#      auth_token / client_secret / x-goog-api-key）；
#   ② 值部分不允许再出现 `=`；且冒号分隔的复合证据 ID（如 ``r0:login-wrong-password:a0``、
#      ``r0:login-wrong-password:a0=500``）与布尔存在标记（如 ``has_api_key=true``）
#      在替换回调中跳过，避免误伤结构化证据与非秘密标志。
ASSIGNED_CREDENTIAL = re.compile(
    r"(?i)(?<![A-Za-z0-9_-])"
    r"((?:[A-Za-z0-9_-]{1,32})?"
    r"(?:api[_-]?key|password|passwd|secret|token))"
    r"(?P<q>[\"']?)(?P<pre>\s*)(?P<sep>[:=])(?P<post>\s*)"
    r"(?P<val>\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^\s,;&=]+)"
)
URL_CREDENTIAL = re.compile(
    r"((?:https?|wss?|postgres(?:ql)?|rediss?|mysql|mongodb(?:\+srv)?)://)[^\s/@]+(?::[^\s/]*)?@",
    re.IGNORECASE,
)
BEARER_CREDENTIAL = re.compile(r"\b(Bearer|Basic)\s+[^\s,;\"']+", re.IGNORECASE)
_API_KEY_PREFIXES = ("sk-", "AIza", "ghp_", "github_pat_", "AKIA")
API_KEY_TOKEN = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{12,}|AIza[0-9A-Za-z_-]{30,}|ghp_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16})\b"
)
JWT_TOKEN = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{10,}\b")


def _reject_non_finite_json(token: str):
    """拒绝非标准 JSON 的 NaN/Infinity 常量，防止非有限浮点进入脱敏与持久化管线。"""
    raise ValueError(f"Non-finite JSON constant is not allowed: {token}")


_EVIDENCE_ID_PREFIX_RE = re.compile(r"(?:^|[\s\[(\"'`])r\d+:$", re.IGNORECASE)


def _should_skip_assigned_match(match: re.Match[str], full_text: str) -> bool:
    """过滤不应脱敏的赋值命中（如 ``r0:login-wrong-password:a0`` 证据 ID 与布尔存在标志）。"""
    if match.group("sep") == ":":
        if match.end() < len(full_text) and full_text[match.end()] == "=":
            return True
        if (
            not match.group("q")
            and not match.group("post")
            and match.start() > 0
            and _EVIDENCE_ID_PREFIX_RE.search(full_text[max(0, match.start() - 12) : match.start()])
        ):
            return True
    raw_val = match.group("val").strip("\"'").lower()
    if raw_val in {"true", "false"} and not is_sensitive_field(match[1], raw_val == "true"):
        return True
    return False


class RedactingJsonFormatter(logging.Formatter):
    """把日志记录格式化成单行 JSON，并在输出边界抹掉凭据。

    作用：日志要可机读（便于排查），但绝不能出现 token、Cookie、连接串密码。
    实现：三层脱敏——①已知明文密钥的表驱动替换（``self.secrets``）；
    ②正则识别 ``Authorization: xxx``、``api_key=xxx``、``https://u:p@host``、``Bearer xxx``；
    ③按键名归一化后命中 ``is_sensitive_field`` 的字典值整段替换成 ``[REDACTED]``。
    """

    def __init__(self, *, secrets: Iterable[str] = ()):
        """记录需要精确匹配删除的明文密钥。

        实现：过滤掉短串（< 4 字符）与脱敏占位符，按长度降序排序——
        先替换长串可避免“短密钥是长密钥子串”时只删掉一半、留下残片。
        """
        super().__init__()
        self.secrets = tuple(
            sorted(
                {
                    value
                    for value in secrets
                    if isinstance(value, str)
                    and len(value) >= 4
                    and value not in _REDACTION_PLACEHOLDERS
                },
                key=len,
                reverse=True,
            )
        )

    def redact_text(self, value: str) -> str:
        """对一段文本做脱敏，必要时先按 JSON 结构递归处理。

        实现：如果是 ``{``/``[`` 开头的文本，尝试 ``json.loads`` 解析后走结构化
        ``redact``（能按 key 精确命中敏感字段），再 dump 回字符串；
        解析失败（不是合法 JSON、含非有限数或递归过深）就退回纯文本正则替换流程。
        """
        if value.lstrip().startswith(("{", "[")):
            try:
                structured = json.loads(value, parse_constant=_reject_non_finite_json)
            except (ValueError, RecursionError):
                pass
            else:
                redacted = self.redact(structured)
                if redacted == structured:
                    return value
                separators = (",", ":") if '": ' not in value else None
                return json.dumps(redacted, ensure_ascii=False, separators=separators)
        for secret in self.secrets:
            value = value.replace(secret, REDACTED)
        value = HEADER_CREDENTIAL.sub(lambda match: f"{match[1]}: {REDACTED}", value)
        # 保留原引号与分隔符，只替换值：JSON 形式的 “"password": "x"” 才不会变形；
        # 跳过证据 ID 与布尔存在标记，避免误伤。
        value = ASSIGNED_CREDENTIAL.sub(
            lambda match: (
                match[0]
                if _should_skip_assigned_match(match, value)
                else (
                    f"{match[1]}{match.group('q')}{match.group('pre')}"
                    f"{match.group('sep')}{match.group('post')}{REDACTED}"
                )
            ),
            value,
        )
        if "@" in value and "://" in value:
            value = URL_CREDENTIAL.sub(lambda match: f"{match[1]}{REDACTED}@", value)
        value = BEARER_CREDENTIAL.sub(lambda match: f"{match[1]} {REDACTED}", value)
        if any(prefix in value for prefix in _API_KEY_PREFIXES):
            value = API_KEY_TOKEN.sub(REDACTED, value)
        if "eyJ" in value:
            value = JWT_TOKEN.sub(REDACTED, value)
        return value

    def redact(self, value):
        """对任意嵌套数据结构递归脱敏。

        实现：dict 按“键名去掉非字母数字再小写”归一化后查 ``SENSITIVE_KEYS``，
        命中则整值替换，未命中则递归处理值；list/tuple 逐元素递归；
        标量（None/bool/int/float）原样返回；其他类型转成字符串走文本脱敏。
        """
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                name = str(key)
                result[self.redact_text(name)] = (
                    REDACTED if is_sensitive_field(name, item) else self.redact(item)
                )
            return result
        if isinstance(value, (list, tuple)):
            return [self.redact(item) for item in value]
        if value is None or isinstance(value, (bool, int, float)):
            return value
        return self.redact_text(str(value))

    def format(self, record: logging.LogRecord) -> str:
        """生成一行 JSON 日志。

        实现：先 ``copy`` 出副本来改参数，避免污染其他 handler 看到的原始 record；
        再分别处理 ``record.args``（tuple/dict）和 ``record.msg``；
        消息格式化失败时输出固定占位文本，因为 logging 自身的 handleError
        会把未经脱敏的原始 args 打到 stderr；
        最后组装 timestamp/level/logger/message，附带可选的 ``context`` 与异常堆栈。
        """
        # Work on a copy: other handlers must not see mutated arguments.
        safe_record = copy(record)
        if isinstance(record.args, tuple):
            safe_record.args = tuple(self.redact(item) for item in record.args)
        elif isinstance(record.args, dict):
            safe_record.args = self.redact(record.args)
        if isinstance(record.msg, dict):
            message = self.redact(record.msg)
        else:
            try:
                message = self.redact_text(safe_record.getMessage())
            except (TypeError, ValueError, KeyError, IndexError):
                # logging.handleError would otherwise print the original args.
                message = "Log message omitted (unsafe formatting)"
        payload = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": self.redact_text(record.name),
            "message": message,
        }
        context = getattr(record, "context", None)
        if context is not None:
            payload["context"] = self.redact(context)
        if record.exc_info:
            payload["exception"] = self.redact_text(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(settings: Settings) -> logging.Logger:
    """配置 ``api_agent`` 这一个 logger，并挂上脱敏 JSON 格式化器。

    作用：只接管应用自己的日志，避免改动 uvicorn/sqlalchemy 等宿主 logger 的配置。
    实现：收集明文密钥（仅模型 API Key）、新建 StreamHandler 并绑定脱敏格式化器；
    关闭并清空该 logger 已有 handler（重复调用不会叠加输出），设置级别；
    ``propagate=False`` 防止日志再冒泡到 root logger 造成重复打印。
    """
    secrets = [settings.llm_api_key.get_secret_value()] if settings.llm_api_key else []
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingJsonFormatter(secrets=secrets))
    logger = logging.getLogger("api_agent")
    for old_handler in logger.handlers:
        old_handler.close()
    logger.handlers[:] = [handler]
    logger.setLevel(settings.log_level)
    logger.propagate = False
    return logger

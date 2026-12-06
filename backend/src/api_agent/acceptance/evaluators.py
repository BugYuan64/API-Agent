"""Deterministic evaluators for all 10 acceptance test categories and verdict adjudication."""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

import httpx

from api_agent.acceptance.schemas import (
    TEST_CATEGORY_META,
    TestCategory,
)
from api_agent.execution.checks import json_equal
from api_agent.execution.schemas import Assertion, ExecutionPlan, RequestCase, validate_scope
from api_agent.execution.service import ExecutionService
from api_agent.infrastructure.http import bounded_send, decode_text
from api_agent.infrastructure.json_pointer import resolve as evaluate_pointer
from api_agent.infrastructure.logging import _reject_non_finite_json
from api_agent.infrastructure.privacy import Context
from api_agent.infrastructure.targets import (
    RESERVED_HEADERS,
    TargetError,
    validate_headers,
    validate_target,
)
from api_agent.projects.catalog_parser import diff_catalogs
from api_agent.projects.catalog_schemas import CatalogEndpoint

MUTATING_HTTP_METHODS: frozenset[str] = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def is_mutating_method(method: str | None) -> bool:
    """判断 HTTP 方法是否属于可能修改服务端状态的写操作。"""
    return str(method or "").upper() in MUTATING_HTTP_METHODS


def _parse_json_body(text: str) -> Any:
    """严格解析 JSON 文本（拒绝 NaN/Infinity），避免构造临时 httpx.Response 对象。"""
    return json.loads(text, parse_constant=_reject_non_finite_json)


def _is_relative_path(path: str | None) -> bool:
    """校验路径必须以单个 ``/`` 开头且不含空白或控制字符。"""
    if not path or not path.startswith("/") or path.startswith("//"):
        return False
    return not any(ch.isspace() or ord(ch) < 32 for ch in path)


def _is_within_dir(target: Path, directory: Path) -> bool:
    """判断已解析的绝对路径是否位于指定目录之下（含同目录）。"""
    try:
        target.relative_to(directory.resolve())
        return True
    except ValueError:
        return False


# 常见内部异常堆栈、SQL 错误和服务端文件路径泄露特征
_STACKTRACE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("python_traceback", re.compile(r"Traceback \(most recent call last\):", re.I)),
    ("java_stack_frame", re.compile(r"\bat\s+[a-zA-Z0-9_$.]+\([A-Za-z0-9_]+\.java:\d+\)")),
    (
        "sql_exception",
        re.compile(
            r"(?:SQLSyntaxErrorException|SQLIntegrityConstraintViolationException|"
            r"Column '[^']+' cannot be null|OperationalError:|psycopg2\.|mysql\.connector|"
            r"You have an error in your SQL syntax)",
            re.I,
        ),
    ),
    (
        "node_stack_frame",
        re.compile(r"\bat\s+(?:Object\.|Module\.|async\s+).*?\([^)]+\.(?:js|ts):\d+:\d+\)"),
    ),
    ("spring_whitelabel", re.compile(r"Whitelabel Error Page|org\.springframework\.", re.I)),
    (
        "java_internal_type_leak",
        re.compile(
            r"Failed to convert value of type 'java\.|"
            r"java\.lang\.(?:NullPointer|IllegalArgument|NumberFormat|ClassCast)Exception",
            re.I,
        ),
    ),
)

_SELECT_ONLY_RE = re.compile(r"^\s*SELECT\b", re.I)
_FORBIDDEN_SQL_RE = re.compile(
    r"\b(?:INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|ATTACH|DETACH|PRAGMA|VACUUM|REINDEX)\b|;",
    re.I,
)


def detect_internal_error_leak(body: str | None) -> list[str]:
    """扫描响应正文是否向客户端泄露堆栈、SQL 异常或服务端内部实现细节。"""
    if not body:
        return []
    hits: list[str] = []
    for label, pattern in _STACKTRACE_PATTERNS:
        if pattern.search(body):
            hits.append(label)
    return hits


def detect_sensitive_field_leak(body: str | None, forbidden_fields: list[str]) -> list[str]:
    """核对 JSON 响应中是否出现不应明文返回的敏感字段（如 password/secret/privateKey）。"""
    if not body or not forbidden_fields:
        return []
    try:
        parsed = _parse_json_body(body)
    except Exception:
        return []
    forbidden = {name.lower() for name in forbidden_fields}
    leaked: list[str] = []
    stack: list[tuple[str, Any]] = [("", parsed)]
    visited = 0
    while stack and visited < 5000:
        path, node = stack.pop()
        visited += 1
        if isinstance(node, dict):
            for key, value in node.items():
                key_path = f"{path}/{key}"
                if key.lower() in forbidden and value not in (None, "", "[REDACTED]", "***"):
                    leaked.append(key_path)
                stack.append((key_path, value))
        elif isinstance(node, list):
            for idx, item in enumerate(node[:50]):
                stack.append((f"{path}/{idx}", item))
    return list(dict.fromkeys(leaked))


def _percentile(sorted_values: list[float], pct: float) -> float:
    """计算排序样本的百分位耗时（ms），线性插值。"""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return round(sorted_values[0], 2)
    rank = (pct / 100.0) * (len(sorted_values) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return round(sorted_values[low], 2)
    interpolated = sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (rank - low)
    return round(interpolated, 2)


def run_readonly_sqlite_validator(
    validator: dict[str, Any],
    *,
    allowed_sqlite_dirs: list[Path] | None = None,
    forbidden_dirs: list[Path] | None = None,
) -> dict[str, Any]:
    """使用 SQLite 只读 URI 模式执行预配置的 SELECT 验证器，严禁任意文件读取或写语句。

    安全边界：
    1. 必须在服务配置中显式提供 ``ACCEPTANCE_ALLOWED_SQLITE_DIRS`` 白名单目录，默认关闭；
    2. 解析符号链接后必须在许可目录内，且严禁命中 API-Agent 自身数据目录或产物目录；
    3. 仅允许单条 ``SELECT`` 查询并强制 ``PRAGMA query_only = ON``。
    """
    name = str(validator.get("name") or "只读库验证")
    sql = str(validator.get("query_sql") or "").strip()
    db_path = str(validator.get("sqlite_path") or "").strip()
    expected = validator.get("expected_value")

    if not db_path or not sql:
        return {
            "name": name,
            "passed": None,
            "error_kind": "validator_misconfigured",
            "message": "缺少只读 SQLite 路径或 SELECT 查询语句",
        }
    if not allowed_sqlite_dirs:
        return {
            "name": name,
            "passed": None,
            "error_kind": "sqlite_validator_disabled",
            "message": (
                "未配置 ACCEPTANCE_ALLOWED_SQLITE_DIRS 许可目录，出于安全边界已禁用本地 SQLite 读取"
            ),
        }
    try:
        resolved_path = Path(db_path).expanduser().resolve(strict=True)
    except OSError:
        return {
            "name": name,
            "passed": None,
            "error_kind": "db_validator_unavailable",
            "message": "目标 SQLite 文件不存在或无法访问",
        }
    if not resolved_path.is_file():
        return {
            "name": name,
            "passed": None,
            "error_kind": "db_validator_unavailable",
            "message": "目标路径不是普通 SQLite 文件",
        }
    for blocked_dir in forbidden_dirs or ():
        if _is_within_dir(resolved_path, blocked_dir):
            return {
                "name": name,
                "passed": False,
                "error_kind": "sqlite_path_forbidden",
                "message": "安全策略禁止只读库验证器访问 API-Agent 自身数据或产物目录",
            }
    if not any(_is_within_dir(resolved_path, allowed) for allowed in allowed_sqlite_dirs):
        return {
            "name": name,
            "passed": False,
            "error_kind": "sqlite_path_not_allowed",
            "message": "目标 SQLite 文件不在 ACCEPTANCE_ALLOWED_SQLITE_DIRS 许可目录范围内",
        }
    if not _SELECT_ONLY_RE.match(sql) or _FORBIDDEN_SQL_RE.search(sql):
        return {
            "name": name,
            "passed": False,
            "error_kind": "unsafe_sql_rejected",
            "message": "只读验证器仅允许单条 SELECT 查询，已拒绝非只读或含分号语句",
        }
    try:
        uri = f"file:{quote(str(resolved_path), safe=':/\\')}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=3.0)
        try:
            conn.execute("PRAGMA query_only = ON")
            row = conn.execute(sql).fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return {
            "name": name,
            "passed": None,
            "error_kind": "db_validator_unavailable",
            "message": "无法以只读方式连接或查询目标 SQLite 数据库",
        }
    actual = row[0] if row else None
    passed = json_equal(actual, expected) if expected is not None else (row is not None)
    return {
        "name": name,
        "passed": passed,
        "expected": expected,
        "actual": actual,
        "actual_present": row is not None,
        "message": "只读数据库核对通过"
        if passed
        else f"数据库查询结果不符：期望 {expected!r}，实际 {actual!r}",
    }


async def _send_bounded(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    json_body: Any = None,
    timeout: float = 5.0,
    max_bytes: int = 524_288,
) -> tuple[httpx.Response, str]:
    """统一构造并发送受字节预算与超时限制的 HTTP 请求，返回 ``(response, body_text)``。"""
    req = client.build_request(
        method,
        url,
        params=params,
        headers=headers,
        json=json_body,
        timeout=timeout,
    )
    resp = await bounded_send(client, req, max_bytes)
    text, _trunc = decode_text(resp.content)
    return resp, text or ""


async def run_auth_matrix_checks(
    *,
    origin: str,
    endpoint: CatalogEndpoint,
    auth_matrix: list[dict[str, Any]],
    allowed_env_vars: list[str],
    allowed_origins: list[str] | None = None,
    allow_writes: bool = False,
    max_bytes: int = 524_288,
    trust_env: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """按鉴权矩阵（未登录、过期会话、多角色）逐一发起请求并核对预期状态码。

    返回 ``(evidence_items, missing_items)``。凭据仅从进程环境变量实时读取，绝不落盘。
    """
    evidence: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    if not auth_matrix:
        missing.append(
            {
                "category": "auth",
                "target_key": endpoint.key,
                "reason": "未配置测试环境鉴权矩阵（缺少未登录、过期会话或双角色专用测试身份）。",
            }
        )
        return evidence, missing

    method = endpoint.method if endpoint.method != "WEBSOCKET" else "GET"
    if is_mutating_method(method) and not allow_writes:
        missing.append(
            {
                "category": "auth",
                "target_key": endpoint.key,
                "reason": f"未开启写操作权限，已跳过对写接口 {endpoint.key} 的鉴权矩阵实测。",
            }
        )
        return evidence, missing

    roles_seen = {str(item.get("role_kind") or "") for item in auth_matrix}
    if not ({"role_a", "role_b"} <= roles_seen or len(auth_matrix) >= 2):
        missing.append(
            {
                "category": "auth",
                "target_key": endpoint.key,
                "reason": "鉴权矩阵身份不足：建议至少配置未登录/过期会话及两种角色的对照身份。",
            }
        )

    url = origin.rstrip("/") + endpoint.path
    # Replace path placeholders with safe sample "1"
    url = re.sub(r"\{[^}]+\}", "1", url)
    try:
        validate_target(url, allowed_origins or [])
    except TargetError as err:
        missing.append(
            {
                "category": "auth",
                "target_key": endpoint.key,
                "reason": f"目标地址未通过安全策略校验（{err}）。",
            }
        )
        return evidence, missing

    async with httpx.AsyncClient(follow_redirects=False, trust_env=trust_env) as client:
        for idx, role in enumerate(auth_matrix):
            role_name = str(role.get("name") or f"role-{idx}")
            role_kind = str(role.get("role_kind") or "role_a")
            auth_kind = str(role.get("auth_kind") or "none")
            env_var = role.get("env_var")
            header_name = str(role.get("header_name") or "Authorization")
            expected_status = int(role.get("expected_status") or 200)

            custom_headers: dict[str, str] = {}
            if role_kind == "expired":
                if auth_kind == "bearer":
                    custom_headers["Authorization"] = "Bearer expired-session-token-invalid"
                elif auth_kind in {"header", "api_key"}:
                    custom_headers[header_name] = "expired-session-token-invalid"
            elif role_kind != "unauthenticated" and auth_kind != "none":
                if not env_var or env_var not in allowed_env_vars:
                    missing.append(
                        {
                            "category": "auth",
                            "target_key": endpoint.key,
                            "reason": (
                                f"身份「{role_name}」的凭据引用 {env_var or '(空)'} "
                                "未加入 TARGET_AUTH_ENV_VARS 许可名单。"
                            ),
                        }
                    )
                    continue
                secret_val = os.environ.get(str(env_var), "")
                if not secret_val:
                    missing.append(
                        {
                            "category": "auth",
                            "target_key": endpoint.key,
                            "reason": (
                                f"身份「{role_name}」所需的环境变量 {env_var} 未在进程环境中设置。"
                            ),
                        }
                    )
                    continue
                if auth_kind == "bearer":
                    custom_headers["Authorization"] = f"Bearer {secret_val}"
                else:
                    custom_headers[header_name] = secret_val

            try:
                safe_custom = validate_headers(custom_headers)
            except TargetError as err:
                missing.append(
                    {
                        "category": "auth",
                        "target_key": endpoint.key,
                        "reason": f"身份「{role_name}」请求头未通过安全校验（{err}）。",
                    }
                )
                continue

            headers = {"Accept": "application/json", "Accept-Encoding": "identity", **safe_custom}

            started = time.monotonic()
            try:
                resp, _text = await _send_bounded(
                    client,
                    method,
                    url,
                    headers=headers,
                    timeout=5.0,
                    max_bytes=max_bytes,
                )
                latency = round((time.monotonic() - started) * 1000, 2)
                passed = resp.status_code == expected_status
                evidence.append(
                    {
                        "case_id": f"auth-{idx}",
                        "case_name": f"鉴权矩阵 · {role_name} ({role_kind})",
                        "target_key": endpoint.key,
                        "category": "auth",
                        "kind": "auth_matrix_status",
                        "pointer": "",
                        "expected": expected_status,
                        "actual": resp.status_code,
                        "actual_present": True,
                        "actual_type": "number",
                        "passed": passed,
                        "http_status": resp.status_code,
                        "latency_ms": latency,
                        "message": (
                            f"身份「{role_name}」返回 HTTP {resp.status_code}，符合授权矩阵预期"
                            if passed
                            else (
                                f"身份「{role_name}」预期 HTTP {expected_status}，"
                                f"实际 HTTP {resp.status_code}"
                            )
                        ),
                    }
                )
            except Exception as err:
                evidence.append(
                    {
                        "case_id": f"auth-{idx}",
                        "case_name": f"鉴权矩阵 · {role_name} ({role_kind})",
                        "target_key": endpoint.key,
                        "category": "auth",
                        "kind": "auth_matrix_status",
                        "expected": expected_status,
                        "actual": None,
                        "actual_present": False,
                        "passed": False,
                        "error_kind": type(err).__name__,
                        "message": f"身份「{role_name}」请求发送失败",
                    }
                )
    return evidence, missing


async def run_idempotency_concurrency(
    *,
    origin: str,
    case: dict[str, Any],
    auth_headers: dict[str, str],
    allowed_origins: list[str] | None = None,
    max_bytes: int = 524_288,
    trust_env: bool = False,
) -> list[dict[str, Any]]:
    """在隔离载荷上并发发送重复提交请求并核对响应一致性与可选回读最终业务状态。"""
    spec = case["request_spec"]
    concurrency = max(2, min(int(spec.get("concurrency") or 3), 10))
    method = str(spec.get("method") or "POST").upper()
    path = str(spec.get("path") or "/")
    if not _is_relative_path(path):
        return [
            {
                "case_id": case["id"],
                "case_version": case.get("version", 1),
                "case_name": f"{case['name']} · 并发路径校验",
                "target_key": case["endpoint_key"],
                "category": "idempotency",
                "kind": "concurrency_stability",
                "passed": False,
                "error_kind": "invalid_target_path",
                "message": "并发请求路径非法，必须以单个 / 开头",
            }
        ]
    url = origin.rstrip("/") + path
    try:
        validate_target(url, allowed_origins or [])
    except TargetError as err:
        return [
            {
                "case_id": case["id"],
                "case_version": case.get("version", 1),
                "case_name": f"{case['name']} · 目标策略校验",
                "target_key": case["endpoint_key"],
                "category": "idempotency",
                "kind": "concurrency_stability",
                "passed": False,
                "error_kind": str(err),
                "message": f"并发目标地址未通过安全策略校验（{err}）",
            }
        ]
    query = spec.get("query") or {}
    body = spec.get("body")
    headers = {
        "Accept": "application/json",
        "Accept-Encoding": "identity",
        **auth_headers,
    }
    if body is not None:
        headers["Content-Type"] = "application/json"

    async def one_call(client: httpx.AsyncClient, attempt: int):
        t0 = time.monotonic()
        try:
            resp, text = await _send_bounded(
                client,
                method,
                url,
                params=query or None,
                headers=headers,
                json_body=body if body is not None else None,
                timeout=8.0,
                max_bytes=max_bytes,
            )
            return {
                "attempt": attempt,
                "status": resp.status_code,
                "latency_ms": round((time.monotonic() - t0) * 1000, 2),
                "body": text,
                "error": None,
            }
        except Exception as err:
            return {
                "attempt": attempt,
                "status": None,
                "latency_ms": round((time.monotonic() - t0) * 1000, 2),
                "body": None,
                "error": type(err).__name__,
            }

    async with httpx.AsyncClient(follow_redirects=False, trust_env=trust_env) as client:
        outcomes = await asyncio.gather(*(one_call(client, i) for i in range(concurrency)))

        # Check server errors / stacktrace leaks under concurrent contention
        status_list = [o["status"] for o in outcomes]
        server_errors = [s for s in status_list if s is None or s >= 500]
        leaks = [leak for o in outcomes for leak in detect_internal_error_leak(o.get("body"))]
        concurrency_passed = len(server_errors) == 0 and len(leaks) == 0
        evidence: list[dict[str, Any]] = [
            {
                "case_id": case["id"],
                "case_version": case.get("version", 1),
                "case_name": f"{case['name']} · {concurrency} 并发竞争",
                "target_key": case["endpoint_key"],
                "category": "idempotency",
                "kind": "concurrency_stability",
                "expected": "无 5xx 且无内部错误堆栈泄露",
                "actual": status_list,
                "actual_present": True,
                "actual_type": "array",
                "passed": concurrency_passed,
                "http_status": status_list[0] if status_list else None,
                "latency_ms": max((o["latency_ms"] for o in outcomes), default=0.0),
                "message": (
                    f"{concurrency} 并发重复提交状态码 {status_list}，无服务端崩溃或堆栈泄露"
                    if concurrency_passed
                    else f"{concurrency} 并发重复提交出现异常状态 {status_list} 或堆栈泄露 {leaks}"
                ),
            }
        ]

        # Optional readback assertion to check final consistent business state
        readback_path = spec.get("readback_path")
        readback_pointer = spec.get("readback_pointer")
        if readback_path and readback_pointer:
            rb_path_str = str(readback_path)
            if not _is_relative_path(rb_path_str):
                evidence.append(
                    {
                        "case_id": case["id"],
                        "case_version": case.get("version", 1),
                        "case_name": f"{case['name']} · 最终业务状态回读",
                        "target_key": case["endpoint_key"],
                        "category": "idempotency",
                        "kind": "readback_state",
                        "pointer": str(readback_pointer),
                        "expected": spec.get("readback_expected"),
                        "actual": None,
                        "actual_present": False,
                        "passed": False,
                        "error_kind": "invalid_readback_path",
                        "message": "回读路径非法，必须以单个 / 开头",
                    }
                )
            else:
                rb_url = origin.rstrip("/") + rb_path_str
                try:
                    validate_target(rb_url, allowed_origins or [])
                    rb_resp, rb_text = await _send_bounded(
                        client,
                        "GET",
                        rb_url,
                        headers={"Accept": "application/json", **auth_headers},
                        timeout=8.0,
                        max_bytes=max_bytes,
                    )
                    rb_json = _parse_json_body(rb_text)
                    present, actual_val = evaluate_pointer(rb_json, str(readback_pointer))
                    expected_val = spec.get("readback_expected")
                    rb_ok = present and json_equal(actual_val, expected_val)
                    evidence.append(
                        {
                            "case_id": case["id"],
                            "case_version": case.get("version", 1),
                            "case_name": f"{case['name']} · 最终业务状态回读",
                            "target_key": case["endpoint_key"],
                            "category": "idempotency",
                            "kind": "readback_state",
                            "pointer": str(readback_pointer),
                            "expected": expected_val,
                            "actual": actual_val,
                            "actual_present": True,
                            "passed": rb_ok,
                            "http_status": rb_resp.status_code,
                            "message": (
                                f"回读 {readback_path} ({readback_pointer}) 结果一致"
                                if rb_ok
                                else (
                                    f"回读最终业务状态不符：期望 {expected_val!r}，"
                                    f"实际 {actual_val!r}"
                                )
                            ),
                        }
                    )
                except Exception as err:
                    evidence.append(
                        {
                            "case_id": case["id"],
                            "case_version": case.get("version", 1),
                            "case_name": f"{case['name']} · 最终业务状态回读",
                            "target_key": case["endpoint_key"],
                            "category": "idempotency",
                            "kind": "readback_state",
                            "pointer": str(readback_pointer),
                            "expected": spec.get("readback_expected"),
                            "actual": None,
                            "actual_present": False,
                            "passed": False,
                            "error_kind": type(err).__name__,
                            "message": f"最终状态回读 {readback_path} 失败",
                        }
                    )
    return evidence


async def run_dependency_fault_checks(
    *,
    origin: str,
    fault_stubs: list[dict[str, Any]],
    target_keys: set[str],
    auth_headers: dict[str, str],
    allowed_origins: list[str] | None = None,
    allow_writes: bool = False,
    max_bytes: int = 524_288,
    trust_env: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """按预设依赖替身规则验证延迟、超时与上游错误下的重试和降级表现。"""
    relevant = [
        stub
        for stub in fault_stubs
        if not target_keys
        or stub.get("endpoint_key") in target_keys
        or stub.get("endpoint_key") == "*"
    ]
    if not relevant:
        return [], [
            {
                "category": "dependency_fault",
                "target_key": next(iter(target_keys), "*"),
                "reason": (
                    "未配置测试环境依赖替身规则（fault_stubs），无法执行受控延迟/超时/降级验收。"
                ),
            }
        ]

    evidence: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    concrete_fallback = next(
        (key for key in sorted(target_keys) if " " in key and not key.startswith("WEBSOCKET ")),
        None,
    )
    async with httpx.AsyncClient(follow_redirects=False, trust_env=trust_env) as client:
        for idx, stub in enumerate(relevant):
            raw_ep_key = str(stub.get("endpoint_key") or "").strip()
            ep_key = concrete_fallback if raw_ep_key == "*" else raw_ep_key
            if not ep_key:
                missing.append(
                    {
                        "category": "dependency_fault",
                        "target_key": "*",
                        "reason": "通配符依赖替身规则缺少可绑定的具体目标接口。",
                    }
                )
                continue
            parts = ep_key.split(" ", 1)
            method = parts[0].upper() if len(parts) == 2 else "GET"
            path = parts[1] if len(parts) == 2 else ep_key
            if is_mutating_method(method) and not allow_writes:
                missing.append(
                    {
                        "category": "dependency_fault",
                        "target_key": ep_key,
                        "reason": f"未开启写操作权限，已跳过对写接口 {ep_key} 的依赖故障替身请求。",
                    }
                )
                continue
            if not _is_relative_path(path):
                missing.append(
                    {
                        "category": "dependency_fault",
                        "target_key": ep_key,
                        "reason": f"依赖替身目标路径非法：{path}",
                    }
                )
                continue
            url = origin.rstrip("/") + re.sub(r"\{[^}]+\}", "1", path)
            try:
                validate_target(url, allowed_origins or [])
                inject_headers = validate_headers(
                    {str(k): str(v) for k, v in (stub.get("inject_headers") or {}).items()}
                )
            except TargetError as err:
                missing.append(
                    {
                        "category": "dependency_fault",
                        "target_key": ep_key,
                        "reason": f"依赖替身目标或请求头未通过安全校验（{err}）。",
                    }
                )
                continue
            headers = {"Accept": "application/json", **auth_headers, **inject_headers}
            expected_status = int(stub.get("expected_status") or 503)
            max_latency = float(stub.get("max_latency_ms") or 5000.0)
            t0 = time.monotonic()
            try:
                resp, text = await _send_bounded(
                    client,
                    method,
                    url,
                    headers=headers,
                    timeout=max(1.0, max_latency / 1000.0),
                    max_bytes=max_bytes,
                )
                latency = round((time.monotonic() - t0) * 1000, 2)
                status_ok = resp.status_code == expected_status
                latency_ok = latency <= max_latency
                degraded_ok = True
                ptr = stub.get("expected_degraded_pointer")
                if ptr:
                    try:
                        payload = _parse_json_body(text)
                        present, val = evaluate_pointer(payload, str(ptr))
                        degraded_ok = present and json_equal(
                            val, stub.get("expected_degraded_value")
                        )
                    except Exception:
                        degraded_ok = False
                passed = status_ok and latency_ok and degraded_ok
                evidence.append(
                    {
                        "case_id": f"fault-{idx}",
                        "case_name": (
                            f"依赖故障 · {stub.get('name', ep_key)} "
                            f"({stub.get('fault_type', 'delay')})"
                        ),
                        "target_key": ep_key,
                        "category": "dependency_fault",
                        "kind": "fault_degradation",
                        "pointer": str(ptr or ""),
                        "expected": {"status": expected_status, "max_latency_ms": max_latency},
                        "actual": {"status": resp.status_code, "latency_ms": latency},
                        "actual_present": True,
                        "actual_type": "object",
                        "passed": passed,
                        "http_status": resp.status_code,
                        "latency_ms": latency,
                        "message": (
                            f"依赖故障替身返回 HTTP {resp.status_code}（{latency} ms），"
                            "重试/降级符合预期"
                            if passed
                            else (
                                f"依赖故障降级未达标：状态 {resp.status_code}"
                                f"（期望 {expected_status}），"
                                f"耗时 {latency} ms（上限 {max_latency} ms）"
                            )
                        ),
                    }
                )
            except Exception as err:
                evidence.append(
                    {
                        "case_id": f"fault-{idx}",
                        "case_name": f"依赖故障 · {stub.get('name', ep_key)}",
                        "target_key": ep_key,
                        "category": "dependency_fault",
                        "kind": "fault_degradation",
                        "expected": {"status": expected_status, "max_latency_ms": max_latency},
                        "actual": None,
                        "actual_present": False,
                        "passed": False,
                        "error_kind": type(err).__name__,
                        "message": f"依赖故障测试触发异常：{type(err).__name__}",
                    }
                )
    return evidence, missing


async def run_performance_load(
    *,
    origin: str,
    target_cases: list[dict[str, Any]],
    perf_config: dict[str, Any],
    auth_headers: dict[str, str],
    allowed_origins: list[str] | None = None,
    allow_writes: bool = False,
    max_bytes: int = 524_288,
    trust_env: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """独立异步分档负载执行器：实测 P50/P95/P99、吞吐 RPS、错误率、稳态漂移与最高达标档位。"""
    tiers = [max(1, min(int(c), 32)) for c in (perf_config.get("tiers") or [2, 5, 10])][:6]
    reqs_per_tier = max(2, min(int(perf_config.get("requests_per_tier") or 12), 120))
    max_p95 = float(perf_config.get("max_p95_ms") or 800.0)
    max_p99 = float(perf_config.get("max_p99_ms") or 1500.0)
    max_err = float(perf_config.get("max_error_rate") or 0.05)
    min_rps = float(perf_config.get("min_rps") or 1.0)
    raw_browser_url = perf_config.get("browser_check_url")
    browser_url: str | None = None
    if raw_browser_url:
        try:
            validate_target(str(raw_browser_url), allowed_origins or [])
            browser_url = str(raw_browser_url)
        except TargetError:
            browser_url = None

    # Validate origin against target policy before firing any load traffic
    try:
        validate_target(origin, allowed_origins or [])
    except TargetError as err:
        return {
            "status": "blocked",
            "error_kind": str(err),
            "tiers": [],
            "highest_passing_tier": None,
            "browser_check": {"configured": False, "status": "blocked"},
        }, []

    # Prefer read-only cases; never fall back to mutating cases unless allow_writes is True
    readonly_cases = [
        c
        for c in target_cases
        if str(c["request_spec"].get("method", "GET")).upper() in {"GET", "HEAD"}
    ]
    load_cases = readonly_cases or (target_cases[:3] if allow_writes else [])
    if not load_cases:
        return {
            "status": "not_configured",
            "tiers": [],
            "highest_passing_tier": None,
            "browser_check": {"configured": False, "status": "not_configured"},
        }, []

    tier_reports: list[dict[str, Any]] = []
    highest_passing_tier: int | None = None
    evidence: list[dict[str, Any]] = []

    async with httpx.AsyncClient(follow_redirects=False, trust_env=trust_env) as client:
        # Optional first-visit idle check for browser_check_url (bounded + policy-validated)
        browser_idle_ms: float | None = None
        if browser_url:
            try:
                t_b0 = time.monotonic()
                b_resp, _b_text = await _send_bounded(
                    client,
                    "GET",
                    browser_url,
                    timeout=8.0,
                    max_bytes=max_bytes,
                )
                if b_resp.status_code < 400:
                    browser_idle_ms = round((time.monotonic() - t_b0) * 1000, 2)
            except Exception:
                browser_idle_ms = None

        browser_under_load_ms: float | None = None

        for tier in tiers:
            sem = asyncio.Semaphore(tier)
            latencies: list[float] = []
            errors_box = [0]
            status_counts: dict[str, int] = {}

            async def worker(
                seq: int,
                *,
                _sem: asyncio.Semaphore = sem,
                _latencies: list[float] = latencies,
                _errors_box: list[int] = errors_box,
                _status_counts: dict[str, int] = status_counts,
            ) -> None:
                case = load_cases[seq % len(load_cases)]
                spec = case["request_spec"]
                method = str(spec.get("method") or "GET").upper()
                req_path = str(spec.get("path") or "/")
                url = origin.rstrip("/") + (req_path if _is_relative_path(req_path) else "/")
                headers = {
                    "Accept": "application/json",
                    "Accept-Encoding": "identity",
                    **auth_headers,
                }
                body = spec.get("body")
                if body is not None and method not in {"GET", "HEAD", "OPTIONS"}:
                    headers["Content-Type"] = "application/json"
                async with _sem:
                    t0 = time.monotonic()
                    try:
                        resp, _text = await _send_bounded(
                            client,
                            method,
                            url,
                            params=spec.get("query") or None,
                            headers=headers,
                            json_body=body
                            if (body is not None and method not in {"GET", "HEAD", "OPTIONS"})
                            else None,
                            timeout=10.0,
                            max_bytes=max_bytes,
                        )
                        elapsed = (time.monotonic() - t0) * 1000
                        _latencies.append(elapsed)
                        code_key = str(resp.status_code)
                        _status_counts[code_key] = _status_counts.get(code_key, 0) + 1
                        if resp.status_code >= 500:
                            _errors_box[0] += 1
                    except Exception:
                        elapsed = (time.monotonic() - t0) * 1000
                        _latencies.append(elapsed)
                        _errors_box[0] += 1
                        _status_counts["error"] = _status_counts.get("error", 0) + 1

            tier_start = time.monotonic()
            tasks = [asyncio.create_task(worker(i)) for i in range(reqs_per_tier)]
            # Measure page under load on highest/last tier if browser_url configured
            if browser_url and tier == tiers[-1]:
                try:
                    t_bl = time.monotonic()
                    bl_resp, _bl_text = await _send_bounded(
                        client,
                        "GET",
                        browser_url,
                        timeout=8.0,
                        max_bytes=max_bytes,
                    )
                    if bl_resp.status_code < 400:
                        browser_under_load_ms = round((time.monotonic() - t_bl) * 1000, 2)
                except Exception:
                    browser_under_load_ms = None
            await asyncio.gather(*tasks)
            wall_s = max(time.monotonic() - tier_start, 0.001)

            errors = errors_box[0]

            sorted_lat = sorted(latencies)
            p50 = _percentile(sorted_lat, 50)
            p95 = _percentile(sorted_lat, 95)
            p99 = _percentile(sorted_lat, 99)
            err_rate = round(errors / max(len(latencies), 1), 4)
            rps = round(len(latencies) / wall_s, 2)
            # Steady-state latency drift: compare second half mean vs first half mean
            mid = max(1, len(latencies) // 2)
            first_half = sum(latencies[:mid]) / mid
            second_half = sum(latencies[mid:]) / max(1, len(latencies) - mid)
            drift_ratio = round(second_half / max(first_half, 0.1), 2)

            passed = p95 <= max_p95 and p99 <= max_p99 and err_rate <= max_err and rps >= min_rps
            if passed:
                highest_passing_tier = tier

            tier_report = {
                "concurrency": tier,
                "total_requests": len(latencies),
                "rps": rps,
                "p50_ms": p50,
                "p95_ms": p95,
                "p99_ms": p99,
                "error_rate": err_rate,
                "steady_state_drift": drift_ratio,
                "status_counts": status_counts,
                "passed": passed,
            }
            tier_reports.append(tier_report)

            primary_target = load_cases[0]["endpoint_key"]
            evidence.append(
                {
                    "case_id": f"perf-tier-{tier}",
                    "case_name": f"性能压测 · 并发档位 {tier}（{reqs_per_tier} 请求）",
                    "target_key": primary_target,
                    "category": "performance",
                    "kind": "performance_tier",
                    "expected": {
                        "max_p95_ms": max_p95,
                        "max_p99_ms": max_p99,
                        "max_error_rate": max_err,
                        "min_rps": min_rps,
                    },
                    "actual": {
                        "p95_ms": p95,
                        "p99_ms": p99,
                        "rps": rps,
                        "error_rate": err_rate,
                        "steady_state_drift": drift_ratio,
                    },
                    "actual_present": True,
                    "actual_type": "object",
                    "passed": passed,
                    "latency_ms": p95,
                    "message": (
                        f"并发 {tier} 达标：P95={p95}ms, P99={p99}ms, "
                        f"RPS={rps}, 错误率={err_rate * 100:.1f}%"
                        if passed
                        else (
                            f"并发 {tier} 未达标：P95={p95}ms(阈值 {max_p95}), "
                            f"P99={p99}ms(阈值 {max_p99}), RPS={rps}, "
                            f"错误率={err_rate * 100:.1f}%"
                        )
                    ),
                }
            )

    browser_report: dict[str, Any] = {
        "configured": bool(browser_url),
        "url": browser_url,
        "idle_ttfb_ms": browser_idle_ms,
        "under_load_ttfb_ms": browser_under_load_ms,
        "status": "measured"
        if browser_idle_ms is not None
        else ("failed" if browser_url else "not_configured"),
    }
    return (
        {
            "status": "passed" if highest_passing_tier is not None else "failed",
            "highest_passing_tier": highest_passing_tier,
            "thresholds": {
                "max_p95_ms": max_p95,
                "max_p99_ms": max_p99,
                "max_error_rate": max_err,
                "min_rps": min_rps,
            },
            "tiers": tier_reports,
            "browser_check": browser_report,
        },
        evidence,
    )


def evaluate_compatibility_diff(
    baseline_endpoints: list[CatalogEndpoint],
    current_endpoints: list[CatalogEndpoint],
    *,
    from_version: int,
    to_version: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """比对旧版基线契约与当前版本，识别破坏性变更并生成兼容回归证据。"""
    diff = diff_catalogs(
        baseline_endpoints,
        current_endpoints,
        from_version=from_version,
        to_version=to_version,
    )
    evidence: list[dict[str, Any]] = []
    for idx, item in enumerate(diff.items):
        if item.change_type not in {"changed", "removed"}:
            continue
        evidence.append(
            {
                "case_id": f"compat-diff-{idx}",
                "case_name": f"契约兼容性检查（v{from_version} -> v{to_version}）",
                "target_key": item.key,
                "category": "compatibility",
                "kind": "contract_compatibility",
                "expected": "无破坏性契约变更",
                "actual": item.changes,
                "actual_present": True,
                "actual_type": "array",
                "passed": not item.breaking,
                "message": (
                    f"非破坏性变更：{'；'.join(item.changes)}"
                    if not item.breaking
                    else f"检测到破坏性契约变更：{'；'.join(item.changes)}"
                ),
            }
        )
    if not evidence:
        evidence.append(
            {
                "case_id": "compat-diff-clean",
                "case_name": f"契约兼容性检查（v{from_version} -> v{to_version}）",
                "target_key": "*",
                "category": "compatibility",
                "kind": "contract_compatibility",
                "expected": "无破坏性契约变更",
                "actual": "无变更",
                "actual_present": True,
                "actual_type": "string",
                "passed": True,
                "message": f"目录 v{from_version} 至 v{to_version} 未检测到破坏性契约变更",
            }
        )
    return diff.model_dump(mode="json"), evidence


def build_coverage_and_verdict(
    *,
    targets: list[dict[str, str]],
    selected_categories: list[TestCategory],
    required_categories: list[TestCategory],
    evidence_rows: list[dict[str, Any]],
    missing_evidence: list[dict[str, Any]],
    max_failed_assertions: int = 0,
) -> tuple[list[dict[str, Any]], str, dict[str, Any]]:
    """按「接口或业务场景 × 10类测试」构建覆盖矩阵并确定性计算验收结论。

    裁定规则（后端代码独立权威计算）：
    1. 必选类别存在任何有效失败证据（或总失败数超出阈值） -> ``failed``（不通过）
    2. 必选类别缺少关键证据（未执行或存在 missing_evidence 阻塞项） ->
       ``insufficient_evidence``（证据不足）
    3. 必选类别全部具备有效通过证据且无必选失败 -> ``passed``（通过）
    """
    selected_set = set(selected_categories)
    required_set = set(required_categories)

    # Index evidence by (target_key, category) and globally by category
    by_cell: dict[tuple[str, str], list[dict[str, Any]]] = {}
    by_category: dict[str, list[dict[str, Any]]] = {}
    for ev in evidence_rows:
        cat = str(ev.get("category") or "functional")
        tkey = str(ev.get("target_key") or "*")
        by_cell.setdefault((tkey, cat), []).append(ev)
        by_category.setdefault(cat, []).append(ev)

    missing_by_cell: dict[tuple[str, str], list[str]] = {}
    missing_by_cat: dict[str, list[str]] = {}
    for item in missing_evidence:
        cat = str(item.get("category") or "")
        tkey = str(item.get("target_key") or "*")
        reason = str(item.get("reason") or "关键证据缺失")
        missing_by_cell.setdefault((tkey, cat), []).append(reason)
        missing_by_cat.setdefault(cat, []).append(reason)

    matrix: list[dict[str, Any]] = []
    for target in targets:
        tkey = target["target_key"]
        cells: dict[str, dict[str, Any]] = {}
        for cat in TEST_CATEGORY_META:
            if cat not in selected_set:
                cells[cat] = {
                    "status": "not_selected",
                    "passed": 0,
                    "failed": 0,
                    "unknown": 0,
                    "evidence_ids": [],
                    "missing_reasons": [],
                }
                continue
            cell_ev = [*by_cell.get((tkey, cat), []), *by_cell.get(("*", cat), [])]
            cell_missing = [
                *missing_by_cell.get((tkey, cat), []),
                *missing_by_cell.get(("*", cat), []),
            ]
            passed_cnt = sum(1 for e in cell_ev if e.get("passed") is True)
            failed_cnt = sum(1 for e in cell_ev if e.get("passed") is False)
            unknown_cnt = sum(1 for e in cell_ev if e.get("passed") is None)
            if failed_cnt > 0:
                status = "failed"
            elif passed_cnt > 0 and not cell_missing and unknown_cnt == 0:
                status = "passed"
            elif cell_missing:
                status = "not_configured" if passed_cnt == 0 else "insufficient_evidence"
            elif unknown_cnt > 0:
                status = "insufficient_evidence"
            else:
                status = "not_configured"
            cells[cat] = {
                "status": status,
                "passed": passed_cnt,
                "failed": failed_cnt,
                "unknown": unknown_cnt,
                "evidence_ids": [str(e.get("evidence_key") or e.get("id") or "") for e in cell_ev],
                "missing_reasons": list(dict.fromkeys(cell_missing)),
            }
        matrix.append(
            {
                "target_type": target["target_type"],
                "target_key": tkey,
                "label": target["label"],
                "cells": cells,
            }
        )

    total_passed = sum(1 for e in evidence_rows if e.get("passed") is True)
    total_failed = sum(1 for e in evidence_rows if e.get("passed") is False)
    total_unknown = sum(1 for e in evidence_rows if e.get("passed") is None)

    required_failed = 0
    required_insufficient = 0
    category_verdicts: dict[str, str] = {}

    for cat in selected_categories:
        cat_ev = by_category.get(cat, [])
        cat_missing = missing_by_cat.get(cat, [])
        cat_failed = sum(1 for e in cat_ev if e.get("passed") is False)
        cat_passed = sum(1 for e in cat_ev if e.get("passed") is True)
        cat_unknown = sum(1 for e in cat_ev if e.get("passed") is None)
        if cat_failed > 0:
            category_verdicts[cat] = "failed"
            if cat in required_set:
                required_failed += cat_failed
        elif cat_passed == 0 or cat_missing or cat_unknown > 0:
            category_verdicts[cat] = "insufficient_evidence"
            if cat in required_set:
                required_insufficient += 1
        else:
            category_verdicts[cat] = "passed"

    if required_failed > max_failed_assertions:
        verdict = "failed"
    elif total_failed > max_failed_assertions:
        verdict = "failed"
    elif required_insufficient > 0 or (required_set and total_passed == 0):
        verdict = "insufficient_evidence"
    elif total_passed == 0 and total_failed == 0:
        verdict = "insufficient_evidence"
    else:
        verdict = "passed"

    summary_metrics = {
        "total_targets": len(targets),
        "total_evidence": len(evidence_rows),
        "passed_assertions": total_passed,
        "failed_assertions": total_failed,
        "unknown_assertions": total_unknown,
        "missing_evidence_count": len(missing_evidence),
        "category_verdicts": category_verdicts,
        "pass_rate": round(total_passed / max(total_passed + total_failed, 1) * 100, 1),
    }
    return matrix, verdict, summary_metrics


def compile_case_to_request(
    case_id: str,
    spec: dict[str, Any],
    *,
    runtime_headers: dict[str, str] | None = None,
) -> RequestCase:
    """将项目保存的 CaseRequestSpec 转为执行引擎的 RequestCase，复用全部受控断言与变量提取语义。"""
    assertions = [Assertion.model_validate(a) for a in (spec.get("assertions") or [])]
    if not assertions:
        assertions = [Assertion(kind="content_type", expected="application/json")]
    method = str(spec.get("method") or "GET").upper()
    # Filter headers: RequestCase only accepts JSON headers or {{var}} dynamic headers
    raw_headers = dict(spec.get("headers") or {})
    if runtime_headers:
        raw_headers.update(runtime_headers)
    safe_headers: dict[str, str] = {}
    for k, v in raw_headers.items():
        low = k.lower()
        if low in {"accept", "content-type"}:
            if v == "application/json":
                safe_headers[k] = v
        elif "{{" in str(v) and "}}" in str(v):
            safe_headers[k] = str(v)
    return RequestCase.model_validate(
        {
            "id": re.sub(r"[^A-Za-z0-9_-]", "-", case_id)[:64] or "case-1",
            "method": method,
            "path": str(spec.get("path") or "/"),
            "query": {str(k): str(v) for k, v in (spec.get("query") or {}).items()},
            "headers": safe_headers,
            "body": spec.get("body") if method not in {"GET", "HEAD", "OPTIONS"} else None,
            "assertions": [a.model_dump(mode="json") for a in assertions],
            "extract": list(spec.get("extract") or []),
            "depends_on": list(spec.get("depends_on") or []),
            "always_run": bool(spec.get("always_run", False)),
        }
    )


def _to_path_template(path: str) -> str:
    """将含 ``{{var}}`` 占位的具体路径归一化为受控 ``{var}`` 路径模板。"""
    clean = path.split("?", 1)[0]
    return re.sub(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}", r"{\1}", clean)


async def execute_case_batch(
    *,
    execution_service: ExecutionService,
    origin: str,
    allowed_methods: list[str],
    path_templates: list[str],
    auth_ref: dict[str, Any] | None,
    variables: dict[str, Any],
    requests: list[RequestCase],
    engine: str = "native",
    timeout_ms: int = 30_000,
    strict_scope: bool = True,
    runtime_secrets: dict[str, str] | None = None,
) -> dict[str, Any]:
    """统一通过 ExecutionService 执行一组 RequestCase，遵守本地目标与环境白名单策略。"""
    if len(requests) > 50:
        return {
            "status": "error",
            "error_kind": "too_many_requests",
            "executions": [],
        }
    if strict_scope and allowed_methods and path_templates:
        methods = sorted(set(allowed_methods))
        templates = list(dict.fromkeys(path_templates))
    else:
        methods = sorted({*allowed_methods, *(r.method for r in requests)})
        derived_templates = [_to_path_template(r.path) for r in requests]
        templates = list(dict.fromkeys([*path_templates, *derived_templates]))
    plan_payload = {
        "schema_version": "1",
        "origin": origin,
        "allowed_methods": methods,
        "path_templates": templates[:50],
        "auth_ref": auth_ref,
        "variables": variables,
        "requests": [r.model_dump(mode="json") for r in requests],
        "max_requests": min(50, max(1, len(requests))),
        "request_timeout_ms": min(15_000, timeout_ms),
        "timeout_ms": max(1000, min(120_000, timeout_ms)),
        "delay_ms": 20,
    }
    try:
        plan = ExecutionPlan.model_validate(plan_payload)
        allowed_auth_vars = [
            *execution_service.settings.target_auth_env_vars,
            *(runtime_secrets.keys() if runtime_secrets else ()),
        ]
        validate_scope(
            plan,
            execution_service.settings.target_allowed_origins,
            allowed_auth_vars,
        )
        driver = execution_service.resolve_engine(engine)
    except Exception as err:
        return {"status": "error", "error_kind": str(err) or "invalid_plan", "executions": []}
    return await execution_service.run_plan(plan, driver, runtime_secrets=runtime_secrets)


def _to_ws_origin(origin: str) -> str:
    """将 http(s) 目标基址转换为对应的 ws(s) 长连接基址。"""
    clean = origin.strip().rstrip("/")
    if clean.startswith("https://"):
        return "wss://" + clean[len("https://") :]
    if clean.startswith("http://"):
        return "ws://" + clean[len("http://") :]
    return clean


async def execute_websocket_case(
    *,
    streams: Any,
    settings: Any,
    origin: str,
    spec: dict[str, Any],
    auth_ref: dict[str, Any] | None = None,
    category: str = "functional",
) -> dict[str, Any]:
    """在工作台验收中执行单条 WebSocket 长连接用例并返回与 HTTP 用例兼容的断言与证据结构。

    安全与隔离边界：
    - 复用 ``WebSocketTestClient`` + ``StreamStart`` 与 ``persist_history=False``，
      完整遵守目标白名单、禁止重定向、请求头保护与字节/时长上限，且不污染长连接历史表；
    - 仅在 ``auth_mode != 'none'`` 时从 ``TARGET_AUTH_ENV_VARS`` 允许列表实时读取凭据，
      所有返回帧摘要均经 ``Context`` 脱敏。
    """
    from api_agent.streams.client import WebSocketTestClient
    from api_agent.streams.schemas import StreamStart

    ws_origin = _to_ws_origin(origin)
    raw_path = str(spec.get("path") or "/")
    if not raw_path.startswith("/"):
        raw_path = "/" + raw_path
    query_dict = {
        str(k): str(v)
        for k, v in (spec.get("query") or {}).items()
        if str(k).strip() and v is not None
    }
    target_url = f"{ws_origin}{raw_path}"
    if query_dict:
        sep = "&" if "?" in target_url else "?"
        target_url = f"{target_url}{sep}{urlencode(query_dict)}"

    headers: dict[str, str] = {}
    secret_pool: list[str] = []
    if spec.get("auth_mode") != "none" and isinstance(auth_ref, dict):
        env_var = str(auth_ref.get("env_var") or "").strip()
        kind = str(auth_ref.get("kind") or "bearer").lower()
        if env_var:
            if env_var not in list(getattr(settings, "target_auth_env_vars", []) or []):
                return {
                    "status": "error",
                    "error_kind": "auth_reference_not_allowed",
                    "executions": [],
                }
            secret_val = os.environ.get(env_var, "")
            if not secret_val:
                return {
                    "status": "error",
                    "error_kind": "auth_reference_unavailable",
                    "executions": [],
                }
            header_name = str(auth_ref.get("header_name") or "Authorization").strip()
            headers[header_name or "Authorization"] = (
                f"Bearer {secret_val}" if kind == "bearer" else secret_val
            )
            secret_pool.append(secret_val)

    subprotocols: list[str] = [
        str(s).strip() for s in (spec.get("subprotocols") or []) if str(s).strip()
    ]
    for k, v in (spec.get("headers") or {}).items():
        key_str = str(k).strip()
        val_str = str(v)
        if not key_str:
            continue
        low = key_str.lower()
        if low == "sec-websocket-protocol":
            for part in val_str.split(","):
                tok = part.strip()
                if tok and tok not in subprotocols:
                    subprotocols.append(tok)
            continue
        if low in RESERVED_HEADERS:
            continue
        headers[key_str] = val_str

    try:
        validate_headers(headers)
    except TargetError as err:
        return {"status": "error", "error_kind": str(err) or "invalid_headers", "executions": []}

    raw_msgs = spec.get("messages")
    if not raw_msgs:
        raw_msgs = spec.get("send")
    if not raw_msgs and spec.get("body") is not None:
        raw_body = spec.get("body")
        if isinstance(raw_body, list):
            raw_msgs = raw_body
        elif isinstance(raw_body, str) and raw_body != "":
            raw_msgs = [raw_body]
    messages: list[str] = []
    if isinstance(raw_msgs, list):
        for item in raw_msgs[:20]:
            if item is None:
                continue
            messages.append(item if isinstance(item, str) else json.dumps(item, ensure_ascii=False))

    raw_expect = spec.get("expect_handshake_status")
    expect_status = (
        int(raw_expect) if raw_expect is not None else (401 if category == "auth" else 101)
    )
    send_msgs = messages if expect_status == 101 else []
    raw_duration = int(spec.get("ws_max_duration_ms") or (2200 if send_msgs else 1500))
    max_duration_ms = 1200 if expect_status != 101 else max(1200, min(raw_duration, 10_000))

    try:
        payload = StreamStart(
            kind="websocket",
            url=target_url,
            headers=headers,
            subprotocols=subprotocols[:5],
            max_events=60,
            max_duration_ms=max_duration_ms,
            connect_timeout_ms=5000,
            ping_interval_ms=0,
            send=send_msgs,
            send_interval_ms=220,
        )
    except Exception as err:
        return {"status": "error", "error_kind": str(err) or "invalid_ws_spec", "executions": []}

    t0 = time.monotonic()
    client = WebSocketTestClient(streams, getattr(settings, "target_allowed_origins", []))
    try:
        result = await client.execute(payload, persist_history=False)
    except TargetError as err:
        return {"status": "error", "error_kind": str(err) or "target_rejected", "executions": []}
    except ValueError as err:
        return {"status": "error", "error_kind": str(err) or "ws_start_failed", "executions": []}

    latency_ms = round((time.monotonic() - t0) * 1000, 2)
    session_info = result.get("session") or {}
    events = result.get("events") or []

    opened = bool(session_info.get("opened_at")) or any(ev.get("kind") == "open" for ev in events)
    actual_http_status = 101 if opened else session_info.get("http_status")
    raw_err = session_info.get("error_kind")
    close_code = session_info.get("close_code")
    sent_count = int(session_info.get("sent_count") or 0)
    in_events = [
        ev for ev in events if ev.get("direction") == "in" and ev.get("kind") in {"text", "binary"}
    ]

    ctx = Context(secret_pool)
    transcript_parts: list[str] = []
    for ev in events:
        data_text = ev.get("data")
        if data_text:
            transcript_parts.append(ctx.text(str(data_text)))
    response_body = "\n".join(transcript_parts)[:32_768]

    assertions: list[dict[str, Any]] = []
    if expect_status == 101:
        hs_passed = opened and actual_http_status == 101
        hs_actual: Any = actual_http_status if actual_http_status is not None else raw_err
        hs_msg = (
            "WebSocket 握手升级成功（HTTP 101）"
            if hs_passed
            else (
                f"WebSocket 握手被拒绝（HTTP {actual_http_status}）"
                if actual_http_status is not None
                else f"无法建立 WebSocket 连接（{raw_err or 'connect_failed'}）"
            )
        )
        assertions.append(
            {
                "index": 0,
                "kind": "ws_handshake",
                "pointer": "",
                "expected": 101,
                "actual": hs_actual,
                "actual_present": hs_actual is not None,
                "actual_type": "integer" if isinstance(hs_actual, int) else "string",
                "passed": hs_passed,
                "message": hs_msg,
            }
        )
    elif expect_status in {401, 403}:
        hs_passed = (not opened) and actual_http_status in {401, 403}
        hs_actual = actual_http_status if actual_http_status is not None else raw_err
        if hs_passed:
            hs_msg = f"非法凭证握手已被拒绝（HTTP {actual_http_status}）"
        elif opened:
            hs_msg = "携带非法凭证仍完成了 WebSocket 握手升级（HTTP 101），疑似缺少握手鉴权"
        elif actual_http_status is not None:
            hs_msg = f"握手返回 HTTP {actual_http_status}（期望 401/403 拒绝）"
        else:
            hs_msg = f"无法连接 WebSocket 服务进行鉴权验证（{raw_err or 'connect_failed'}）"
        assertions.append(
            {
                "index": 0,
                "kind": "ws_handshake",
                "pointer": "",
                "expected": [401, 403],
                "actual": hs_actual,
                "actual_present": hs_actual is not None,
                "actual_type": "integer" if isinstance(hs_actual, int) else "string",
                "passed": hs_passed,
                "message": hs_msg,
            }
        )
    else:
        hs_passed = actual_http_status == expect_status
        hs_actual = actual_http_status if actual_http_status is not None else raw_err
        assertions.append(
            {
                "index": 0,
                "kind": "ws_handshake",
                "pointer": "",
                "expected": expect_status,
                "actual": hs_actual,
                "actual_present": hs_actual is not None,
                "actual_type": "integer" if isinstance(hs_actual, int) else "string",
                "passed": hs_passed,
                "message": (
                    f"WebSocket 握手状态码符合预期（{actual_http_status}）"
                    if hs_passed
                    else f"WebSocket 握手状态码为 {hs_actual}（期望 {expect_status}）"
                ),
            }
        )

    if expect_status == 101 and opened:
        abnormal_close = close_code in {1011, 1002, 1003}
        first_preview = ctx.text(str(in_events[0].get("data") or ""))[:120] if in_events else ""
        if send_msgs:
            if category == "functional":
                ex_passed = sent_count > 0 and len(in_events) > 0 and not abnormal_close
                if ex_passed:
                    ex_msg = f"已发送 {sent_count} 条消息并收到 {len(in_events)} 条服务端响应帧" + (
                        f"（样例：{first_preview}）" if first_preview else ""
                    )
                elif abnormal_close:
                    ex_msg = f"服务端异常断开连接（close_code={close_code}）"
                elif sent_count == 0:
                    ex_msg = "未能成功发送预置 WebSocket 探测消息"
                else:
                    ex_msg = f"已发送 {sent_count} 条消息，但在观察窗口内未收到服务端回复帧"
                assertions.append(
                    {
                        "index": 1,
                        "kind": "ws_exchange",
                        "pointer": "",
                        "expected": "发送 ≥1 条消息并收到回复（无异常关闭）",
                        "actual": {
                            "sent": sent_count,
                            "received": len(in_events),
                            "close_code": close_code,
                        },
                        "actual_present": True,
                        "actual_type": "object",
                        "passed": ex_passed,
                        "message": ex_msg,
                    }
                )
            else:
                ex_passed = sent_count > 0 and not abnormal_close
                ex_msg = (
                    f"已发送 {sent_count} 条探测帧，服务端平稳处理"
                    f"（收到 {len(in_events)} 条响应，关闭码：{close_code or '正常保持'}）"
                    if ex_passed
                    else (
                        "探测帧引发异常断连或发送失败"
                        f"（sent={sent_count}, close_code={close_code}）"
                    )
                )
                assertions.append(
                    {
                        "index": 1,
                        "kind": "ws_exchange",
                        "pointer": "",
                        "expected": "服务端平稳处理异常/边界帧（无 1011 内部错误断连）",
                        "actual": {
                            "sent": sent_count,
                            "received": len(in_events),
                            "close_code": close_code,
                        },
                        "actual_present": True,
                        "actual_type": "object",
                        "passed": ex_passed,
                        "message": ex_msg,
                    }
                )
        else:
            ex_passed = not abnormal_close
            assertions.append(
                {
                    "index": 1,
                    "kind": "ws_exchange",
                    "pointer": "",
                    "expected": "握手后连接保持稳定（无 1011 内部错误断连）",
                    "actual": {"received": len(in_events), "close_code": close_code},
                    "actual_present": True,
                    "actual_type": "object",
                    "passed": ex_passed,
                    "message": (
                        f"长连接握手后稳定运行（收到 {len(in_events)} 条服务端事件）"
                        if ex_passed
                        else f"连接后发生服务端异常断开（close_code={close_code}）"
                    ),
                }
            )

    all_passed = bool(assertions) and all(a.get("passed") is True for a in assertions)
    if all_passed:
        status_out = "passed"
        eff_err: str | None = None
    elif actual_http_status is None:
        status_out = "error"
        eff_err = str(raw_err or "connect_failed")
    else:
        status_out = "failed"
        eff_err = None

    return {
        "status": status_out,
        "executions": [
            {
                "id": "ws-case",
                "status": status_out,
                "http_status": actual_http_status,
                "response_time_ms": latency_ms,
                "error_kind": eff_err,
                "assertions": assertions,
                "response": {
                    "body": response_body,
                    "protocol": "websocket",
                    "sent_count": sent_count,
                    "inbound_count": len(in_events),
                    "close_code": close_code,
                },
            }
        ],
    }

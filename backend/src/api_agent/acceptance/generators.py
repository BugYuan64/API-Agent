"""Deterministic contract data generator and Agent-assisted case draft enricher."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from copy import deepcopy
from typing import Any

from pydantic import BaseModel, Field, JsonValue

from api_agent.acceptance.schemas import CaseRequestSpec, TestCategory
from api_agent.agent.service import AgentError
from api_agent.execution.schemas import Assertion
from api_agent.projects.catalog_schemas import CatalogEndpoint

MAX_CASES_PER_ENDPOINT = 12

COMPATIBILITY_HEADERS = (
    ("Cache-Control", "no-cache"),
    ("Accept-Language", "zh-CN"),
    ("X-Request-Trace", "probe-1"),
    ("Accept-Language", "en-US"),
    ("Cache-Control", "max-age=0"),
    ("Pragma", "no-cache"),
    ("Accept-Encoding", "identity"),
    ("Accept-Language", "zh-CN,en;q=0.5"),
    ("Cache-Control", "no-store"),
    ("Accept-Language", "*"),
    ("Cache-Control", "no-transform"),
)

_PATH_PARAM_RE = re.compile(r"\{([^}]+)\}")
_POSITIVE_INT_PARAM_RE = re.compile(
    r"(?:^|_)(?:id|page|pagenum|pagesize|limit|offset|size|count|num|index|top)$",
    re.I,
)
_PAGINATION_SIZE_PARAM_RE = re.compile(r"(?:pagesize|per_page|limit|size|max_results)$", re.I)
_SEARCH_QUERY_PARAM_RE = re.compile(r"(?:keyword|query|search|q|name|question|text)$", re.I)


def case_spec_fingerprint(endpoint_key: str, spec: dict[str, Any]) -> str:
    """计算单条测试用例的规范化请求特征指纹，防止同一接口生成完全重复的用例。"""
    method = str(spec.get("method") or "GET").upper()
    path = str(spec.get("path") or "").strip()
    query = spec.get("query") if isinstance(spec.get("query"), dict) else {}
    headers = spec.get("headers") if isinstance(spec.get("headers"), dict) else {}
    body = spec.get("body")
    messages = spec.get("messages") if isinstance(spec.get("messages"), list) else []
    assertions = spec.get("assertions") if isinstance(spec.get("assertions"), list) else []
    canonical = {
        "ek": endpoint_key,
        "m": method,
        "p": path,
        "q": sorted((str(k), str(v)) for k, v in query.items()),
        "h": sorted((str(k).lower(), str(v)) for k, v in headers.items()),
        "b": body,
        "ws": [str(x) for x in messages],
        "ws_st": spec.get("expect_handshake_status"),
        "a": assertions,
    }
    encoded = json.dumps(canonical, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:32]


def _is_sse_endpoint(endpoint: CatalogEndpoint) -> bool:
    if endpoint.protocol == "sse":
        return True
    for resp in endpoint.responses:
        if "text/event-stream" in (resp.content_type or "").lower():
            return True
    return False


def _invalid_format_value(fmt: str) -> tuple[str, str] | None:
    norm = fmt.strip().lower()
    if norm == "email":
        return ("not-an-email", "非法邮箱格式")
    if norm == "date":
        return ("2026-13-45", "非法日期格式")
    if norm in {"date-time", "datetime"}:
        return ("2026-13-45T99:99:99Z", "非法日期时间格式")
    if norm == "uuid":
        return ("not-a-valid-uuid", "非法 UUID 格式")
    if norm in {"uri", "url"}:
        return ("not-a-valid-uri", "非法 URI 格式")
    return None


def _fit_string_length(val: str, schema: dict[str, Any]) -> str:
    min_len = schema.get("minLength")
    max_len = schema.get("maxLength")
    out = val
    if isinstance(min_len, int) and min_len > len(out):
        pad_len = min(min_len, 64) - len(out)
        if pad_len > 0:
            out = out + ("a" * pad_len)
    if isinstance(max_len, int) and max_len > 0 and len(out) > max_len:
        out = out[:max_len]
    return out


def _valid_value_for_schema(
    name: str,
    schema: dict[str, Any] | None,
    *,
    depth: int = 0,
) -> Any:
    """依据 OpenAPI Schema 约束（example/default/enum/format/pattern/边界）生成合法样例。"""
    prop = schema if isinstance(schema, dict) else {}
    if prop.get("example") is not None:
        return deepcopy(prop["example"])
    if prop.get("default") is not None:
        return deepcopy(prop["default"])
    if isinstance(prop.get("enum"), list) and prop["enum"]:
        return deepcopy(prop["enum"][0])

    ptype = str(prop.get("type") or "string").lower()
    if ptype in {"integer", "number"}:
        low = prop.get("minimum")
        ex_low = prop.get("exclusiveMinimum")
        high = prop.get("maximum")
        ex_high = prop.get("exclusiveMaximum")
        val: int | float = 1
        if isinstance(low, (int, float)):
            val = low
        elif isinstance(ex_low, (int, float)):
            val = ex_low + (1 if ptype == "integer" else 0.5)
        if isinstance(high, (int, float)) and val > high:
            val = high
        if isinstance(ex_high, (int, float)) and val >= ex_high:
            val = ex_high - (1 if ptype == "integer" else 0.5)
        return int(val) if ptype == "integer" else val

    if ptype == "boolean":
        return True

    if ptype == "array":
        min_items = prop.get("minItems")
        count = min(int(min_items), 3) if isinstance(min_items, int) and min_items > 0 else 0
        if count <= 0:
            return []
        item_schema = prop.get("items") if isinstance(prop.get("items"), dict) else {}
        return [
            _valid_value_for_schema(f"{name}_item", item_schema, depth=depth + 1)
            for _ in range(count)
        ]

    if ptype == "object":
        if depth >= 2:
            return {}
        nested_props = prop.get("properties")
        if isinstance(nested_props, dict) and nested_props:
            req = list(prop.get("required") or [])
            keys = req[:6] or list(nested_props.keys())[:4]
            return {
                k: _valid_value_for_schema(k, nested_props.get(k), depth=depth + 1)
                for k in keys
                if k in nested_props
            }
        return {}

    fmt = str(prop.get("format") or "").lower()
    pattern = str(prop.get("pattern") or "")
    lower_name = name.lower()
    if fmt == "email" or "email" in lower_name:
        base = "tester@example.com"
    elif fmt == "date":
        base = "2026-12-04"
    elif fmt in {"date-time", "datetime"}:
        base = "2026-12-04T10:00:00Z"
    elif fmt == "uuid":
        base = "00000000-0000-4000-8000-000000000001"
    elif fmt in {"uri", "url"}:
        base = "https://example.com/resource"
    elif "phone" in lower_name or "1[3-9]" in pattern:
        base = "13800138000"
    elif "password" in lower_name:
        base = "Test123456"
    else:
        base = f"sample_{name}"
    return _fit_string_length(base, prop)


def _concrete_path(endpoint: CatalogEndpoint, override_params: dict[str, Any] | None = None) -> str:
    """用参数样例或覆盖值将模板路径填充为具体可请求路径。"""
    overrides = override_params or {}
    path_defaults: dict[str, Any] = {}
    for param in endpoint.parameters:
        if param.location == "path":
            if param.example is not None:
                path_defaults[param.name] = param.example
            else:
                schema = {**(param.schema_definition or {}), "type": param.param_type}
                path_defaults[param.name] = _valid_value_for_schema(param.name, schema)

    def repl(match: re.Match[str]) -> str:
        name = match.group(1)
        val = overrides.get(name, path_defaults.get(name, "1"))
        return str(val)

    return _PATH_PARAM_RE.sub(repl, endpoint.path)


def _valid_query(endpoint: CatalogEndpoint) -> dict[str, str]:
    query: dict[str, str] = {}
    for param in endpoint.parameters:
        if param.location != "query":
            continue
        schema = {**(param.schema_definition or {}), "type": param.param_type}
        has_default = schema.get("default") is not None
        if param.required or param.example is not None or has_default:
            val = (
                param.example
                if param.example is not None
                else _valid_value_for_schema(param.name, schema)
            )
            query[param.name] = str(val)
    return query


_GENERIC_PLACEHOLDERS = frozenset({"example", "string", "sample"})


def _repair_placeholder_against_schema(name: str, value: Any, prop: dict[str, Any]) -> Any:
    """将解析器回退生成的通用占位符（如 'example'/'string'）修正为满足 Schema 约束的合法样例。"""
    if not isinstance(prop, dict):
        return value
    if isinstance(value, str) and value.strip().lower() in _GENERIC_PLACEHOLDERS:
        needs_fix = (
            bool(prop.get("format"))
            or bool(prop.get("pattern"))
            or bool(prop.get("enum"))
            or (isinstance(prop.get("minLength"), int) and len(value) < prop["minLength"])
            or (isinstance(prop.get("maxLength"), int) and len(value) > prop["maxLength"])
            or "phone" in name.lower()
            or "email" in name.lower()
            or "password" in name.lower()
        )
        if needs_fix:
            return _valid_value_for_schema(name, prop)
    return value


def _valid_body(endpoint: CatalogEndpoint) -> Any:
    if endpoint.method in {"GET", "HEAD", "OPTIONS", "WEBSOCKET"}:
        return None
    schema = endpoint.request_schema or {}
    props = schema.get("properties") if isinstance(schema, dict) else None
    if endpoint.request_example is not None:
        body = deepcopy(endpoint.request_example)
        if isinstance(body, dict) and isinstance(props, dict):
            for name, prop in props.items():
                if name in body and isinstance(prop, dict):
                    body[name] = _repair_placeholder_against_schema(name, body[name], prop)
        return body
    if isinstance(props, dict) and props:
        return {
            name: _valid_value_for_schema(name, prop if isinstance(prop, dict) else {})
            for name, prop in props.items()
        }
    return None


def _success_assertions(endpoint: CatalogEndpoint) -> list[Assertion]:
    """根据契约响应定义构造确定性正向断言（状态码、协议 Content-Type 与核心字段）。"""
    assertions: list[Assertion] = []
    success_specs = [
        resp
        for resp in endpoint.responses
        if resp.status.isdigit() and 200 <= int(resp.status) < 300
    ]
    expected_status = int(success_specs[0].status) if success_specs else 200
    assertions.append(Assertion(kind="status", expected=expected_status))

    primary_resp = success_specs[0] if success_specs else None
    if _is_sse_endpoint(endpoint):
        # execution/schemas.py restricts content_type assertions to application/json;
        # SSE endpoints verify status only so streaming responses are never falsely rejected.
        return assertions

    if primary_resp and "json" in (primary_resp.content_type or "application/json").lower():
        assertions.append(Assertion(kind="content_type", expected="application/json"))
        schema = primary_resp.body_schema or {}
        props = schema.get("properties") if isinstance(schema, dict) else None
        if isinstance(props, dict):
            required_fields = list(schema.get("required") or [])
            priority_keys = list(dict.fromkeys([*required_fields, *list(props.keys())[:4]]))[:4]
            for field_name in priority_keys:
                pointer = "/" + str(field_name).replace("~", "~0").replace("/", "~1")
                assertions.append(Assertion(kind="json_exists", pointer=pointer))
                # If nested `data` object declares properties (e.g. `list`, `total`, `token`),
                # assert top nested field.
                sub_schema = props.get(field_name)
                if (
                    field_name == "data"
                    and isinstance(sub_schema, dict)
                    and isinstance(sub_schema.get("properties"), dict)
                ):
                    for sub_key in list(sub_schema["properties"].keys())[:2]:
                        sub_ptr = f"/data/{str(sub_key).replace('~', '~0').replace('/', '~1')}"
                        assertions.append(Assertion(kind="json_exists", pointer=sub_ptr))
    return assertions[:12]


def generate_deterministic_data(endpoint: CatalogEndpoint) -> dict[str, Any]:
    """基于接口契约生成完整边界与负向测试数据矩阵（路径/查询/请求体全维度覆盖）。"""
    valid_path = _concrete_path(endpoint)
    valid_query = _valid_query(endpoint)
    valid_body = _valid_body(endpoint)
    variants: dict[str, Any] = {
        "valid": {
            "path": valid_path,
            "query": valid_query,
            "body": valid_body,
        },
        "boundary": [],
        "negative": [],
    }

    # 1. Path parameter boundaries & type errors
    for param in endpoint.parameters:
        if param.location != "path":
            continue
        schema = param.schema_definition or {}
        ptype = param.param_type.lower()
        if ptype in {"integer", "number"}:
            variants["negative"].append(
                {
                    "label": f"路径参数 {param.name} 类型错误（非数字）",
                    "boundary_group": "path",
                    "mutation": "wrong_type",
                    "field": param.name,
                    "path": _concrete_path(endpoint, {param.name: "not_an_integer"}),
                }
            )
            if ptype == "integer":
                variants["boundary"].append(
                    {
                        "label": f"路径参数 {param.name} 传入小数（期望整型）",
                        "boundary_group": "path",
                        "mutation": "float_for_integer",
                        "field": param.name,
                        "path": _concrete_path(endpoint, {param.name: "1.5"}),
                    }
                )
            if isinstance(schema.get("minimum"), (int, float)):
                low_val = schema["minimum"] - 1
                variants["boundary"].append(
                    {
                        "label": f"路径参数 {param.name} 低于最小值({schema['minimum']})",
                        "boundary_group": "path",
                        "mutation": "below_minimum",
                        "field": param.name,
                        "path": _concrete_path(endpoint, {param.name: low_val}),
                    }
                )
            else:
                variants["boundary"].append(
                    {
                        "label": f"路径参数 {param.name} 零值/负值边界(-1)",
                        "boundary_group": "path",
                        "mutation": "below_minimum",
                        "field": param.name,
                        "path": _concrete_path(endpoint, {param.name: -1}),
                    }
                )
            if isinstance(schema.get("maximum"), (int, float)):
                high_val = schema["maximum"] + 1
                variants["boundary"].append(
                    {
                        "label": f"路径参数 {param.name} 超出最大值({schema['maximum']})",
                        "boundary_group": "path",
                        "mutation": "above_maximum",
                        "field": param.name,
                        "path": _concrete_path(endpoint, {param.name: high_val}),
                    }
                )
            else:
                variants["boundary"].append(
                    {
                        "label": f"路径参数 {param.name} 超大值边界(2147483648)",
                        "boundary_group": "path",
                        "mutation": "above_maximum",
                        "field": param.name,
                        "path": _concrete_path(endpoint, {param.name: 2147483648}),
                    }
                )
        else:
            if isinstance(schema.get("minLength"), int) and schema["minLength"] > 1:
                short_val = "a" * (schema["minLength"] - 1)
                variants["boundary"].append(
                    {
                        "label": f"路径参数 {param.name} 低于 minLength({schema['minLength']})",
                        "boundary_group": "path",
                        "mutation": "below_min_length",
                        "field": param.name,
                        "path": _concrete_path(endpoint, {param.name: short_val}),
                    }
                )
            if isinstance(schema.get("maxLength"), int):
                over_val = "x" * min(schema["maxLength"] + 1, 128)
                variants["boundary"].append(
                    {
                        "label": f"路径参数 {param.name} 超出 maxLength({schema['maxLength']})",
                        "boundary_group": "path",
                        "mutation": "above_max_length",
                        "field": param.name,
                        "path": _concrete_path(endpoint, {param.name: over_val}),
                    }
                )
            if isinstance(schema.get("enum"), list) and schema["enum"]:
                variants["boundary"].append(
                    {
                        "label": f"路径参数 {param.name} 非法枚举值",
                        "boundary_group": "path",
                        "mutation": "invalid_enum",
                        "field": param.name,
                        "path": _concrete_path(endpoint, {param.name: "__invalid_enum__"}),
                    }
                )

    # 2. Query parameter negative & boundary variants
    for param in endpoint.parameters:
        if param.location != "query":
            continue
        schema = param.schema_definition or {}
        ptype = param.param_type.lower()
        if param.required:
            q_missing = {k: v for k, v in valid_query.items() if k != param.name}
            variants["negative"].append(
                {
                    "label": f"缺少必填查询参数 {param.name}",
                    "boundary_group": "query",
                    "mutation": "missing",
                    "field": param.name,
                    "query": q_missing,
                }
            )
            variants["negative"].append(
                {
                    "label": f"查询参数 {param.name} 为空字符串",
                    "boundary_group": "query",
                    "mutation": "empty_string",
                    "field": param.name,
                    "query": {**valid_query, param.name: ""},
                }
            )
            if ptype == "string":
                variants["boundary"].append(
                    {
                        "label": f"查询参数 {param.name} 仅包含空白字符",
                        "boundary_group": "query",
                        "mutation": "whitespace_only",
                        "field": param.name,
                        "query": {**valid_query, param.name: "   "},
                    }
                )

        if ptype in {"integer", "number"}:
            variants["negative"].append(
                {
                    "label": f"查询参数 {param.name} 类型错误（非数字）",
                    "boundary_group": "query",
                    "mutation": "wrong_type",
                    "field": param.name,
                    "query": {**valid_query, param.name: "not_a_number"},
                }
            )
            if ptype == "integer":
                variants["boundary"].append(
                    {
                        "label": f"查询参数 {param.name} 传入小数(1.5)",
                        "boundary_group": "query",
                        "mutation": "float_for_integer",
                        "field": param.name,
                        "query": {**valid_query, param.name: "1.5"},
                    }
                )
            if isinstance(schema.get("minimum"), (int, float)):
                variants["boundary"].append(
                    {
                        "label": f"查询参数 {param.name} 低于最小值({schema['minimum']})",
                        "boundary_group": "query",
                        "mutation": "below_minimum",
                        "field": param.name,
                        "query": {**valid_query, param.name: str(schema["minimum"] - 1)},
                    }
                )
            elif isinstance(schema.get("exclusiveMinimum"), (int, float)):
                ex_min = schema["exclusiveMinimum"]
                variants["boundary"].append(
                    {
                        "label": f"查询参数 {param.name} 触碰 exclusiveMinimum({ex_min})",
                        "boundary_group": "query",
                        "mutation": "exclusive_minimum",
                        "field": param.name,
                        "query": {**valid_query, param.name: str(ex_min)},
                    }
                )
            elif _POSITIVE_INT_PARAM_RE.search(param.name):
                variants["boundary"].append(
                    {
                        "label": f"查询参数 {param.name} 零/负边界(-1)",
                        "boundary_group": "query",
                        "mutation": "below_minimum",
                        "field": param.name,
                        "query": {**valid_query, param.name: "-1"},
                    }
                )

            if isinstance(schema.get("maximum"), (int, float)):
                variants["boundary"].append(
                    {
                        "label": f"查询参数 {param.name} 超出最大值({schema['maximum']})",
                        "boundary_group": "query",
                        "mutation": "above_maximum",
                        "field": param.name,
                        "query": {**valid_query, param.name: str(schema["maximum"] + 1)},
                    }
                )
            elif isinstance(schema.get("exclusiveMaximum"), (int, float)):
                ex_max = schema["exclusiveMaximum"]
                variants["boundary"].append(
                    {
                        "label": f"查询参数 {param.name} 触碰 exclusiveMaximum({ex_max})",
                        "boundary_group": "query",
                        "mutation": "exclusive_maximum",
                        "field": param.name,
                        "query": {**valid_query, param.name: str(ex_max)},
                    }
                )
            elif _PAGINATION_SIZE_PARAM_RE.search(param.name):
                variants["boundary"].append(
                    {
                        "label": f"查询参数 {param.name} 超大分页上限(10000)",
                        "boundary_group": "query",
                        "mutation": "above_maximum",
                        "field": param.name,
                        "query": {**valid_query, param.name: "10000"},
                    }
                )
        else:
            if isinstance(schema.get("minLength"), int) and schema["minLength"] > 1:
                variants["boundary"].append(
                    {
                        "label": f"查询参数 {param.name} 低于 minLength({schema['minLength']})",
                        "boundary_group": "query",
                        "mutation": "below_min_length",
                        "field": param.name,
                        "query": {**valid_query, param.name: "a" * (schema["minLength"] - 1)},
                    }
                )
            if isinstance(schema.get("maxLength"), int):
                variants["boundary"].append(
                    {
                        "label": f"查询参数 {param.name} 超出 maxLength({schema['maxLength']})",
                        "boundary_group": "query",
                        "mutation": "above_max_length",
                        "field": param.name,
                        "query": {
                            **valid_query,
                            param.name: "x" * min(int(schema["maxLength"]) + 1, 256),
                        },
                    }
                )
            elif _SEARCH_QUERY_PARAM_RE.search(param.name):
                variants["boundary"].append(
                    {
                        "label": f"查询参数 {param.name} 超长输入边界(256字符)",
                        "boundary_group": "query",
                        "mutation": "above_max_length",
                        "field": param.name,
                        "query": {**valid_query, param.name: "x" * 256},
                    }
                )
            if isinstance(schema.get("enum"), list) and schema["enum"]:
                variants["boundary"].append(
                    {
                        "label": f"查询参数 {param.name} 非法枚举值",
                        "boundary_group": "query",
                        "mutation": "invalid_enum",
                        "field": param.name,
                        "query": {**valid_query, param.name: "__invalid_enum__"},
                    }
                )
            fmt_bad = _invalid_format_value(str(schema.get("format") or ""))
            if fmt_bad is not None:
                variants["boundary"].append(
                    {
                        "label": f"查询参数 {param.name} {fmt_bad[1]}",
                        "boundary_group": "query",
                        "mutation": "invalid_format",
                        "field": param.name,
                        "query": {**valid_query, param.name: fmt_bad[0]},
                    }
                )
            if isinstance(schema.get("pattern"), str) and schema["pattern"]:
                variants["boundary"].append(
                    {
                        "label": f"查询参数 {param.name} 不符合正则约束",
                        "boundary_group": "query",
                        "mutation": "invalid_pattern",
                        "field": param.name,
                        "query": {**valid_query, param.name: "__invalid_pattern__"},
                    }
                )

    # 3. Body negative & boundary variants
    if isinstance(valid_body, dict) and isinstance(endpoint.request_schema, dict):
        props = endpoint.request_schema.get("properties") or {}
        required = list(endpoint.request_schema.get("required") or [])
        if endpoint.request_body_required and required:
            variants["negative"].append(
                {
                    "label": "请求体为空对象 {}",
                    "boundary_group": "body",
                    "mutation": "empty_body",
                    "field": required[0],
                    "body": {},
                }
            )
        constrained_optional = [
            k
            for k, p in (props.items() if isinstance(props, dict) else [])
            if k not in required
            and isinstance(p, dict)
            and any(
                p.get(c) is not None
                for c in (
                    "enum",
                    "format",
                    "pattern",
                    "minimum",
                    "maximum",
                    "exclusiveMinimum",
                    "exclusiveMaximum",
                    "minLength",
                    "maxLength",
                    "minItems",
                    "maxItems",
                )
            )
        ]
        target_fields = list(
            dict.fromkeys([*required[:8], *constrained_optional[:6], *list(props.keys())[:4]])
        )[:12]
        for field in target_fields:
            prop = props.get(field) if isinstance(props, dict) else {}
            if not isinstance(prop, dict):
                prop = {}
            ptype = str(prop.get("type") or "string").lower()
            if field in required:
                # Explicitly distinguish missing vs null vs empty_string vs whitespace_only
                missing_body = {k: v for k, v in valid_body.items() if k != field}
                null_body = {**valid_body, field: None}
                variants["negative"].append(
                    {
                        "label": f"请求体缺少必填字段 {field}",
                        "boundary_group": "body",
                        "mutation": "missing",
                        "field": field,
                        "body": missing_body,
                    }
                )
                variants["negative"].append(
                    {
                        "label": f"请求体字段 {field} 为 null",
                        "boundary_group": "body",
                        "mutation": "null",
                        "field": field,
                        "body": null_body,
                    }
                )
                if ptype == "string":
                    variants["negative"].append(
                        {
                            "label": f"请求体字段 {field} 为空字符串 ''",
                            "boundary_group": "body",
                            "mutation": "empty_string",
                            "field": field,
                            "body": {**valid_body, field: ""},
                        }
                    )
                    variants["boundary"].append(
                        {
                            "label": f"请求体字段 {field} 仅为空白字符",
                            "boundary_group": "body",
                            "mutation": "whitespace_only",
                            "field": field,
                            "body": {**valid_body, field: "   "},
                        }
                    )

            wrong_val_map: dict[str, Any] = {
                "string": 123456,
                "integer": "wrong_type_str",
                "number": "wrong_type_str",
                "boolean": "not_a_boolean",
                "array": "not_an_array",
                "object": "not_an_object",
            }
            wrong_val = wrong_val_map.get(ptype, "wrong_type_str")
            variants["negative"].append(
                {
                    "label": f"请求体字段 {field} 类型错误（期望 {ptype}）",
                    "boundary_group": "body",
                    "mutation": "wrong_type",
                    "field": field,
                    "body": {**valid_body, field: wrong_val},
                }
            )
            if ptype == "integer":
                variants["boundary"].append(
                    {
                        "label": f"请求体字段 {field} 传入小数(1.5)",
                        "boundary_group": "body",
                        "mutation": "float_for_integer",
                        "field": field,
                        "body": {**valid_body, field: 1.5},
                    }
                )

            if ptype == "string":
                if isinstance(prop.get("minLength"), int) and prop["minLength"] > 1:
                    variants["boundary"].append(
                        {
                            "label": f"请求体字段 {field} 低于 minLength({prop['minLength']})",
                            "boundary_group": "body",
                            "mutation": "below_min_length",
                            "field": field,
                            "body": {**valid_body, field: "a" * (prop["minLength"] - 1)},
                        }
                    )
                if isinstance(prop.get("maxLength"), int):
                    over = "a" * min(int(prop["maxLength"]) + 1, 512)
                    variants["boundary"].append(
                        {
                            "label": f"请求体字段 {field} 超出 maxLength({prop['maxLength']})",
                            "boundary_group": "body",
                            "mutation": "above_max_length",
                            "field": field,
                            "body": {**valid_body, field: over},
                        }
                    )
                fmt_bad = _invalid_format_value(str(prop.get("format") or ""))
                if fmt_bad is not None:
                    variants["boundary"].append(
                        {
                            "label": f"请求体字段 {field} {fmt_bad[1]}",
                            "boundary_group": "body",
                            "mutation": "invalid_format",
                            "field": field,
                            "body": {**valid_body, field: fmt_bad[0]},
                        }
                    )
                if isinstance(prop.get("pattern"), str) and prop["pattern"]:
                    variants["boundary"].append(
                        {
                            "label": f"请求体字段 {field} 不符合正则格式约束",
                            "boundary_group": "body",
                            "mutation": "invalid_pattern",
                            "field": field,
                            "body": {**valid_body, field: "__invalid_pattern__"},
                        }
                    )
            elif ptype in {"integer", "number"}:
                if isinstance(prop.get("minimum"), (int, float)):
                    variants["boundary"].append(
                        {
                            "label": f"请求体字段 {field} 小于 minimum({prop['minimum']})",
                            "boundary_group": "body",
                            "mutation": "below_minimum",
                            "field": field,
                            "body": {**valid_body, field: prop["minimum"] - 1},
                        }
                    )
                elif isinstance(prop.get("exclusiveMinimum"), (int, float)):
                    ex_min = prop["exclusiveMinimum"]
                    variants["boundary"].append(
                        {
                            "label": f"请求体字段 {field} 触碰 exclusiveMinimum({ex_min})",
                            "boundary_group": "body",
                            "mutation": "exclusive_minimum",
                            "field": field,
                            "body": {**valid_body, field: ex_min},
                        }
                    )
                if isinstance(prop.get("maximum"), (int, float)):
                    variants["boundary"].append(
                        {
                            "label": f"请求体字段 {field} 超出 maximum({prop['maximum']})",
                            "boundary_group": "body",
                            "mutation": "above_maximum",
                            "field": field,
                            "body": {**valid_body, field: prop["maximum"] + 1},
                        }
                    )
                elif isinstance(prop.get("exclusiveMaximum"), (int, float)):
                    ex_max = prop["exclusiveMaximum"]
                    variants["boundary"].append(
                        {
                            "label": f"请求体字段 {field} 触碰 exclusiveMaximum({ex_max})",
                            "boundary_group": "body",
                            "mutation": "exclusive_maximum",
                            "field": field,
                            "body": {**valid_body, field: ex_max},
                        }
                    )
            elif ptype == "array":
                if isinstance(prop.get("minItems"), int) and prop["minItems"] > 0:
                    variants["boundary"].append(
                        {
                            "label": f"请求体数组 {field} 低于 minItems({prop['minItems']})",
                            "boundary_group": "body",
                            "mutation": "below_min_items",
                            "field": field,
                            "body": {**valid_body, field: []},
                        }
                    )
                if isinstance(prop.get("maxItems"), int):
                    item_s = prop.get("items") if isinstance(prop.get("items"), dict) else {}
                    sample_item = _valid_value_for_schema(f"{field}_item", item_s)
                    over_arr = [sample_item] * min(prop["maxItems"] + 1, 32)
                    variants["boundary"].append(
                        {
                            "label": f"请求体数组 {field} 超出 maxItems({prop['maxItems']})",
                            "boundary_group": "body",
                            "mutation": "above_max_items",
                            "field": field,
                            "body": {**valid_body, field: over_arr},
                        }
                    )

            if isinstance(prop.get("enum"), list) and prop["enum"]:
                variants["boundary"].append(
                    {
                        "label": f"请求体字段 {field} 非法枚举值",
                        "boundary_group": "body",
                        "mutation": "invalid_enum",
                        "field": field,
                        "body": {**valid_body, field: "__invalid_enum__"},
                    }
                )

    return variants


def select_balanced_drafts(
    drafts: list[dict[str, Any]],
    *,
    max_total: int = 6,
) -> list[dict[str, Any]]:
    """从完整候选草稿中均衡挑选正向、负向、边界与异常用例，避免任一维度被截断挤掉。"""
    if len(drafts) <= max_total:
        return list(drafts)

    selected: list[dict[str, Any]] = []
    used_idx: set[int] = set()

    def _pick(predicate: Any, limit: int, *, diverse_tag: bool = False) -> None:
        picked = 0
        seen_tags: set[str] = set()
        for idx, item in enumerate(drafts):
            if len(selected) >= max_total or picked >= limit:
                break
            if idx in used_idx or not predicate(item):
                continue
            tags = [str(t) for t in (item.get("tags") or [])]
            mut_tag = next((t for t in tags if t.startswith("mut:")), "")
            if diverse_tag and mut_tag and mut_tag in seen_tags:
                continue
            selected.append(item)
            used_idx.add(idx)
            if mut_tag:
                seen_tags.add(mut_tag)
            picked += 1

    # 1. Functional baseline
    _pick(lambda d: d.get("category") == "functional", 1)
    # 2. Boundary cases (path/query/body min/max/length/format/pattern/enum)
    _pick(
        lambda d: d.get("category") == "validation" and "boundary" in (d.get("tags") or []),
        2,
        diverse_tag=True,
    )
    # 3. Negative cases (missing/null/empty/wrong_type/empty_body)
    _pick(
        lambda d: d.get("category") == "validation" and "boundary" not in (d.get("tags") or []),
        2,
        diverse_tag=True,
    )
    # 4. Exception & zero-stacktrace check
    _pick(lambda d: d.get("category") == "exception", 1)
    # 5. Auth / security / idempotency if budget remains
    _pick(lambda d: d.get("category") == "auth", 1)
    if max_total > 6:
        # Prefer unseen categories and mutations before repeating a field-level variation.
        def diversity_key(draft: dict[str, Any]) -> tuple[str, str]:
            tag = next((t for t in draft.get("tags") or [] if t.startswith("mut:")), "")
            return str(draft.get("category")), tag

        covered = {diversity_key(item) for item in selected}
        for idx, item in enumerate(drafts):
            if len(selected) >= max_total:
                break
            key = diversity_key(item)
            if idx not in used_idx and key not in covered:
                selected.append(item)
                used_idx.add(idx)
                covered.add(key)
    _pick(lambda _d: True, max_total - len(selected))
    return selected


def _extract_ws_messages(endpoint: CatalogEndpoint) -> list[str]:
    """从 WebSocket 契约的 x-messages / request_example 提取默认探测消息列表。"""
    raw = endpoint.request_example
    messages: list[str] = []
    if isinstance(raw, list):
        for item in raw[:6]:
            if item is None:
                continue
            text = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
            if text.strip():
                messages.append(text)
    elif isinstance(raw, str) and raw.strip():
        messages = [raw]
    elif isinstance(raw, dict):
        messages = [json.dumps(raw, ensure_ascii=False)]
    return messages or ['{"type":"ping"}']


def _build_websocket_drafts(
    endpoint: CatalogEndpoint, categories: list[TestCategory], *, target_count: int | None = None
) -> list[dict[str, Any]]:
    """为 WebSocket 长连接接口生成握手、收发、空帧/非法帧校验、鉴权拒绝与异常稳定性草稿。"""
    drafts: list[dict[str, Any]] = []
    data = generate_deterministic_data(endpoint)
    valid = data["valid"]
    ws_messages = _extract_ws_messages(endpoint)
    has_101 = any(r.status == "101" for r in endpoint.responses)
    has_auth_signal = (
        endpoint.auth_required
        or any(r.status in {"401", "403"} for r in endpoint.responses)
        or any(
            p.name.lower() in {"token", "authorization", "x-api-key"} for p in endpoint.parameters
        )
    )

    if "functional" in categories:
        basis = "contract" if has_101 or endpoint.request_example else "inferred"
        rationale = (
            f"依据接口目录 {endpoint.key} 的 WebSocket 握手契约与示例消息生成长连接握手与收发用例。"
            if basis == "contract"
            else f"为 WebSocket 接口 {endpoint.key} 生成默认握手（HTTP 101）与 ping 探测用例。"
        )
        drafts.append(
            {
                "endpoint_key": endpoint.key,
                "name": f"{endpoint.summary or endpoint.path} · WebSocket 握手与消息收发验证",
                "description": (
                    f"验证 {endpoint.key} 完成 HTTP 101 协议升级、"
                    "按序发送示例消息并收到服务端响应帧。"
                ),
                "category": "functional",
                "approval_status": "draft",
                "basis": basis,
                "rationale": rationale,
                "request_spec": CaseRequestSpec(
                    method="WEBSOCKET",
                    protocol="websocket",
                    path=valid["path"],
                    query=valid["query"],
                    messages=ws_messages,
                    expect_handshake_status=101,
                    ws_max_duration_ms=2200,
                    check_no_stacktrace=True,
                ).model_dump(mode="json"),
                "tags": [endpoint.tag, "functional", "websocket"],
            }
        )

    if "validation" in categories:
        drafts.append(
            {
                "endpoint_key": endpoint.key,
                "name": f"{endpoint.path} · 参数校验：空白消息帧处理",
                "description": (
                    "校验 WebSocket 服务端收到纯空白文本帧时能够平稳拦截或返回结构化错误，"
                    "不触发异常断连或堆栈泄露。"
                ),
                "category": "validation",
                "approval_status": "draft",
                "basis": "inferred",
                "rationale": (
                    "针对 WebSocket 文本消息入口构造纯空白输入帧，验证服务端输入校验稳定性。"
                ),
                "request_spec": CaseRequestSpec(
                    method="WEBSOCKET",
                    protocol="websocket",
                    path=valid["path"],
                    query=valid["query"],
                    messages=["   "],
                    expect_handshake_status=101,
                    ws_max_duration_ms=1600,
                    check_no_stacktrace=True,
                ).model_dump(mode="json"),
                "tags": [endpoint.tag, "validation", "negative", "websocket"],
            }
        )
        drafts.append(
            {
                "endpoint_key": endpoint.key,
                "name": f"{endpoint.path} · 边界校验：非法 JSON 文本帧处理",
                "description": (
                    "校验 WebSocket 服务端收到残缺 JSON 帧时不抛出未捕获异常且不泄露内部堆栈。"
                ),
                "category": "validation",
                "approval_status": "draft",
                "basis": "inferred",
                "rationale": (
                    "针对 WebSocket JSON 消息解析边界构造非闭合 JSON 帧，验证容错与降级行为。"
                ),
                "request_spec": CaseRequestSpec(
                    method="WEBSOCKET",
                    protocol="websocket",
                    path=valid["path"],
                    query=valid["query"],
                    messages=["{invalid-json-frame"],
                    expect_handshake_status=101,
                    ws_max_duration_ms=1600,
                    check_no_stacktrace=True,
                ).model_dump(mode="json"),
                "tags": [endpoint.tag, "validation", "boundary", "websocket"],
            }
        )

    if "exception" in categories:
        drafts.append(
            {
                "endpoint_key": endpoint.key,
                "name": f"{endpoint.path} · 异常与稳定性：未知指令帧零堆栈泄露",
                "description": (
                    "发送未定义事件类型指令帧，核验长连接不发生 1011 内部错误断连"
                    "且不泄露堆栈/SQL 信息。"
                ),
                "category": "exception",
                "approval_status": "draft",
                "basis": "inferred",
                "rationale": "验证 WebSocket 服务端对未知协议指令的防御性处理与零内部错误泄露。",
                "request_spec": CaseRequestSpec(
                    method="WEBSOCKET",
                    protocol="websocket",
                    path=valid["path"],
                    query=valid["query"],
                    messages=['{"type":"__api_agent_unknown_probe__","payload":null}'],
                    expect_handshake_status=101,
                    ws_max_duration_ms=1600,
                    check_no_stacktrace=True,
                ).model_dump(mode="json"),
                "tags": [endpoint.tag, "exception", "websocket"],
            }
        )

    if "auth" in categories and has_auth_signal:
        has_auth_code = any(r.status in {"401", "403"} for r in endpoint.responses)
        drafts.append(
            {
                "endpoint_key": endpoint.key,
                "name": f"{endpoint.path} · 鉴权安全：非法凭证拒绝握手",
                "description": (
                    "携带伪造无效 token 发起 WebSocket 握手请求，"
                    "核验服务端返回 HTTP 401/403 拒绝升级连接。"
                ),
                "category": "auth",
                "approval_status": "draft",
                "basis": "contract" if has_auth_code else "inferred",
                "rationale": (
                    "接口声明了鉴权参数或 401/403 拒绝响应，使用无效凭证验证握手阶段鉴权拦截。"
                ),
                "request_spec": CaseRequestSpec(
                    method="WEBSOCKET",
                    protocol="websocket",
                    path=valid["path"],
                    query=valid["query"],
                    headers={
                        "token": "invalid-ws-boundary-token",
                        "Authorization": "Bearer invalid-ws-boundary-token",
                    },
                    auth_mode="none",
                    expect_handshake_status=401,
                    ws_max_duration_ms=1500,
                    check_no_stacktrace=True,
                ).model_dump(mode="json"),
                "tags": [endpoint.tag, "auth", "invalid_token", "websocket"],
            }
        )

    return _complete_drafts(endpoint, categories, drafts, valid, target_count)


def _supplemental_specs(
    endpoint: CatalogEndpoint, valid: dict[str, Any]
) -> Iterator[tuple[str, TestCategory, CaseRequestSpec]]:
    """契约样例不足时补充有限、可重复的协议兼容性检查。"""
    path, query, body = valid["path"], valid["query"], valid["body"]
    if endpoint.method == "WEBSOCKET" or endpoint.protocol == "websocket":
        ping = '{"type":"ping"}'
        frames = [
            ("带序号的心跳", ['{"type":"ping","seq":2}']),
            ("空对象", ["{}"]),
            ("中文消息", ['{"type":"chat","content":"测试消息"}']),
            ("连续心跳", [ping, ping]),
            ("长文本", ["a" * 512]),
            ("Unicode 文本", ["消息 🌏"]),
            ("心跳与空对象", [ping, "{}"]),
            ("多行 JSON", ['{\n  "type": "ping"\n}']),
            ("JSON 数组", ["[]"]),
            ("心跳与回复", [ping, '{"type":"pong"}']),
            ("多语言文本", ["hello", "你好"]),
            ("零序号心跳", ['{"type":"ping","seq":0}']),
        ]
        for label, messages in frames:
            yield (
                label,
                "functional",
                CaseRequestSpec(
                    method="WEBSOCKET",
                    protocol="websocket",
                    path=path,
                    query=query,
                    messages=messages,
                    expect_handshake_status=101,
                    check_no_stacktrace=True,
                ),
            )
        return

    sse = _is_sse_endpoint(endpoint)
    status = _success_assertions(endpoint)[0]
    baseline = CaseRequestSpec(
        method=endpoint.method,
        path=path,
        query=query,
        body=body,
        assertions=[status],
        check_no_stacktrace=True,
    )
    sla_ms = 15000 if sse else 3000
    yield (
        f"响应时间不超过 {sla_ms} ms",
        "functional",
        baseline.model_copy(
            update={
                "headers": {} if sse else {"Accept": "application/json"},
                "assertions": [status, Assertion(kind="response_time", expected=sla_ms)],
            }
        ),
    )
    error_checks = [] if sse else [Assertion(kind="content_type", expected="application/json")]
    if endpoint.method in {"POST", "PUT", "PATCH"} and isinstance(body, dict):
        yield (
            "额外 JSON 字段",
            "validation",
            baseline.model_copy(
                update={
                    "body": {**body, "_probe": True},
                    "assertions": error_checks,
                }
            ),
        )
    field = (
        next((k for k, v in body.items() if isinstance(v, str)), None)
        if isinstance(body, dict)
        else None
    )
    query_field = next(
        (p.name for p in endpoint.parameters if p.location == "query" and p.param_type == "string"),
        None,
    )
    for label, text in [("Unicode 字符", "示例 🌏"), ("长字符串", "a" * 512)]:
        if field:
            yield (
                f"{field} {label}",
                "validation",
                baseline.model_copy(
                    update={
                        "body": {**body, field: text},
                        "assertions": error_checks,
                    }
                ),
            )
        if query_field and (query_field in query or len(query) < 40):
            yield (
                f"{query_field} {label}",
                "validation",
                baseline.model_copy(
                    update={
                        "query": {**query, query_field: text},
                        "assertions": error_checks,
                    }
                ),
            )
    if len(query) < 40 and "_probe" not in query:
        for value in ("1", "empty"):
            yield (
                f"附加查询参数 _probe={value}",
                "validation",
                baseline.model_copy(update={"query": {**query, "_probe": value}}),
            )
    for header, value in COMPATIBILITY_HEADERS:
        yield (
            f"{header} {value}",
            "functional",
            baseline.model_copy(update={"headers": {header: value}}),
        )


def _complete_drafts(
    endpoint: CatalogEndpoint,
    categories: list[TestCategory],
    drafts: list[dict[str, Any]],
    valid: dict[str, Any],
    target_count: int | None,
) -> list[dict[str, Any]]:
    """仅在显式指定数量时按入库指纹去重并补齐，不截断原有候选集。"""
    if target_count is None or not categories:
        return drafts
    target = min(target_count, MAX_CASES_PER_ENDPOINT)
    unique: dict[str, dict[str, Any]] = {}
    for draft in drafts:
        fp = case_spec_fingerprint(endpoint.key, draft["request_spec"])
        unique.setdefault(fp, draft)
    if len(unique) >= target:
        return list(unique.values())
    for label, preferred, spec in _supplemental_specs(endpoint, valid):
        category = preferred if preferred in categories else categories[0]
        if category == "auth":
            spec.auth_mode = "none"
            if spec.protocol == "websocket":
                spec.expect_handshake_status = 401
            else:
                spec.assertions = [Assertion(kind="status", expected=401)]
        payload = spec.model_dump(mode="json")
        fp = case_spec_fingerprint(endpoint.key, payload)
        if fp in unique:
            continue
        unique[fp] = {
            "endpoint_key": endpoint.key,
            "name": f"{endpoint.path} · {label}",
            "description": f"验证 {label} 场景的响应与稳定性。",
            "category": category,
            "approval_status": "draft",
            "basis": "inferred",
            "rationale": f"根据接口协议补充兼容性检查（{label}）。",
            "request_spec": payload,
            "tags": [endpoint.tag, category, f"mut:{label}"],
        }
        if len(unique) >= target:
            break
    return list(unique.values())


def build_deterministic_drafts(
    endpoint: CatalogEndpoint, categories: list[TestCategory], *, target_count: int | None = None
) -> list[dict[str, Any]]:
    """按目标接口与所选测试类别生成确定性用例草稿，明确标注契约依据与待确认点。"""
    if endpoint.method == "WEBSOCKET" or endpoint.protocol == "websocket":
        return _build_websocket_drafts(endpoint, categories, target_count=target_count)
    drafts: list[dict[str, Any]] = []
    data = generate_deterministic_data(endpoint)
    valid = data["valid"]
    method = endpoint.method

    if "functional" in categories:
        assertions = _success_assertions(endpoint)
        basis = "contract" if endpoint.responses else "inferred"
        rationale = (
            f"依据接口目录 {endpoint.key} 的契约样例与成功响应定义生成正向功能用例。"
            if basis == "contract"
            else f"接口 {endpoint.key} 未声明完整成功响应契约，暂按 HTTP 200 推断，请人工确认。"
        )
        drafts.append(
            {
                "endpoint_key": endpoint.key,
                "name": f"{endpoint.summary or endpoint.path} · 正常请求功能验证",
                "description": (
                    f"使用契约有效数据验证 {endpoint.key} 的状态码、结构与核心响应字段。"
                ),
                "category": "functional",
                "approval_status": "draft",
                "basis": basis,
                "rationale": rationale,
                "request_spec": CaseRequestSpec(
                    method=method,
                    path=valid["path"],
                    query=valid["query"],
                    body=valid["body"],
                    assertions=assertions,
                ).model_dump(mode="json"),
                "tags": [endpoint.tag, "functional"],
            }
        )

    if "validation" in categories:
        # Interleave negative and boundary mutations for balanced validation coverage
        limit = max(4, min(target_count or 4, MAX_CASES_PER_ENDPOINT))
        tagged_candidates: list[tuple[str, dict[str, Any]]] = [
            *[("negative", item) for item in data["negative"][:limit]],
            *[("boundary", item) for item in data["boundary"][:limit]],
        ]
        for kind_tag, item in tagged_candidates:
            field_name = str(item.get("field") or "")
            mut_name = str(item.get("mutation") or kind_tag)
            req_path = str(item.get("path") or valid["path"])
            q = item.get("query", valid["query"])
            b = item.get("body", valid["body"])
            prefix = "边界校验" if kind_tag == "boundary" else "参数校验"
            drafts.append(
                {
                    "endpoint_key": endpoint.key,
                    "name": f"{endpoint.path} · {prefix}：{item['label']}",
                    "description": (
                        "校验服务端对缺参、null、空字符串、纯空白、类型错误、"
                        "数值/长度/枚举/格式/正则越界的字段级校验与零内部错误泄露。"
                    ),
                    "category": "validation",
                    "approval_status": "draft",
                    "basis": "inferred",
                    "rationale": (
                        f"依据 {item.get('boundary_group', 'param')} 参数/Schema 约束构造 "
                        f"{mut_name} 变异输入；实际约定错误码（HTTP 400/422 或 HTTP 200+业务码）"
                        "需按系统规范确认。"
                    ),
                    "request_spec": CaseRequestSpec(
                        method=method,
                        path=req_path,
                        query=q if isinstance(q, dict) else {},
                        body=b if method not in {"GET", "HEAD", "OPTIONS"} else None,
                        assertions=(
                            []
                            if _is_sse_endpoint(endpoint)
                            and (target_count is not None or kind_tag == "boundary")
                            else [Assertion(kind="content_type", expected="application/json")]
                        ),
                        check_no_stacktrace=True,
                        expected_error_fields=[field_name] if field_name else [],
                    ).model_dump(mode="json"),
                    "tags": [endpoint.tag, "validation", kind_tag, f"mut:{mut_name}"],
                }
            )

    if "exception" in categories:
        has_path_param = bool(_PATH_PARAM_RE.search(endpoint.path))
        exc_path = (
            _concrete_path(
                endpoint,
                {p.name: "999999999" for p in endpoint.parameters if p.location == "path"},
            )
            if has_path_param
            else valid["path"]
        )
        exc_body = {} if method not in {"GET", "HEAD", "OPTIONS"} else None
        drafts.append(
            {
                "endpoint_key": endpoint.key,
                "name": f"{endpoint.path} · 异常响应格式与堆栈零泄露检查",
                "description": (
                    "触发不存在资源或空载荷异常，检查返回格式且不泄露堆栈、SQL 或内部类型异常。"
                ),
                "category": "exception",
                "approval_status": "draft",
                "basis": "inferred",
                "rationale": "核对异常场景下响应结构稳定性，并启用自动堆栈/SQL/类型转换泄露扫描。",
                "request_spec": CaseRequestSpec(
                    method=method,
                    path=exc_path,
                    query={} if has_path_param else valid["query"],
                    body=exc_body,
                    assertions=(
                        []
                        if _is_sse_endpoint(endpoint)
                        else [Assertion(kind="content_type", expected="application/json")]
                    ),
                    check_no_stacktrace=True,
                ).model_dump(mode="json"),
                "tags": [endpoint.tag, "exception"],
            }
        )

    if "auth" in categories and endpoint.auth_required:
        drafts.append(
            {
                "endpoint_key": endpoint.key,
                "name": f"{endpoint.path} · 未登录匿名访问拦截",
                "description": "不携带任何鉴权凭据调用受保护接口，验证拒绝访问（预期 HTTP 401）。",
                "category": "auth",
                "approval_status": "draft",
                "basis": "contract",
                "rationale": (
                    f"契约标注 {endpoint.key} 需要鉴权"
                    f"（{', '.join(endpoint.auth_schemes) or 'auth'}），未携带凭据应拒绝。"
                ),
                "request_spec": CaseRequestSpec(
                    method=method,
                    path=valid["path"],
                    query=valid["query"],
                    body=valid["body"],
                    assertions=[Assertion(kind="status", expected=401)],
                    auth_mode="none",
                    check_no_stacktrace=True,
                ).model_dump(mode="json"),
                "tags": [endpoint.tag, "auth", "boundary"],
            }
        )
        token_header = next(
            (s for s in endpoint.auth_schemes if s.lower() in {"token", "x-api-key"}),
            None,
        )
        bad_headers = (
            {token_header: "invalid-boundary-token"}
            if token_header
            else {"Authorization": "Bearer invalid-boundary-token"}
        )
        drafts.append(
            {
                "endpoint_key": endpoint.key,
                "name": f"{endpoint.path} · 非法/伪造凭据拒绝边界",
                "description": (
                    "携带无效鉴权令牌调用受保护接口，验证服务端拒绝访问且无内部异常泄露。"
                ),
                "category": "auth",
                "approval_status": "draft",
                "basis": "contract",
                "rationale": "验证伪造/过期凭据在鉴权边界被拦截返回 HTTP 401。",
                "request_spec": CaseRequestSpec(
                    method=method,
                    path=valid["path"],
                    query=valid["query"],
                    headers=bad_headers,
                    body=valid["body"],
                    assertions=[Assertion(kind="status", expected=401)],
                    auth_mode="none",
                    check_no_stacktrace=True,
                ).model_dump(mode="json"),
                "tags": [endpoint.tag, "auth", "boundary"],
            }
        )

    if "security" in categories:
        drafts.append(
            {
                "endpoint_key": endpoint.key,
                "name": f"{endpoint.path} · 响应敏感字段脱敏回归",
                "description": (
                    "核对响应正文中不返回 password/secret/privateKey 等敏感原文且无堆栈泄露。"
                ),
                "category": "security",
                "approval_status": "draft",
                "basis": "contract",
                "rationale": "安全防护固定回归用例：结合源码参数绑定检查与运行时敏感字段泄露扫描。",
                "request_spec": CaseRequestSpec(
                    method=method,
                    path=valid["path"],
                    query=valid["query"],
                    body=valid["body"],
                    assertions=(
                        []
                        if _is_sse_endpoint(endpoint)
                        else [Assertion(kind="content_type", expected="application/json")]
                    ),
                    check_no_stacktrace=True,
                ).model_dump(mode="json"),
                "tags": [endpoint.tag, "security"],
            }
        )

    if "idempotency" in categories and method in {"POST", "PUT", "PATCH", "DELETE"}:
        drafts.append(
            {
                "endpoint_key": endpoint.key,
                "name": f"{endpoint.path} · 隔离数据重复提交与并发幂等校验",
                "description": (
                    "在隔离测试载荷上发起并发重复请求，验证业务状态一致且不产生重复异常写入。"
                ),
                "category": "idempotency",
                "approval_status": "draft",
                "basis": "inferred",
                "rationale": (
                    "写操作接口需要验证重复提交/并发竞争后的最终业务状态一致性，"
                    "请确认隔离测试数据与回读路径。"
                ),
                "request_spec": CaseRequestSpec(
                    method=method,
                    path=valid["path"],
                    query=valid["query"],
                    body=valid["body"],
                    assertions=(
                        _success_assertions(endpoint)
                        if _is_sse_endpoint(endpoint) and target_count is not None
                        else [Assertion(kind="content_type", expected="application/json")]
                    ),
                    concurrency=3,
                    repeat_count=2,
                    check_no_stacktrace=True,
                ).model_dump(mode="json"),
                "tags": [endpoint.tag, "idempotency"],
            }
        )

    return _complete_drafts(endpoint, categories, drafts, valid, target_count)


class _AgentDraftItem(BaseModel):
    name: str = Field(min_length=1, max_length=140)
    category: TestCategory
    rationale: str = Field(min_length=1, max_length=600)
    path: str = Field(min_length=1, max_length=400)
    query: dict[str, str] = Field(default_factory=dict)
    body: JsonValue = None
    expected_status: int = Field(default=200, ge=100, le=599)
    assert_json_exists: list[str] = Field(default_factory=list, max_length=6)


class _AgentDraftBatch(BaseModel):
    drafts: list[_AgentDraftItem] = Field(default_factory=list, max_length=6)
    notes: list[str] = Field(default_factory=list, max_length=10)


async def enrich_drafts_with_agent(
    endpoint: CatalogEndpoint,
    categories: list[TestCategory],
    agent: Any,
) -> tuple[list[dict[str, Any]], list[str]]:
    """可选调用已配置的大模型补充业务语义测试数据组合与推断断言，失败时静默降级并返回说明。"""
    if agent is None or getattr(agent, "client", None) is None or endpoint.method == "WEBSOCKET":
        return [], []

    prompt_payload = {
        "endpoint": endpoint.model_dump(mode="json"),
        "requested_categories": categories,
        "instruction": (
            "为该接口生成 1-3 条有业务区分度的测试数据与断言草稿（例如有结果/无结果对照、"
            "贴近真实业务的组合输入）。不要输出真实密钥，路径保持相对路径，断言指针遵循 RFC 6901。"
        ),
    }
    try:
        from api_agent.llm.schemas import ChatCompletionRequest, ChatMessage

        response = await agent.client.chat_completion(
            ChatCompletionRequest(
                model=agent.client.model,
                messages=[
                    ChatMessage(
                        role="system",
                        content=(
                            "你是 API 测试数据与用例设计助手，只输出严格 JSON，符合 Schema：\n"
                            + json.dumps(_AgentDraftBatch.model_json_schema(), ensure_ascii=False)
                        ),
                    ),
                    ChatMessage(
                        role="user",
                        content=json.dumps(agent.context.clean(prompt_payload), ensure_ascii=False),
                    ),
                ],
                temperature=0.2,
                max_tokens=2000,
                response_format={"type": "json_object"},
            )
        )
        raw_text = (response.content or "").strip()
        parsed = _AgentDraftBatch.model_validate_json(raw_text)
    except (AgentError, Exception):
        return [], ["Agent 补充用例草稿未完成，已保留确定性契约草稿。"]

    additions: list[dict[str, Any]] = []
    for item in parsed.drafts:
        if not item.path.startswith("/"):
            continue
        assertions = [Assertion(kind="status", expected=item.expected_status)]
        for ptr in item.assert_json_exists:
            if ptr.startswith("/"):
                try:
                    assertions.append(Assertion(kind="json_exists", pointer=ptr))
                except ValueError:
                    continue
        try:
            spec = CaseRequestSpec(
                method=endpoint.method,  # type: ignore[arg-type]
                path=item.path,
                query={str(k): str(v) for k, v in item.query.items()},
                body=item.body if endpoint.method not in {"GET", "HEAD", "OPTIONS"} else None,
                assertions=assertions,
                check_no_stacktrace=item.category in {"validation", "exception", "security"},
            )
        except ValueError:
            continue
        additions.append(
            {
                "endpoint_key": endpoint.key,
                "name": f"[Agent] {item.name}"[:160],
                "description": (
                    "由 Agent 根据接口语义补充生成的业务数据组合草稿，建议人工核对预期断言。"
                ),
                "category": item.category,
                "approval_status": "draft",
                "basis": "inferred",
                "rationale": item.rationale,
                "request_spec": spec.model_dump(mode="json"),
                "tags": [endpoint.tag, item.category, "agent-draft"],
            }
        )
    return additions, list(parsed.notes)

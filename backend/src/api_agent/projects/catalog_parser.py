"""Unified parser, static security checker, and diff engine for project API catalogs.

Converts both OpenAPI/Swagger (JSON/YAML) documents and local source directory snapshots
(FastAPI, Flask, Spring, Express) into one normalized ``CatalogEndpoint`` representation.
"""

from __future__ import annotations

import hashlib
import json
import re
from copy import deepcopy
from pathlib import PurePosixPath
from typing import Any

import yaml

from api_agent.acceptance.generators import _valid_value_for_schema
from api_agent.infrastructure.live import reject_non_finite_json
from api_agent.projects.catalog_schemas import (
    CatalogDiffItem,
    CatalogDiffSummary,
    CatalogEndpoint,
    CatalogParameter,
    CatalogResponseSpec,
    DiscoveredService,
    DiscoveredServiceTarget,
    SecurityFinding,
    normalize_target_base_url,
)
from api_agent.projects.openapi_utils import DocumentLoader, document_server, resolve, sample
from api_agent.projects.source import (
    AUTH_HEADERS,
    SourceEndpoint,
    SourceSnapshot,
    source_service_folder,
)

HTTP_METHODS = {"GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"}
_PATH_PARAM_RE = re.compile(r"\{([^}]+)\}")
_GATEWAY_OR_DYNAMIC_RE = re.compile(r"(\*|\$\{|%\(|<[^>]+>|//)")
_RAW_SQL_CONCAT_RE = re.compile(
    r"""(?i)\b(?:SELECT|INSERT|UPDATE|DELETE)\b[^\r\n]{0,160}(?:\+\s*[A-Za-z_]|f["']|\{\w+\}|%\s*\()"""
)
_PARAM_SQL_RE = re.compile(
    r"""(?i)(?:PreparedStatement|@Param|sqlalchemy|select\(|bindparam|execute\([^,\n]+,\s*(?:\[|\{|\()|:\w+\b|#\{\w+\})"""
)
_DANGEROUS_EVAL_RE = re.compile(
    r"""\b(?:eval|exec)\s*\(|Runtime\.getRuntime\(\)\.exec|child_process\.exec\s*\("""
)
_OUTPUT_ENCODING_RE = re.compile(
    r"""(?i)(?:html\.escape|escapeHtml|@RestController|JSONResponse|jsonify|res\.json|Content-Security-Policy|X-Content-Type-Options)"""
)
_RATE_LIMIT_RE = re.compile(
    r"""(?i)(?:rate_limit|ratelimit|RateLimiter|SlowApi|Bucket4j|express-rate-limit|throttle)"""
)


def normalize_endpoint_path(path: str) -> str:
    """规范化相对接口路径：确保以 ``/`` 开头、去查询串并合并多余尾斜杠。"""
    cleaned = (path or "/").strip().split("?", 1)[0].split("#", 1)[0]
    if not cleaned.startswith("/"):
        cleaned = "/" + cleaned
    if len(cleaned) > 1 and cleaned.endswith("/"):
        cleaned = cleaned.rstrip("/")
    return cleaned


def endpoint_key(method: str, path: str, *, service_key: str | None = None) -> str:
    """生成目录内稳定接口主键（单服务保持 ``GET /api/...``，多服务冲突时附带服务前缀）。"""
    base = f"{method.upper()} {normalize_endpoint_path(path)}"
    if service_key and service_key != "default":
        return f"{service_key}::{base}"
    return base


_NON_BACKEND_EXTENSIONS = frozenset(
    ".md .txt .json .yaml .yml .toml .ini .conf .properties .xml .html .css .scss .svg "
    ".vue .svelte .jsx .tsx".split()
)
_NON_BACKEND_FOLDERS = frozenset(
    {"frontend", "crm-frontend", "web", "ui", "client", "public", "static", "docs"}
)
_COMMENT_PREFIXES = ("//", "*", "/*", "#", "--", "<!--", '"""', "'''")


def _normalize_service_key(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw.strip().lower()).strip("-")
    return (cleaned or "default")[:100]


def _extract_server_targets(raw_servers: Any) -> list[DiscoveredServiceTarget]:
    targets: list[DiscoveredServiceTarget] = []
    if not isinstance(raw_servers, list):
        return targets
    seen_urls: set[str] = set()
    for idx, entry in enumerate(raw_servers):
        raw_url = (
            entry.get("url")
            if isinstance(entry, dict)
            else (entry if isinstance(entry, str) else None)
        )
        if not isinstance(raw_url, str):
            continue
        try:
            norm = normalize_target_base_url(raw_url)
        except ValueError:
            continue
        if not norm or norm in seen_urls:
            continue
        seen_urls.add(norm)
        desc = str(entry.get("description") or "").strip()[:120] if isinstance(entry, dict) else ""
        targets.append(DiscoveredServiceTarget(label=desc or f"节点 {idx + 1}", base_url=norm))
    return targets


def discover_openapi_services(
    text: str,
    title: str,
    endpoints: list[CatalogEndpoint],
) -> list[DiscoveredService]:
    """从 OpenAPI/Swagger 原文（servers / x-services）与已解析接口列表提取服务及候选目标 URL。"""
    stripped = text.lstrip("\ufeff").lstrip()
    root: dict[str, Any] = {}
    if stripped:
        try:
            root = (
                json.loads(stripped, parse_constant=reject_non_finite_json)
                if stripped.startswith("{")
                else yaml.load(stripped, Loader=DocumentLoader)
            )
            if not isinstance(root, dict):
                root = {}
        except Exception:
            root = {}

    root_targets = _extract_server_targets(root.get("servers"))
    if not root_targets:
        fallback_url = document_server(root)
        if fallback_url:
            try:
                norm = normalize_target_base_url(fallback_url)
                if norm:
                    root_targets = [DiscoveredServiceTarget(label="默认节点", base_url=norm)]
            except ValueError:
                pass

    x_service_targets: dict[str, tuple[str, list[DiscoveredServiceTarget]]] = {}
    raw_x_services = root.get("x-services")
    if isinstance(raw_x_services, list):
        for item in raw_x_services:
            if not isinstance(item, dict):
                continue
            s_key = _normalize_service_key(
                str(item.get("service_key") or item.get("key") or item.get("name") or "default")
            )
            s_name = str(item.get("service_name") or item.get("name") or s_key)[:160]
            raw_urls = item.get("urls") or item.get("servers") or []
            s_targets = _extract_server_targets(raw_urls)
            x_service_targets[s_key] = (s_name, s_targets)

    grouped: dict[str, dict[str, Any]] = {}
    for ep in endpoints:
        s_key = ep.service_key or "default"
        if s_key not in grouped:
            x_meta = x_service_targets.get(s_key)
            grouped[s_key] = {
                "service_key": s_key,
                "service_name": (x_meta[0] if x_meta else ep.service_name) or title or "默认服务",
                "endpoint_count": 0,
                "targets": list(x_meta[1]) if x_meta else [],
            }
        grouped[s_key]["endpoint_count"] += 1

    # Include services declared in x-services even if they had 0 endpoints yet
    for s_key, (s_name, s_targets) in x_service_targets.items():
        if s_key not in grouped:
            grouped[s_key] = {
                "service_key": s_key,
                "service_name": s_name,
                "endpoint_count": 0,
                "targets": list(s_targets),
            }

    if not grouped:
        return [
            DiscoveredService(
                service_key="default",
                service_name=title or "默认服务",
                endpoint_count=0,
                targets=root_targets,
            )
        ]

    # Attach root servers to single/default service if no explicit per-service URLs were declared
    if len(grouped) == 1:
        only = next(iter(grouped.values()))
        if not only["targets"] and root_targets:
            only["targets"] = list(root_targets)
    elif "default" in grouped and not grouped["default"]["targets"] and root_targets:
        grouped["default"]["targets"] = list(root_targets)

    return [DiscoveredService(**item) for item in grouped.values()]


def _config_mapping(text: str) -> dict[str, Any]:
    """Ignore unparseable optional configuration without failing the route import."""
    try:
        data = yaml.load(text, Loader=DocumentLoader)
    except (ValueError, TypeError, RecursionError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def _valid_port(value: Any) -> int | None:
    if not isinstance(value, (int, str)) or not re.fullmatch(r"[0-9]{1,5}", str(value)):
        return None
    port = int(value)
    return port if 0 < port <= 65535 else None


def _published_port(entry: Any) -> int | None:
    """Accept only explicit TCP host-to-container mappings, never container-only ports."""
    if isinstance(entry, dict):
        if entry.get("protocol", "tcp") != "tcp" or not _valid_port(entry.get("target")):
            return None
        return _valid_port(entry.get("published"))
    if isinstance(entry, str):
        match = re.fullmatch(
            r"(?:(?:[0-9.]+|\[[0-9a-fA-F:]+\]):)?([0-9]+):([0-9]+)(?:/tcp)?", entry.strip()
        )
        if match and _valid_port(match[2]):
            return _valid_port(match[1])
    return None


def _application_ports(filename: str, text: str) -> set[int]:
    if filename.endswith(".properties"):
        values = re.findall(r"(?m)^\s*server\.port\s*[:=]\s*(\d+)\s*$", text)
    else:
        data = _config_mapping(text)
        values = [data.get("server.port")]
        if isinstance(data.get("server"), dict):
            values.append(data["server"].get("port"))
    return {port for value in values if (port := _valid_port(value))}


def _attach_source_targets(
    services: dict[str, dict[str, Any]], snapshot: SourceSnapshot, project_name: str
) -> None:
    """Match service folders before Compose names and keep Spring fallbacks service-local."""
    aliases = {key: key for key in services}
    if set(services) == {"default"}:
        # Single-service catalogs retain the default key even in a named source folder.
        aliases[_normalize_service_key(project_name)] = "default"
        aliases[_normalize_service_key(services["default"]["service_name"])] = "default"
        for endpoint in snapshot.endpoints:
            folder = source_service_folder(endpoint.file)
            if not folder:
                parts = PurePosixPath(endpoint.file.replace("\\", "/")).parts
                folder = parts[0] if len(parts) > 1 else ""
            aliases[_normalize_service_key(folder)] = "default"

    published: dict[str, dict[int, None]] = {key: {} for key in services}
    fallback: dict[str, set[int]] = {key: set() for key in services}
    for source in snapshot.files:
        path = PurePosixPath(source.path.replace("\\", "/"))
        filename = path.name.lower()
        if filename in {"application.yml", "application.yaml", "application.properties"}:
            folder = source_service_folder(source.path)
            key = aliases.get(_normalize_service_key(folder))
            if key:
                fallback[key].update(_application_ports(filename, source.content))
            continue
        if filename not in {
            "docker-compose.yml",
            "docker-compose.yaml",
            "compose.yml",
            "compose.yaml",
        }:
            continue
        compose = _config_mapping(source.content).get("services")
        if not isinstance(compose, dict):
            continue
        for name, spec in compose.items():
            if not isinstance(spec, dict) or not isinstance(spec.get("ports"), list):
                continue
            build = spec.get("build")
            context = build.get("context") if isinstance(build, dict) else build
            key = None
            if isinstance(context, str) and context.strip():
                folder = (path.parent / context.strip().replace("\\", "/")).name
                key = aliases.get(_normalize_service_key(folder))
            key = key or aliases.get(_normalize_service_key(str(name)))
            if key:
                for entry in spec["ports"]:
                    if port := _published_port(entry):
                        published[key][port] = None

    for key, service in services.items():
        origin = "compose"
        ports = list(published[key])
        if not ports and len(fallback[key]) == 1:
            origin = "server.port"
            ports = list(fallback[key])
        service["targets"] = [
            DiscoveredServiceTarget(
                label=f"{service['service_name']} ({origin}:{port})",
                base_url=f"http://127.0.0.1:{port}",
            )
            for port in ports
        ]


def discover_source_services(
    project_name: str,
    endpoints: list[CatalogEndpoint],
    *,
    snapshot: SourceSnapshot | None = None,
) -> list[DiscoveredService]:
    """从源码扫描接口列表归并逻辑服务（默认无运行基址，导入后在顶部显示「待绑定」）。"""
    grouped: dict[str, dict[str, Any]] = {}
    for ep in endpoints:
        s_key = ep.service_key or "default"
        if s_key not in grouped:
            grouped[s_key] = {
                "service_key": s_key,
                "service_name": ep.service_name or project_name or "默认服务",
                "endpoint_count": 0,
                "targets": [],
            }
        grouped[s_key]["endpoint_count"] += 1
    if not grouped:
        return [
            DiscoveredService(
                service_key="default",
                service_name=project_name or "默认服务",
                endpoint_count=0,
                targets=[],
            )
        ]
    if snapshot is not None:
        _attach_source_targets(grouped, snapshot, project_name)
    return [DiscoveredService(**item) for item in grouped.values()]


def path_skeleton(path: str) -> str:
    """把路径参数名归一化为 ``{}``，用于发现同形冲突路由（如 ``/{id}`` 与 ``/{userId}``）。"""
    return _PATH_PARAM_RE.sub("{}", normalize_endpoint_path(path))


def infer_tag_from_path(path: str, source_file: str = "") -> str:
    """按路径资源段或源码文件名推断分组标签，便于工作台按领域树状浏览。"""
    segments = [
        seg
        for seg in normalize_endpoint_path(path).split("/")
        if seg and not seg.startswith("{") and seg.lower() not in {"api", "v1", "v2", "v3"}
    ]
    if segments:
        return segments[0]
    if source_file:
        stem = PurePosixPath(source_file).stem
        if stem and stem.lower() not in {"main", "app", "index", "routes", "router"}:
            return stem
    return "默认分组"


_MAX_SCHEMA_DEPTH = 12


def _extract_openapi_schema(
    raw: Any,
    root: dict,
    *,
    depth: int = 0,
    seen_refs: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """解析本地 ``$ref`` 并裁剪为可安全序列化的简化 JSON Schema（带深度与循环引用保护）。"""
    if not isinstance(raw, dict) or depth >= _MAX_SCHEMA_DEPTH:
        return {}
    ref = raw.get("$ref")
    next_seen = seen_refs
    if isinstance(ref, str) and ref:
        if ref in seen_refs:
            return {"type": "object"}
        next_seen = seen_refs | {ref}
    resolved = resolve(raw, root)
    if not isinstance(resolved, dict):
        return {}
    out: dict[str, Any] = {}
    for key in (
        "type",
        "format",
        "description",
        "required",
        "enum",
        "default",
        "example",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minLength",
        "maxLength",
        "minItems",
        "maxItems",
        "uniqueItems",
        "pattern",
        "nullable",
    ):
        if key in resolved:
            out[key] = deepcopy(resolved[key])
    if "properties" in resolved and isinstance(resolved["properties"], dict):
        out["properties"] = {
            prop_name: _extract_openapi_schema(
                prop_schema, root, depth=depth + 1, seen_refs=next_seen
            )
            for prop_name, prop_schema in list(resolved["properties"].items())[:80]
        }
        out.setdefault("type", "object")
    if "items" in resolved and isinstance(resolved["items"], dict):
        out["items"] = _extract_openapi_schema(
            resolved["items"], root, depth=depth + 1, seen_refs=next_seen
        )
        out.setdefault("type", "array")
    return out


def parse_openapi_catalog(
    text: str, *, filename: str = "openapi.yaml"
) -> tuple[str, str | None, list[CatalogEndpoint], list[str], str]:
    """解析 OpenAPI 3.x / Swagger 2.0 JSON 或 YAML 为统一规范接口目录。

    返回值：``(title, server_url, endpoints, warnings, sha256)``。
    格式非法或缺少 paths 时抛出 ``ValueError``。
    """
    stripped = text.lstrip("\ufeff").lstrip()
    if not stripped:
        raise ValueError("empty_openapi_document")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    try:
        if stripped.startswith("{"):
            try:
                root = json.loads(stripped, parse_constant=reject_non_finite_json)
            except ValueError:
                root = yaml.load(stripped, Loader=DocumentLoader)
                json.dumps(root, allow_nan=False)
        else:
            root = yaml.load(stripped, Loader=DocumentLoader)
            json.dumps(root, allow_nan=False)
    except (ValueError, TypeError, RecursionError, yaml.YAMLError) as error:
        raise ValueError(f"invalid_openapi_syntax: {error}") from None

    if not isinstance(root, dict):
        raise ValueError("openapi_root_must_be_object")
    if not (root.get("openapi") or root.get("swagger")) or not isinstance(root.get("paths"), dict):
        raise ValueError("unsupported_document_format")

    info = root.get("info") if isinstance(root.get("info"), dict) else {}
    title = str(info.get("title") or PurePosixPath(filename).stem or "未命名接口文档")[:160]
    server_url = document_server(root)
    base_path = str(root.get("basePath") or "").rstrip("/")
    root_security = root.get("security") if isinstance(root.get("security"), list) else []

    root_service_raw = str(info.get("x-service") or root.get("x-service") or "").strip()
    root_service_key = _normalize_service_key(root_service_raw) if root_service_raw else "default"
    root_service_name = str(
        info.get("x-service-name") or root.get("x-service-name") or title or "默认服务"
    )[:160]

    # Pre-scan whether multiple services share any METHOD /path so we only prefix keys when needed
    raw_ops_meta: list[tuple[str, str, str]] = []
    for raw_path, raw_item in root["paths"].items():
        if not isinstance(raw_path, str):
            continue
        item = resolve(raw_item, root)
        if not isinstance(item, dict):
            continue
        item_svc = str(item.get("x-service") or "").strip()
        for raw_method, raw_op in item.items():
            method_upper = str(raw_method).upper()
            if method_upper not in HTTP_METHODS:
                continue
            operation = resolve(raw_op, root)
            if not isinstance(operation, dict):
                continue
            raw_proto = str(operation.get("x-protocol") or "http").lower()
            effective_method = "WEBSOCKET" if raw_proto == "websocket" else method_upper
            op_svc = str(operation.get("x-service") or item_svc or "").strip()
            s_key = _normalize_service_key(op_svc) if op_svc else root_service_key
            raw_ops_meta.append(
                (s_key, effective_method, normalize_endpoint_path(f"{base_path}{raw_path}"))
            )
    distinct_services = {s for s, _, _ in raw_ops_meta}
    method_path_services: dict[tuple[str, str], set[str]] = {}
    for s_key, m_up, f_path in raw_ops_meta:
        method_path_services.setdefault((m_up, f_path), set()).add(s_key)

    endpoints: list[CatalogEndpoint] = []
    warnings: list[str] = []
    seen_keys: set[str] = set()

    for raw_path, raw_item in root["paths"].items():
        if not isinstance(raw_path, str):
            continue
        item = resolve(raw_item, root)
        if not isinstance(item, dict):
            warnings.append(f"路径 {raw_path} 定义无效，已跳过。")
            continue
        item_params = item.get("parameters") if isinstance(item.get("parameters"), list) else []
        item_svc_raw = str(item.get("x-service") or "").strip()
        item_svc_name = str(item.get("x-service-name") or "").strip()
        for raw_method, raw_op in item.items():
            method_upper = str(raw_method).upper()
            if method_upper not in HTTP_METHODS:
                continue
            operation = resolve(raw_op, root)
            if not isinstance(operation, dict):
                continue

            full_path = normalize_endpoint_path(f"{base_path}{raw_path}")
            protocol = str(operation.get("x-protocol") or "http").lower()
            effective_method = "WEBSOCKET" if protocol == "websocket" else method_upper
            op_svc_raw = str(operation.get("x-service") or item_svc_raw or "").strip()
            s_key = _normalize_service_key(op_svc_raw) if op_svc_raw else root_service_key
            s_name_raw = (
                operation.get("x-service-name") or item_svc_name or op_svc_raw or root_service_name
            )
            s_name = str(s_name_raw)[:160] if op_svc_raw else root_service_name
            needs_prefix = (
                len(distinct_services) > 1
                and len(method_path_services.get((effective_method, full_path), set())) > 1
            )
            key = endpoint_key(
                effective_method, full_path, service_key=s_key if needs_prefix else None
            )
            op_warnings: list[str] = []
            if key in seen_keys:
                op_warnings.append(f"文档内存在重复接口定义：{key}")
            seen_keys.add(key)

            raw_tags = operation.get("tags")
            tags = (
                [str(t).strip() for t in raw_tags if str(t).strip()]
                if isinstance(raw_tags, list)
                else []
            )
            primary_tag = tags[0] if tags else infer_tag_from_path(full_path)

            op_params = (
                operation.get("parameters") if isinstance(operation.get("parameters"), list) else []
            )
            merged_params: dict[tuple[str, str], CatalogParameter] = {}
            swagger_body_schema: dict[str, Any] = {}
            swagger_body_example: Any = None
            swagger_body_required = False
            auth_headers_found: list[str] = []

            for raw_param in [*item_params, *op_params]:
                param = resolve(raw_param, root)
                if not isinstance(param, dict) or not param.get("name"):
                    continue
                location = str(param.get("in") or "query").lower()
                param_name = str(param["name"])
                if location == "body":
                    swagger_body_schema = _extract_openapi_schema(param.get("schema", {}), root)
                    swagger_body_example = param.get("example")
                    if swagger_body_example is None and swagger_body_schema:
                        swagger_body_example = sample(param.get("schema", {}), root)
                    swagger_body_required = bool(param.get("required", False))
                    continue
                if location not in {"path", "query", "header", "cookie"}:
                    continue
                schema_raw = param.get("schema") if isinstance(param.get("schema"), dict) else param
                schema_norm = _extract_openapi_schema(schema_raw, root)
                param_type = str(schema_norm.get("type") or param.get("type") or "string")
                example_val = param.get("example")
                if example_val is None:
                    example_val = sample(schema_raw, root)
                if location == "header" and param_name.lower() in {
                    "authorization",
                    "token",
                    "x-api-key",
                }:
                    auth_headers_found.append(param_name)
                merged_params[(location, param_name)] = CatalogParameter(
                    name=param_name,
                    location=location,  # type: ignore[arg-type]
                    required=bool(param.get("required", False)) or location == "path",
                    param_type=param_type,
                    description=str(param.get("description") or ""),
                    example=example_val,
                    schema_definition=schema_norm,
                )

            # Ensure every path placeholder appears in parameters list
            for placeholder in _PATH_PARAM_RE.findall(full_path):
                if ("path", placeholder) not in merged_params:
                    merged_params[("path", placeholder)] = CatalogParameter(
                        name=placeholder,
                        location="path",
                        required=True,
                        param_type="string",
                        description="路径参数（由路径模板推断）",
                        example="1",
                        schema_definition={"type": "string"},
                    )

            request_schema: dict[str, Any] = swagger_body_schema
            request_example: Any = swagger_body_example
            request_body_required = swagger_body_required
            request_content_type = "application/json"

            raw_req_body = operation.get("requestBody")
            if raw_req_body:
                req_body = resolve(raw_req_body, root)
                if isinstance(req_body, dict):
                    request_body_required = bool(req_body.get("required", False))
                    content = (
                        req_body.get("content") if isinstance(req_body.get("content"), dict) else {}
                    )
                    media = content.get("application/json")
                    if not isinstance(media, dict) and content:
                        first_ct = next(iter(content))
                        request_content_type = str(first_ct)
                        media = content[first_ct]
                    if isinstance(media, dict):
                        raw_schema = media.get("schema") or {}
                        request_schema = _extract_openapi_schema(raw_schema, root)
                        if "example" in media:
                            request_example = deepcopy(media["example"])
                        elif isinstance(media.get("examples"), dict) and media["examples"]:
                            first_ex = resolve(next(iter(media["examples"].values())), root)
                            if isinstance(first_ex, dict) and "value" in first_ex:
                                request_example = deepcopy(first_ex["value"])
                        if request_example is None and raw_schema:
                            request_example = sample(raw_schema, root)

            if effective_method == "WEBSOCKET":
                raw_x_msgs = operation.get("x-messages")
                if isinstance(raw_x_msgs, list):
                    ws_msgs = [
                        m if isinstance(m, str) else json.dumps(m, ensure_ascii=False)
                        for m in raw_x_msgs[:20]
                        if m is not None
                    ]
                    if ws_msgs:
                        request_example = ws_msgs

            raw_responses = (
                operation.get("responses") if isinstance(operation.get("responses"), dict) else {}
            )
            responses: list[CatalogResponseSpec] = []
            has_success = False
            for raw_code, raw_resp in raw_responses.items():
                code = str(raw_code)
                resp = resolve(raw_resp, root)
                if not isinstance(resp, dict):
                    continue
                if code.isdigit() and (
                    200 <= int(code) < 300 or (effective_method == "WEBSOCKET" and int(code) == 101)
                ):
                    has_success = True
                resp_content = resp.get("content") if isinstance(resp.get("content"), dict) else {}
                if "text/event-stream" in resp_content or "text/event-stream" in (
                    operation.get("produces") or []
                ):
                    protocol = "sse"
                resp_ct = "application/json"
                resp_schema: dict[str, Any] = {}
                resp_example: Any = None
                if "application/json" in resp_content and isinstance(
                    resp_content["application/json"], dict
                ):
                    media = resp_content["application/json"]
                    raw_s = media.get("schema") or {}
                    resp_schema = _extract_openapi_schema(raw_s, root)
                    resp_example = media.get("example")
                    if resp_example is None and raw_s:
                        resp_example = sample(raw_s, root)
                elif isinstance(resp.get("schema"), dict):
                    resp_schema = _extract_openapi_schema(resp["schema"], root)
                    resp_example = sample(resp["schema"], root)
                elif resp_content:
                    resp_ct = str(next(iter(resp_content)))
                responses.append(
                    CatalogResponseSpec(
                        status=code,
                        description=str(resp.get("description") or ""),
                        content_type=resp_ct,
                        body_schema=resp_schema,
                        example=resp_example,
                    )
                )

            if not has_success:
                op_warnings.append("文档未明确声明 2xx 成功响应结构，建议核对预期结果。")
            if _GATEWAY_OR_DYNAMIC_RE.search(full_path):
                op_warnings.append("路径包含通配或动态占位片段，请核对真实请求路径。")

            op_security = operation.get("security")
            effective_security = root_security if op_security is None else op_security
            auth_schemes: list[str] = []
            if isinstance(effective_security, list):
                for item_sec in effective_security:
                    if isinstance(item_sec, dict):
                        auth_schemes.extend(str(k) for k in item_sec.keys())
            auth_schemes.extend(auth_headers_found)
            auth_schemes = list(dict.fromkeys(auth_schemes))
            auth_required = bool(auth_schemes)

            review_status = "needs_review" if op_warnings else "confirmed"
            if protocol not in {"http", "sse", "websocket"}:
                protocol = "http"

            endpoints.append(
                CatalogEndpoint(
                    key=key,
                    method=effective_method,  # type: ignore[arg-type]
                    path=full_path,
                    service_key=s_key,
                    service_name=s_name,
                    tag=primary_tag,
                    tags=tags or [primary_tag],
                    summary=str(
                        operation.get("summary") or operation.get("operationId") or full_path
                    )[:500],
                    description=str(operation.get("description") or "")[:4000],
                    operation_id=str(operation.get("operationId") or ""),
                    protocol=protocol,  # type: ignore[arg-type]
                    parameters=list(merged_params.values()),
                    request_body_required=request_body_required,
                    request_content_type=request_content_type,
                    request_schema=request_schema,
                    request_example=request_example
                    if effective_method not in {"GET", "HEAD", "OPTIONS"}
                    else None,
                    responses=responses,
                    auth_required=auth_required,
                    auth_schemes=auth_schemes,
                    source_origin="openapi",
                    source_files=[filename],
                    framework="openapi" if root.get("openapi") else "swagger",
                    review_status=review_status,  # type: ignore[arg-type]
                    warnings=op_warnings,
                )
            )

    endpoints.sort(key=lambda ep: (ep.tag, ep.path, ep.method))
    return title, server_url, endpoints, warnings, digest


def scan_source_security_findings(snapshot: SourceSnapshot) -> list[SecurityFinding]:
    """对源码快照执行固定防护回归检查（参数绑定、危险执行、输出编码与限流线索）。"""
    findings: list[SecurityFinding] = []
    param_binding_seen = False
    output_encoding_seen = False
    rate_limit_seen = False

    for source in snapshot.files:
        if not param_binding_seen and _PARAM_SQL_RE.search(source.content):
            param_binding_seen = True
        if not output_encoding_seen and _OUTPUT_ENCODING_RE.search(source.content):
            output_encoding_seen = True
        if not rate_limit_seen and _RATE_LIMIT_RE.search(source.content):
            rate_limit_seen = True
        path = PurePosixPath(source.path.replace("\\", "/").lower())
        if path.suffix in _NON_BACKEND_EXTENSIONS or _NON_BACKEND_FOLDERS.intersection(
            path.parts[:-1]
        ):
            continue
        for lineno, line in enumerate(source.content.splitlines(), start=1):
            if line.lstrip().startswith(_COMMENT_PREFIXES):
                continue
            if _RAW_SQL_CONCAT_RE.search(line):
                findings.append(
                    SecurityFinding(
                        rule_id="SEC-SQL-BINDING",
                        rule_name="SQL 参数绑定检查",
                        status="failed",
                        file=source.path,
                        line=lineno,
                        detail=(
                            "检测到疑似字符串拼接构造 SQL 语句，存在注入风险，请改用参数化绑定。"
                        ),
                    )
                )
            if _DANGEROUS_EVAL_RE.search(line):
                findings.append(
                    SecurityFinding(
                        rule_id="SEC-DYNAMIC-EXEC",
                        rule_name="危险动态执行检查",
                        status="warning",
                        file=source.path,
                        line=lineno,
                        detail="检测到 eval/exec 或命令执行调用，请核对输入来源是否严格受控。",
                    )
                )

    if not any(item.rule_id == "SEC-SQL-BINDING" for item in findings):
        findings.append(
            SecurityFinding(
                rule_id="SEC-SQL-BINDING",
                rule_name="SQL 参数绑定检查",
                status="verified" if param_binding_seen else "warning",
                detail=(
                    "源码已检测到参数化查询/ORM 绑定特征，且未发现明显字符串拼接 SQL。"
                    if param_binding_seen
                    else (
                        "未发现字符串拼接 SQL，但也未检测到显式数据库访问层"
                        "（可能为纯转发或外部 DAO）。"
                    )
                ),
            )
        )
    findings.append(
        SecurityFinding(
            rule_id="SEC-OUTPUT-ENCODING",
            rule_name="输出编码与安全响应检查",
            status="verified" if output_encoding_seen else "warning",
            detail=(
                "源码中已识别结构化 JSON 响应或输出转义机制。"
                if output_encoding_seen
                else "未在静态源码中识别到显式输出转义或 JSON 序列化声明，建议结合运行时断言核验。"
            ),
        )
    )
    findings.append(
        SecurityFinding(
            rule_id="SEC-LOGIN-RATE-LIMIT",
            rule_name="登录限流防护线索检查",
            status="verified" if rate_limit_seen else "warning",
            detail=(
                "源码中存在限流器/节流中间件配置线索，建议配合固定登录限流用例复测。"
                if rate_limit_seen
                else "未在源码中发现显式限流组件，建议通过运行时固定限流回归用例确认。"
            ),
        )
    )
    return findings[:60]


def _source_example(name: str, schema: dict[str, Any]) -> Any:
    """Include optional request fields while using the case generator's constrained values."""
    for key in ("example", "default", "const"):
        if schema.get(key) is not None:
            return deepcopy(schema[key])
    if isinstance(schema.get("enum"), list) and schema["enum"]:
        return deepcopy(schema["enum"][0])
    props = schema.get("properties")
    if isinstance(props, dict):
        return {
            field: _source_example(field, prop)
            for field, prop in props.items()
            if isinstance(prop, dict)
        }
    return _valid_value_for_schema(name, schema)


def _source_parameters(candidate: SourceEndpoint, extra: dict[str, Any]) -> list[CatalogParameter]:
    """Merge by parameter location and name. Header names are case-insensitive."""
    params: dict[tuple[str, str], CatalogParameter] = {}
    for raw in [*candidate.parameters, *(extra.get("parameters") or [])]:
        if not isinstance(raw, dict):
            continue
        loc = str(raw.get("location") or "query")
        if loc not in {"path", "query", "header", "cookie"}:
            continue
        name = str(raw.get("name") or "param")
        key = (loc, name.lower() if loc == "header" else name)
        prior = params.get(key)
        schema = dict(prior.schema_definition) if prior else {}
        supplied = raw.get("schema_definition")
        if isinstance(supplied, dict):
            schema.update(supplied)
        param_type = str(
            raw.get("param_type")
            or raw.get("type")
            or schema.get("type")
            or (prior.param_type if prior else "string")
        )
        required = loc == "path" or bool(raw.get("required", prior.required if prior else False))
        example = raw.get("example")
        if example is None and prior and not supplied:
            example = prior.example
        if example is None:
            has_explicit_schema_value = any(
                schema.get(k) is not None for k in ("example", "default", "const")
            ) or (isinstance(schema.get("enum"), list) and bool(schema["enum"]))
            if required or has_explicit_schema_value:
                example = _source_example(name, {**schema, "type": param_type})
        params[key] = CatalogParameter(
            name=prior.name if prior else name,
            location=loc,  # type: ignore[arg-type]
            required=required,
            param_type=param_type,
            description=str(raw.get("description") or (prior.description if prior else "")),
            example=example,
            schema_definition=schema,
        )
    return list(params.values())


def _source_responses(
    candidate: SourceEndpoint, extra: dict[str, Any]
) -> list[CatalogResponseSpec]:
    responses: dict[tuple[str, str], CatalogResponseSpec] = {}
    for raw in [*candidate.responses, *(extra.get("responses") or [])]:
        if not isinstance(raw, dict):
            continue
        status = str(raw.get("status") or "200")
        media = str(raw.get("content_type") or "")
        if not media:
            media = next((m for s, m in responses if s == status), "application/json")
        key = (status, media)
        prior = responses.get(key)
        supplied = raw.get("body_schema")
        if not isinstance(supplied, dict):
            supplied = {}
        schema = supplied or (prior.body_schema if prior else {})
        example = raw.get("example")
        if example is None and prior and not supplied:
            example = prior.example
        if example is None and schema:
            example = _source_example("response", schema)
        responses[key] = CatalogResponseSpec(
            status=status,
            content_type=media,
            description=str(raw.get("description") or (prior.description if prior else "")),
            body_schema=schema,
            example=example,
        )
    return list(responses.values())


def _source_contract(candidate: SourceEndpoint, extra: dict[str, Any]) -> dict[str, Any]:
    params = _source_parameters(candidate, extra)
    responses = _source_responses(candidate, extra)
    protocols = {candidate.protocol.lower(), str(extra.get("protocol") or "").lower()}
    if candidate.method.upper() == "WEBSOCKET" or "websocket" in protocols:
        protocol = "websocket"
    elif "sse" in protocols or any(
        "text/event-stream" in resp.content_type.lower() for resp in responses
    ):
        protocol = "sse"
    else:
        protocol = "http"

    schema = deepcopy(candidate.request_schema)
    supplied = extra.get("request_schema")
    if isinstance(supplied, dict) and supplied:
        props = schema.get("properties")
        schema.update(supplied)
        if isinstance(props, dict) and isinstance(supplied.get("properties"), dict):
            schema["properties"] = {**props, **supplied["properties"]}
    example = extra.get("request_example")
    if example is None:
        example = candidate.request_example
    if example is None and schema and protocol != "websocket":
        example = _source_example("body", schema)

    schemes = list(candidate.auth_schemes)
    if isinstance(extra.get("auth_schemes"), list):
        schemes.extend(str(s) for s in extra["auth_schemes"] if s)
    auth_text = str(extra.get("authentication") or "").strip()
    if auth_text and auth_text.lower() not in {"none", "无", "公开", "public"}:
        schemes.append(auth_text[:60])
    auth_header = any(p.location == "header" and p.name.lower() in AUTH_HEADERS for p in params)
    auth_required = bool(candidate.auth_required or extra.get("auth_required") or schemes)
    summary = (
        extra.get("summary") or candidate.summary or endpoint_key(candidate.method, candidate.path)
    )
    return {
        "summary": str(summary)[:500],
        "description": str(extra.get("description") or candidate.description)[:4000],
        "protocol": protocol,
        "parameters": params,
        "request_body_required": extra.get(
            "request_body_required", candidate.request_body_required
        ),
        "request_content_type": extra.get("request_content_type") or "application/json",
        "request_schema": schema,
        "request_example": example,
        "responses": responses,
        "auth_required": auth_required or auth_header,
        "auth_schemes": list(dict.fromkeys(schemes)),
    }


def parse_source_snapshot_catalog(
    project_name: str,
    snapshot: SourceSnapshot,
    *,
    enriched_record: dict[str, Any] | None = None,
) -> tuple[list[CatalogEndpoint], list[str], list[SecurityFinding]]:
    """把静态源码扫描结果（及可选 Agent 补全文档）收敛为统一 ``CatalogEndpoint`` 列表。"""
    warnings = list(snapshot.warnings)
    # Detect multi-service top-level subdirectories (e.g. services/order-service, user-service)
    candidate_service_dirs: dict[int, tuple[str, str]] = {}
    detected_dirs: set[str] = set()
    for idx, candidate in enumerate(snapshot.endpoints):
        service_folder = source_service_folder(candidate.file)
        if service_folder:
            detected_dirs.add(service_folder)
            candidate_service_dirs[idx] = (
                _normalize_service_key(service_folder),
                service_folder[:160],
            )

    use_multi_service = len(detected_dirs) >= 2
    default_svc_name = (project_name or "默认服务")[:160]
    mp_services: dict[tuple[str, str], set[str]] = {}
    if use_multi_service:
        for idx, candidate in enumerate(snapshot.endpoints):
            m_up = candidate.method.upper()
            n_path = normalize_endpoint_path(candidate.path)
            s_key = candidate_service_dirs.get(idx, ("default", default_svc_name))[0]
            mp_services.setdefault((m_up, n_path), set()).add(s_key)

    enriched_by_key: dict[str, dict[str, Any]] = {}
    if enriched_record and isinstance(enriched_record.get("endpoints"), list):
        for item in enriched_record["endpoints"]:
            if not isinstance(item, dict):
                continue
            method = str(item.get("method") or "GET").upper()
            path = normalize_endpoint_path(str(item.get("path") or "/"))
            services = mp_services.get((method, path), set())
            service = None
            if len(services) > 1:
                # Shared paths need unambiguous evidence before applying an Agent contract.
                service = item.get("service_key")
                if not service:
                    matches = services.intersection(
                        _normalize_service_key(source_service_folder(file))
                        for file in item.get("source_files") or []
                        if isinstance(file, str)
                    )
                    if len(matches) != 1:
                        continue
                    service = matches.pop()
                if service not in services:
                    continue
            enriched_by_key[endpoint_key(method, path, service_key=service)] = item
        warnings.extend(str(w) for w in enriched_record.get("warnings") or [])

    merged: dict[str, CatalogEndpoint] = {}

    for idx, candidate in enumerate(snapshot.endpoints):
        method = candidate.method.upper()
        if method == "TRACE":
            continue
        if method not in HTTP_METHODS and method != "WEBSOCKET":
            continue
        norm_path = normalize_endpoint_path(candidate.path)
        s_key, s_name = (
            candidate_service_dirs.get(idx, ("default", default_svc_name))
            if use_multi_service
            else ("default", default_svc_name)
        )
        needs_prefix = use_multi_service and len(mp_services.get((method, norm_path), set())) > 1
        key = endpoint_key(method, norm_path, service_key=s_key if needs_prefix else None)
        ep_warnings = list(candidate.warnings)
        if _GATEWAY_OR_DYNAMIC_RE.search(norm_path):
            ep_warnings.append("路由包含动态或通配片段，请核对网关前缀与最终路径。")

        enriched = enriched_by_key.get(key)
        contract = _source_contract(candidate, enriched or {})
        params = contract["parameters"]
        if enriched is None:
            if params or candidate.request_schema or candidate.responses or candidate.auth_required:
                ep_warnings.append(
                    "静态源码扫描提取：已识别路由、参数与鉴权线索，请核对运行时前缀与边界约束。"
                )
            else:
                ep_warnings.append("静态路由候选：尚未由 Agent 或人工补全参数、请求体与响应契约。")
        else:
            ep_warnings.extend(str(u) for u in enriched.get("uncertainties") or [])

        existing_param_keys = {(p.location, p.name) for p in params}
        for placeholder in _PATH_PARAM_RE.findall(norm_path):
            if ("path", placeholder) not in existing_param_keys:
                params.append(
                    CatalogParameter(
                        name=placeholder,
                        location="path",
                        required=True,
                        param_type="string",
                        description="路径参数（静态扫描识别）",
                        example="1",
                        schema_definition={"type": "string"},
                    )
                )

        dedup_warnings = list(dict.fromkeys(ep_warnings))
        tag = infer_tag_from_path(norm_path, candidate.file)
        review_status = "needs_review" if dedup_warnings else "confirmed"
        merged[key] = CatalogEndpoint(
            key=key,
            method=method,  # type: ignore[arg-type]
            path=norm_path,
            service_key=s_key,
            service_name=s_name,
            tag=tag,
            tags=[tag],
            **contract,
            source_origin="source_scan",
            source_files=[f"{candidate.file}:{candidate.line}"],
            framework=candidate.framework,
            review_status=review_status,  # type: ignore[arg-type]
            warnings=dedup_warnings,
        )

    # Include any Agent-only discovered endpoints not in static candidates
    for key, enriched in enriched_by_key.items():
        if key in merged:
            continue
        method = str(enriched.get("method") or "GET").upper()
        if method not in HTTP_METHODS and method != "WEBSOCKET":
            continue
        norm_path = normalize_endpoint_path(str(enriched.get("path") or "/"))
        tag = infer_tag_from_path(norm_path)
        ep_warnings = list(
            dict.fromkeys(
                [
                    *(enriched.get("uncertainties") or []),
                    "由 Agent 从源码补充发现，请核对运行时挂载路径。",
                ]
            )
        )
        merged[key] = CatalogEndpoint(
            key=key,
            method=method,  # type: ignore[arg-type]
            path=norm_path,
            service_key="default",
            service_name=default_svc_name,
            tag=tag,
            tags=[tag],
            **_source_contract(
                SourceEndpoint(
                    method=method, path=norm_path, file="", line=1, framework="agent-source"
                ),
                enriched,
            ),
            source_origin="source_scan",
            source_files=list(enriched.get("source_files") or []),
            framework="agent-source",
            review_status="needs_review",
            warnings=ep_warnings,
        )

    endpoints = sorted(merged.values(), key=lambda ep: (ep.tag, ep.path, ep.method))
    findings = scan_source_security_findings(snapshot)
    return endpoints, list(dict.fromkeys(warnings)), findings


def _compare_endpoint(prev: CatalogEndpoint, curr: CatalogEndpoint) -> tuple[list[str], bool]:
    """比较同一接口新旧两版定义，返回变更说明列表及是否属于破坏性变更。"""
    changes: list[str] = []
    breaking = False

    prev_params = {(p.location, p.name): p for p in prev.parameters}
    curr_params = {(p.location, p.name): p for p in curr.parameters}

    for pk, param in curr_params.items():
        if pk not in prev_params:
            req_tag = "必填" if param.required else "可选"
            changes.append(f"新增{req_tag}参数 {param.location}.{param.name} ({param.param_type})")
            if param.required:
                breaking = True
        else:
            old = prev_params[pk]
            if old.required != param.required:
                changes.append(
                    f"参数 {param.location}.{param.name} "
                    f"必填性变更：{old.required} -> {param.required}"
                )
                if param.required:
                    breaking = True
            if old.param_type != param.param_type:
                changes.append(
                    f"参数 {param.location}.{param.name} "
                    f"类型变更：{old.param_type} -> {param.param_type}"
                )
                breaking = True

    for pk, old in prev_params.items():
        if pk not in curr_params:
            changes.append(f"移除参数 {old.location}.{old.name}")

    if prev.request_schema != curr.request_schema:
        prev_req = set(prev.request_schema.get("required", []) or [])
        curr_req = set(curr.request_schema.get("required", []) or [])
        added_req = sorted(curr_req - prev_req)
        if added_req:
            changes.append(f"请求体新增必填字段：{', '.join(added_req)}")
            breaking = True
        prev_props = set((prev.request_schema.get("properties") or {}).keys())
        curr_props = set((curr.request_schema.get("properties") or {}).keys())
        removed_props = sorted(prev_props - curr_props)
        added_props = sorted(curr_props - prev_props)
        if added_props:
            changes.append(f"请求体新增字段：{', '.join(added_props[:8])}")
        if removed_props:
            changes.append(f"请求体移除字段：{', '.join(removed_props[:8])}")
            breaking = True
        if not added_req and not added_props and not removed_props:
            changes.append("请求体结构约束发生变化")

    prev_resp = {r.status: r.body_schema for r in prev.responses}
    curr_resp = {r.status: r.body_schema for r in curr.responses}
    if prev_resp != curr_resp:
        removed_statuses = sorted(set(prev_resp) - set(curr_resp))
        if removed_statuses:
            changes.append(f"移除响应状态定义：{', '.join(removed_statuses)}")
            if any(code.startswith("2") for code in removed_statuses):
                breaking = True
        for status, old_schema in prev_resp.items():
            if status in curr_resp and old_schema != curr_resp[status]:
                old_fields = set((old_schema.get("properties") or {}).keys())
                new_fields = set((curr_resp[status].get("properties") or {}).keys())
                dropped = sorted(old_fields - new_fields)
                if dropped:
                    changes.append(f"响应 {status} 移除字段：{', '.join(dropped[:8])}")
                    breaking = True
                else:
                    changes.append(f"响应 {status} 结构发生更新")

    if prev.auth_required != curr.auth_required:
        changes.append(f"鉴权要求变更：{prev.auth_required} -> {curr.auth_required}")
        if curr.auth_required:
            breaking = True

    if not changes and (prev.summary != curr.summary or prev.tag != curr.tag):
        changes.append("接口分组或说明文字更新")

    return changes, breaking


def diff_catalogs(
    previous: list[CatalogEndpoint],
    current: list[CatalogEndpoint],
    *,
    from_version: int | None = None,
    to_version: int | None = None,
) -> CatalogDiffSummary:
    """计算两版规范目录之间的新增、变更、移除、冲突与待确认接口。"""
    prev_map = {ep.key: ep for ep in previous}
    curr_map = {ep.key: ep for ep in current}

    items: list[CatalogDiffItem] = []
    added_count = 0
    changed_count = 0
    removed_count = 0
    unchanged_count = 0
    conflict_count = 0
    needs_review_count = 0
    breaking_count = 0
    impacted_keys: list[str] = []

    # Detect skeleton conflicts within the same service inside the incoming catalog
    skeleton_groups: dict[tuple[str, str, str], list[CatalogEndpoint]] = {}
    for ep in current:
        skeleton_groups.setdefault(
            (ep.service_key or "default", ep.method, path_skeleton(ep.path)), []
        ).append(ep)
    conflicting_keys: set[str] = set()
    for group in skeleton_groups.values():
        if len(group) > 1:
            for ep in group:
                conflicting_keys.add(ep.key)

    for ep in current:
        if ep.review_status == "needs_review":
            needs_review_count += 1
        if ep.key in conflicting_keys:
            conflict_count += 1
            breaking_count += 1
            items.append(
                CatalogDiffItem(
                    key=ep.key,
                    method=ep.method,
                    path=ep.path,
                    tag=ep.tag,
                    summary=ep.summary,
                    change_type="conflict",
                    breaking=True,
                    changes=["与同版本另一条路由参数骨架冲突，需确认唯一路径模板。"],
                    warnings=list(ep.warnings),
                )
            )
        if ep.key not in prev_map:
            added_count += 1
            items.append(
                CatalogDiffItem(
                    key=ep.key,
                    method=ep.method,
                    path=ep.path,
                    tag=ep.tag,
                    summary=ep.summary,
                    change_type="added",
                    breaking=False,
                    changes=["新增接口"],
                    warnings=list(ep.warnings),
                )
            )
        else:
            changes, breaking = _compare_endpoint(prev_map[ep.key], ep)
            if changes:
                changed_count += 1
                impacted_keys.append(ep.key)
                if breaking:
                    breaking_count += 1
                items.append(
                    CatalogDiffItem(
                        key=ep.key,
                        method=ep.method,
                        path=ep.path,
                        tag=ep.tag,
                        summary=ep.summary,
                        change_type="changed",
                        breaking=breaking,
                        changes=changes,
                        warnings=list(ep.warnings),
                    )
                )
            else:
                unchanged_count += 1
        if ep.review_status == "needs_review" and ep.key not in conflicting_keys:
            items.append(
                CatalogDiffItem(
                    key=ep.key,
                    method=ep.method,
                    path=ep.path,
                    tag=ep.tag,
                    summary=ep.summary,
                    change_type="needs_review",
                    breaking=False,
                    changes=["存在待核对项"],
                    warnings=list(ep.warnings),
                )
            )

    for key, prev_ep in prev_map.items():
        if key not in curr_map:
            removed_count += 1
            breaking_count += 1
            impacted_keys.append(key)
            items.append(
                CatalogDiffItem(
                    key=prev_ep.key,
                    method=prev_ep.method,
                    path=prev_ep.path,
                    tag=prev_ep.tag,
                    summary=prev_ep.summary,
                    change_type="removed",
                    breaking=True,
                    changes=["新版本中已移除该接口"],
                    warnings=[],
                )
            )

    return CatalogDiffSummary(
        from_version=from_version,
        to_version=to_version,
        added_count=added_count,
        changed_count=changed_count,
        removed_count=removed_count,
        unchanged_count=unchanged_count,
        conflict_count=conflict_count,
        needs_review_count=needs_review_count,
        breaking_count=breaking_count,
        impacted_endpoint_keys=list(dict.fromkeys(impacted_keys)),
        items=items,
    )

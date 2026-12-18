"""Read-only project snapshots and source-backed route discovery for API documentation.

Every eligible text file is retained for the AI pass. Static discovery supplies evidence,
but runtime registrations, generated code and dynamic prefixes still require review.
"""

import ast
import hashlib
import json
import math
import os
import re
import stat
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from pydantic import BaseModel, Field

from api_agent.infrastructure.logging import (
    BEARER_CREDENTIAL,
    REDACTED,
    URL_CREDENTIAL,
    is_sensitive_key,
)
from api_agent.infrastructure.privacy import EMAIL, JWT, KEY, PHONE

SOURCE_EXTENSIONS = {
    ".py",
    ".pyi",
    ".java",
    ".kt",
    ".kts",
    ".js",
    ".mjs",
    ".cjs",
    ".ts",
    ".tsx",
    ".jsx",
    ".go",
    ".rs",
    ".cs",
    ".php",
    ".rb",
    ".scala",
    ".swift",
    ".c",
    ".h",
    ".cpp",
    ".hpp",
    ".vue",
    ".svelte",
    ".graphql",
    ".gql",
    ".proto",
    ".json",
    ".yaml",
    ".yml",
    ".xml",
    ".md",
    ".toml",
    ".ini",
    ".conf",
    ".properties",
}
EXCLUDED_DIRECTORIES = {
    ".git",
    ".hg",
    ".svn",
    ".idea",
    ".vscode",
    ".cache",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "vendor",
    "dist",
    "build",
    "target",
    "bin",
    "obj",
    ".next",
    ".nuxt",
    "coverage",
    ".gradle",
    ".python",
    ".playwright-mcp",
    ".zcode",
    ".codex",
    ".agents",
    ".aws",
    ".ssh",
    ".kube",
}
EXCLUDED_FILES = {
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "uv.lock",
    "poetry.lock",
    "composer.lock",
    "cargo.lock",
    ".npmrc",
    ".pypirc",
    "id_rsa",
    "id_ed25519",
}
HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE")
STATIC_WARNING = (
    "文件扫描覆盖情况见统计与遗漏清单。静态接口清单仍需核验动态注册、运行时前缀、"
    "网关重写及生成代码；AI 文档必须注明无法从源码确认的内容。"
)
STRING_LITERAL = r""""(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*' """.strip()
ASSIGNED_LITERAL = re.compile(
    r"(?<![\w])(?P<key>[A-Za-z_][\w.-]*)(?P<closing>[\"']?)"
    r"(?P<assignment>\s*(?:(?::\s*[A-Za-z_][\w.\[\], |?<>]*)?\s*=|:)\s*)"
    r"(?P<literal>" + STRING_LITERAL + r")"
)
CONFIG_SCALAR = re.compile(
    r"(?m)^(?P<indent>[ \t]*)(?P<key>[A-Za-z_][\w.-]*)"
    r"(?P<assignment>[ \t]*[:=][ \t]*)(?P<value>[^\r\n]*)$"
)


def _literal_credentials(text: str) -> set[str]:
    """Learn only quoted credential values, never type names or expression references."""
    return {
        match["literal"][1:-1]
        for match in ASSIGNED_LITERAL.finditer(text)
        if is_sensitive_key(match["key"]) and len(match["literal"]) > 2
    }


_XML_CREDENTIAL_RE = re.compile(r"<(?P<key>[A-Za-z_][\w.-]*)>(?P<value>[^<>]+)</(?P=key)>")
_PEM_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
    flags=re.S,
)
_NON_NEWLINE_RE = re.compile(r"[^\r\n]+")


def sanitize_source(
    text: str,
    secrets=(),
    *,
    path: str | None = None,
    literal_secrets=(),
    scan_literals: bool = True,
) -> str:
    """Redact literal credentials while preserving declarations, expressions and line numbers.

    ``secrets`` contains already-known secrets such as the configured model key. Values
    discovered in source are replaced only as quoted literals, so ``password = "str"``
    cannot erase unrelated ``str`` type annotations across the project.
    """
    literals = (
        (_literal_credentials(text) | set(literal_secrets))
        if scan_literals
        else set(literal_secrets)
    )

    def redact_assignment(match):
        """Keep the original credential key, assignment syntax and quoting style."""
        if not is_sensitive_key(match["key"]):
            return match[0]
        quote = match["literal"][0]
        return match["key"] + match["closing"] + match["assignment"] + quote + REDACTED + quote

    text = ASSIGNED_LITERAL.sub(redact_assignment, text)
    if literals:
        text = re.sub(
            STRING_LITERAL,
            lambda match: (
                match[0][0] + REDACTED + match[0][-1] if match[0][1:-1] in literals else match[0]
            ),
            text,
        )
    if path and PurePosixPath(path).suffix.lower() in {
        ".yaml",
        ".yml",
        ".ini",
        ".conf",
        ".properties",
        ".toml",
    }:

        def redact_scalar(match):
            """Mask configuration scalar credentials, preserving environment references."""
            value = match["value"].strip()
            if (
                not is_sensitive_key(match["key"])
                or not value
                or REDACTED in value
                or value.startswith(("${", "{{", "|", ">"))
            ):
                return match[0]
            return match["indent"] + match["key"] + match["assignment"] + REDACTED

        text = CONFIG_SCALAR.sub(redact_scalar, text)
        lines = text.splitlines(keepends=True)
        secret_indent = None
        for index, line in enumerate(lines):
            indentation = len(line) - len(line.lstrip(" \t"))
            if secret_indent is not None and line.strip():
                if indentation > secret_indent:
                    lines[index] = _NON_NEWLINE_RE.sub(REDACTED, line[indentation:])
                    lines[index] = line[:indentation] + lines[index]
                    continue
                secret_indent = None
            match = CONFIG_SCALAR.match(line.rstrip("\r\n"))
            if (
                match
                and is_sensitive_key(match["key"])
                and match["value"].strip().startswith(("|", ">"))
            ):
                secret_indent = indentation
        text = "".join(lines)
    if "<" in text and "</" in text:
        text = _XML_CREDENTIAL_RE.sub(
            lambda match: (
                (
                    f"<{match['key']}>"
                    + _NON_NEWLINE_RE.sub(REDACTED, match["value"])
                    + f"</{match['key']}>"
                )
                if is_sensitive_key(match["key"])
                else match[0]
            ),
            text,
        )
    # PEM bodies may contain newlines. Replacing each non-newline span preserves evidence lines.
    if "PRIVATE KEY" in text:
        text = _PEM_PRIVATE_KEY_RE.sub(
            lambda match: _NON_NEWLINE_RE.sub(REDACTED, match[0]),
            text,
        )
    for secret in sorted((item for item in secrets if item), key=len, reverse=True):
        text = text.replace(secret, REDACTED)
    if "@" in text and "://" in text:
        text = URL_CREDENTIAL.sub(lambda match: f"{match[1]}{REDACTED}@", text)
    text = BEARER_CREDENTIAL.sub(lambda match: f"{match[1]} {REDACTED}", text)
    if "sk-" in text:
        text = KEY.sub(REDACTED, text)
    if "eyJ" in text:
        text = JWT.sub(REDACTED, text)
    text = PHONE.sub("[PHONE]", text)
    if "@" in text:
        text = EMAIL.sub("[EMAIL]", text)
    return text


class ScanLimits(BaseModel):
    """Bound memory and traversal without silently dropping eligible source files."""

    max_files: int = Field(default=5000, ge=1)
    max_file_bytes: int = Field(default=512 * 1024, ge=1)
    max_total_bytes: int = Field(default=20 * 1024 * 1024, ge=1)
    max_entries: int = Field(default=100000, ge=1)


class SourceInput(BaseModel):
    """Portable source input with a project-relative path and UTF-8 text."""

    path: str
    content: str


class SourceFile(SourceInput):
    """Sanitized complete text and its fingerprint, suitable for persisted snapshots."""

    sha256: str
    size_bytes: int


class SourceEndpoint(BaseModel):
    """A declaration tied to a file and one-based line; warnings qualify uncertain paths."""

    method: str
    path: str
    file: str
    line: int
    framework: str
    warnings: list[str] = Field(default_factory=list)
    summary: str = ""
    description: str = ""
    protocol: str = "http"
    parameters: list[dict[str, object]] = Field(default_factory=list)
    request_body_required: bool = False
    request_schema: dict[str, object] = Field(default_factory=dict)
    request_example: object = None
    responses: list[dict[str, object]] = Field(default_factory=list)
    auth_required: bool = False
    auth_schemes: list[str] = Field(default_factory=list)


class SourceIssue(BaseModel):
    """An excluded entry or unreadable source with a stable, non-secret reason code."""

    path: str
    reason: str


class SourceSnapshot(BaseModel):
    """Immutable input representation; complete describes file coverage, not runtime APIs."""

    files: list[SourceFile] = Field(default_factory=list)
    endpoints: list[SourceEndpoint] = Field(default_factory=list)
    issues: list[SourceIssue] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=lambda: [STATIC_WARNING])
    total_files: int = 0
    scanned_files: int = 0
    excluded_files: int = 0
    total_bytes: int = 0
    complete: bool = True
    sha256: str = ""


class SourceScanError(ValueError):
    """Safe scan failure whose message never includes an absolute local path."""


def normalize_path(value: str) -> str:
    """Reject absolute paths, traversal, drive names and control characters in uploads."""
    value = value.replace("\\", "/")
    path = PurePosixPath(value)
    if (
        not value
        or value.startswith("/")
        or ":" in value
        or any(part in {"", ".", ".."} for part in value.split("/"))
        or any(ord(char) < 32 for char in value)
    ):
        raise SourceScanError("invalid_source_path")
    return path.as_posix()


def exclusion_reason(value: str) -> str | None:
    """Apply the same source, dependency and credential exclusions to every import mode."""
    path = PurePosixPath(value)
    if any(
        part.lower() in EXCLUDED_DIRECTORIES or part.lower().startswith((".pytest-", ".pt-"))
        for part in path.parts[:-1]
    ):
        return "excluded_directory"
    name = path.name.lower()
    if (
        name in EXCLUDED_FILES
        or name.startswith(".env")
        or (
            re.search(r"(?:^|[._-])(?:credentials?|secrets?)(?:[._-]|$)", name)
            and path.suffix.lower() in {"", ".json", ".yaml", ".yml", ".ini", ".conf", ".toml"}
        )
        or path.suffix.lower() in {".pem", ".key", ".p12", ".pfx", ".keystore", ".jks"}
    ):
        return "credential_or_lock_file"
    if path.suffix.lower() not in SOURCE_EXTENSIONS:
        return "unsupported_file_type"
    return None


def _skip(snapshot: SourceSnapshot, path: str, reason: str, *, incomplete: bool = False):
    """Record omissions explicitly; only unreadable/over-budget source makes coverage partial."""
    snapshot.issues.append(SourceIssue(path=path, reason=reason))
    snapshot.excluded_files += 1
    if incomplete:
        snapshot.complete = False


def _append_source(snapshot: SourceSnapshot, source: SourceInput, limits: ScanLimits):
    """Accept one complete source file, with no truncation or loss hidden by size limits."""
    size = len(source.content.encode("utf-8"))
    reason = exclusion_reason(source.path)
    if reason:
        _skip(snapshot, source.path, reason)
        return
    if size > limits.max_file_bytes:
        _skip(snapshot, source.path, "file_size_limit", incomplete=True)
        return
    if (
        len(snapshot.files) >= limits.max_files
        or snapshot.total_bytes + size > limits.max_total_bytes
    ):
        _skip(snapshot, source.path, "project_size_limit", incomplete=True)
        return
    if "\x00" in source.content:
        _skip(snapshot, source.path, "binary_content", incomplete=True)
        return
    # Parse originals before redaction, whose placeholders can invalidate source syntax.
    snapshot.files.append(
        SourceFile(
            path=source.path,
            content=source.content,
            size_bytes=size,
            sha256="",
        )
    )
    snapshot.total_bytes += size


def _finish(snapshot: SourceSnapshot) -> SourceSnapshot:
    """Extract evidence and redact every retained source without clipping its contents."""
    snapshot.files.sort(key=lambda item: item.path)
    snapshot.endpoints = discover_endpoints(snapshot.files, snapshot.warnings)
    literals = set().union(*(_literal_credentials(source.content) for source in snapshot.files))
    for source in snapshot.files:
        source.content = sanitize_source(
            source.content,
            path=source.path,
            literal_secrets=literals,
            scan_literals=False,
        )
        source.sha256 = hashlib.sha256(source.content.encode("utf-8")).hexdigest()

    def redact_metadata(value: Any) -> Any:
        if isinstance(value, str):
            return REDACTED if value in literals else sanitize_source(value)
        if isinstance(value, list):
            return [redact_metadata(item) for item in value]
        if isinstance(value, dict):
            return {key: redact_metadata(item) for key, item in value.items()}
        return value

    for endpoint in snapshot.endpoints:
        endpoint.path = sanitize_source(endpoint.path)
        endpoint.summary = redact_metadata(endpoint.summary)
        endpoint.description = redact_metadata(endpoint.description)
        endpoint.parameters = redact_metadata(endpoint.parameters)
        endpoint.request_schema = redact_metadata(endpoint.request_schema)
        endpoint.responses = redact_metadata(endpoint.responses)
    snapshot.scanned_files = len(snapshot.files)
    snapshot.sha256 = hashlib.sha256(
        json.dumps(
            [(item.path, item.sha256) for item in snapshot.files],
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()
    if not snapshot.complete:
        snapshot.warnings.append("部分源文件未纳入分析，文档不得标记为完整。请查看扫描遗漏原因。")
    return snapshot


def snapshot_files(files: list[SourceInput], *, limits: ScanLimits | None = None) -> SourceSnapshot:
    """Build a deterministic snapshot from supplied text using the directory import policy."""
    limits = limits or ScanLimits()
    snapshot = SourceSnapshot()
    seen = set()
    for source in files:
        path = normalize_path(source.path)
        if path.casefold() in seen:
            raise SourceScanError("duplicate_source_path")
        seen.add(path.casefold())
        snapshot.total_files += 1
        if snapshot.total_files > limits.max_entries:
            _skip(snapshot, ".", "entry_limit", incomplete=True)
            break
        _append_source(snapshot, SourceInput(path=path, content=source.content), limits)
    return _finish(snapshot)


def _is_link(path: Path, info: os.stat_result) -> bool:
    """Reject POSIX links and Windows junction/reparse points before opening them."""
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 1024)
    )


def scan_directory(
    root: str | Path,
    *,
    limits: ScanLimits | None = None,
    exclude_paths: Iterable[Path] = (),
) -> SourceSnapshot:
    """Read a designated directory without execution, following links or writing source files."""
    limits = limits or ScanLimits()
    supplied = Path(root).expanduser()
    try:
        if _is_link(supplied, supplied.lstat()):
            raise SourceScanError("source_root_is_link")
        resolved = supplied.resolve(strict=True)
        if not resolved.is_dir():
            raise SourceScanError("source_root_not_directory")
    except OSError:
        raise SourceScanError("source_root_unavailable") from None
    snapshot = SourceSnapshot()
    excluded = set()
    for path in exclude_paths:
        candidate = Path(path).resolve()
        if candidate.is_relative_to(resolved):
            excluded.add(candidate)
    if resolved in excluded:
        _skip(snapshot, ".", "excluded_runtime_directory")
        return _finish(snapshot)
    pending = [resolved]
    entries = 0
    while pending:
        directory = pending.pop()
        try:
            children = []
            for child in directory.iterdir():
                if entries + len(children) >= limits.max_entries:
                    _skip(snapshot, ".", "entry_limit", incomplete=True)
                    return _finish(snapshot)
                children.append(child)
            children.sort(key=lambda item: item.name.casefold())
        except OSError:
            _skip(
                snapshot,
                directory.relative_to(resolved).as_posix(),
                "unreadable_directory",
                incomplete=True,
            )
            continue
        for child in children:
            entries += 1
            relative = child.relative_to(resolved).as_posix()
            if entries > limits.max_entries:
                _skip(snapshot, ".", "entry_limit", incomplete=True)
                return _finish(snapshot)
            try:
                info = child.lstat()
                if _is_link(child, info):
                    _skip(snapshot, relative, "symbolic_link", incomplete=True)
                    continue
                if stat.S_ISDIR(info.st_mode):
                    if child in excluded:
                        _skip(snapshot, relative, "excluded_runtime_directory")
                    elif (
                        child.name.lower() in EXCLUDED_DIRECTORIES
                        or child.name.lower().startswith((".pytest-", ".pt-"))
                    ):
                        _skip(snapshot, relative, "excluded_directory")
                    else:
                        pending.append(child)
                    continue
                snapshot.total_files += 1
                reason = exclusion_reason(relative)
                if reason:
                    _skip(snapshot, relative, reason)
                    continue
                if not stat.S_ISREG(info.st_mode):
                    _skip(snapshot, relative, "not_regular_file", incomplete=True)
                    continue
                if info.st_size > limits.max_file_bytes:
                    _skip(snapshot, relative, "file_size_limit", incomplete=True)
                    continue
                # Re-check containment and file identity before reading any source bytes.
                if not child.resolve(strict=True).is_relative_to(resolved):
                    _skip(snapshot, relative, "outside_source_root", incomplete=True)
                    continue
                with child.open("rb") as stream:
                    opened = os.fstat(stream.fileno())
                    if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                        _skip(snapshot, relative, "source_changed_during_scan", incomplete=True)
                        continue
                    data = stream.read(limits.max_file_bytes + 1)
                if len(data) > limits.max_file_bytes:
                    _skip(snapshot, relative, "file_size_limit", incomplete=True)
                    continue
                text = data.decode("utf-8-sig")
                _append_source(snapshot, SourceInput(path=relative, content=text), limits)
            except UnicodeDecodeError:
                _skip(snapshot, relative, "unsupported_encoding", incomplete=True)
            except OSError:
                _skip(snapshot, relative, "unreadable_file", incomplete=True)
    return _finish(snapshot)


def _literal(node: ast.AST | None):
    """Evaluate only Python literals; imported code and expressions are never executed."""
    try:
        return ast.literal_eval(node) if node is not None else None
    except (ValueError, TypeError, SyntaxError, RecursionError):
        return None


def _keyword(call: ast.Call, name: str):
    """Find a literal keyword argument while retaining None for dynamic expressions."""
    return _literal(next((item.value for item in call.keywords if item.arg == name), None))


def _join_path(prefix: str, path: str) -> str:
    """Combine static registration prefixes and route paths without changing placeholders."""
    if not path:
        return prefix or "/"
    return (prefix.rstrip("/") + "/" + path.lstrip("/")) if prefix else (path or "/")


_GENERIC_SOURCE_DIRS = frozenset(
    {
        "src",
        "app",
        "backend",
        "api",
        "routes",
        "routers",
        "controllers",
        "server",
        "pkg",
        "internal",
        "cmd",
        "lib",
        "main",
    }
)
AUTH_HEADERS = frozenset({"token", "authorization", "x-token", "x-auth-token", "x-api-key"})
type _Schema = dict[str, Any]


def source_service_folder(path: str) -> str:
    """Use the same service boundary for symbol resolution, auth rules and catalog grouping."""
    parts = PurePosixPath(path.replace("\\", "/")).parts
    if len(parts) >= 3 and parts[0].lower() in {"services", "apps", "modules", "packages"}:
        return parts[1]
    if len(parts) >= 2 and parts[0].lower() not in _GENERIC_SOURCE_DIRS:
        return parts[0]
    return ""


def _parameter(
    name: str, location: str, required: bool, schema: _Schema, description: str = ""
) -> _Schema:
    result = {
        "name": name,
        "location": location,
        "required": required,
        "param_type": schema.get("type", "string"),
        "schema_definition": schema,
        "description": description or schema.get("description", ""),
    }
    if "example" in schema or "default" in schema:
        result["example"] = schema.get("example", schema.get("default"))
    return result


def _auth(endpoint: SourceEndpoint, header: str = "Authorization", *, bearer: bool = False) -> None:
    endpoint.auth_required = True
    if header.lower() not in {name.lower() for name in endpoint.auth_schemes}:
        endpoint.auth_schemes.append(header)
    if any(
        p["location"] == "header" and str(p["name"]).lower() == header.lower()
        for p in endpoint.parameters
    ):
        return
    description = (
        "鉴权请求头（静态扫描拦截器识别）"
        if endpoint.framework == "spring"
        else "鉴权请求头（静态扫描识别）"
    )
    param = _parameter(header, "header", True, {"type": "string"}, description)
    if bearer:
        param["example"] = "Bearer <token>"
    endpoint.parameters.append(param)


def _response(endpoint: SourceEndpoint, schema: _Schema | None = None) -> None:
    if endpoint.protocol == "websocket":
        status, description, media = "101", "WebSocket 握手升级成功", "text/plain"
    elif endpoint.protocol == "sse":
        status, description, media = "200", "SSE 流式响应", "text/event-stream"
    else:
        status, description, media = "200", "成功", "application/json"
    endpoint.responses = [
        {
            "status": status,
            "description": description,
            "content_type": media,
            "body_schema": schema or {},
        }
    ]


def _default(schema: _Schema, name: str, value: object) -> None:
    if value is None or value is Ellipsis or is_sensitive_key(name):
        return
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        return
    schema.update(default=value, example=value)


type _Function = ast.FunctionDef | ast.AsyncFunctionDef
_PY_AUTH = re.compile(r"auth|token|jwt|current_user|verify|login|bearer|api_?key", re.I)


def _py_name(node: ast.AST | None) -> str:
    if isinstance(node, ast.Call):
        return _py_name(node.func)
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return ""


def _py_field(annotation: ast.expr | None, default: ast.expr | None):
    """Unwrap Annotated metadata and distinguish required markers from literal defaults."""
    marker = default if isinstance(default, ast.Call) else None
    if isinstance(annotation, ast.Subscript) and _py_name(annotation.value) == "Annotated":
        if isinstance(annotation.slice, ast.Tuple) and annotation.slice.elts:
            annotation, *extras = annotation.slice.elts
            marker = next((v for v in extras if isinstance(v, ast.Call)), marker)
    if marker is not None and marker is default:
        default = next(
            (kw.value for kw in marker.keywords if kw.arg == "default"),
            marker.args[0] if marker.args else None,
        )
    required = default is None or _literal(default) is Ellipsis
    if marker:
        if any(k.arg == "default_factory" for k in marker.keywords):
            required = False
        if isinstance(flag := _keyword(marker, "required"), bool):
            required = flag
    return annotation, marker, required, _literal(default)


def _py_constraints(schema: _Schema, marker: ast.Call | None) -> None:
    if not marker:
        return
    unit = "Items" if schema.get("type") == "array" else "Length"
    mapping = {
        "min_length": "min" + unit,
        "max_length": "max" + unit,
        "ge": "minimum",
        "le": "maximum",
        "gt": "exclusiveMinimum",
        "lt": "exclusiveMaximum",
        "pattern": "pattern",
        "regex": "pattern",
        "description": "description",
        "example": "example",
    }
    for kw in marker.keywords:
        value = _literal(kw.value)
        if isinstance(value, float) and not math.isfinite(value):
            continue
        if kw.arg in mapping and isinstance(value, (str, int, float)):
            schema[mapping[kw.arg]] = value


def _py_args(node: _Function):
    positional = node.args.posonlyargs + node.args.args
    defaults = [None] * (len(positional) - len(node.args.defaults)) + list(node.args.defaults)
    for arg, default in zip(
        positional + node.args.kwonlyargs, defaults + node.args.kw_defaults, strict=True
    ):
        yield arg.arg, *_py_field(arg.annotation, default)


@dataclass
class _PythonIndex:
    models: dict[str, ast.ClassDef] = field(default_factory=dict)
    functions: dict[str, _Function] = field(default_factory=dict)
    providers: dict[str, ast.Call] = field(default_factory=dict)

    def add(self, tree: ast.Module) -> None:
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and any(
                _py_name(b) == "BaseModel" for b in node.bases
            ):
                self.models[node.name] = node
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.functions[node.name] = node
            elif isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Call):
                if _py_name(node.value) in {"APIKeyHeader", "OAuth2PasswordBearer", "HTTPBearer"}:
                    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                    for target in targets:
                        if isinstance(target, ast.Name):
                            self.providers[target.id] = node.value

    def schema(self, node: ast.expr | None, seen: tuple[str, ...] = ()) -> _Schema:
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            return self.schema(
                node.right
                if _py_name(node.left) == ""
                and isinstance(node.left, ast.Constant)
                and node.left.value is None
                else node.left,
                seen,
            )
        if isinstance(node, ast.Subscript):
            name = _py_name(node.value)
            args = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            if name in {"list", "List", "set", "Set", "Sequence"} and args:
                return {"type": "array", "items": self.schema(args[0], seen)}
            if name in {"Optional", "Union", "Annotated"} and args:
                return self.schema(args[0], seen)
            return {"type": "object"}
        name = _py_name(node)
        if name in self.models:
            if name in seen or len(seen) >= 4:
                return {"type": "object"}
            properties = {}
            required = []
            for item in self.models[name].body:
                if not isinstance(item, ast.AnnAssign) or not isinstance(item.target, ast.Name):
                    continue
                key = item.target.id
                annotation, marker, needed, default = _py_field(item.annotation, item.value)
                prop = self.schema(annotation, (*seen, name))
                _default(prop, key, default)
                _py_constraints(prop, marker)
                properties[key] = prop
                if needed:
                    required.append(key)
            return {"type": "object", "properties": properties, "required": required}
        formats = {"EmailStr": "email", "date": "date", "datetime": "date-time", "UUID": "uuid"}
        if name in formats:
            return {"type": "string", "format": formats[name]}
        types = {
            "int": "integer",
            "float": "number",
            "bool": "boolean",
            "dict": "object",
            "list": "array",
        }
        return {"type": types.get(name, "string")}

    def dependency(self, marker: ast.Call, seen: tuple[str, ...] = ()) -> set[str]:
        target = (
            marker.args[0]
            if marker.args
            else next((kw.value for kw in marker.keywords if kw.arg == "dependency"), None)
        )
        name = _py_name(target)
        if not name or name in seen or len(seen) > 8:
            return set()
        provider = self.providers.get(name, target)
        if isinstance(provider, ast.Call):
            if _py_name(provider) == "APIKeyHeader":
                return {str(_keyword(provider, "name") or "X-API-Key")}
            if _py_name(provider) in {"HTTPBearer", "OAuth2PasswordBearer"}:
                return {"Authorization"}
        headers: set[str] = set()
        auth = bool(_PY_AUTH.search(name))
        if func := self.functions.get(name):
            auth |= any(
                _PY_AUTH.search(_py_name(n)) is not None
                for n in ast.walk(func)
                if isinstance(n, (ast.Name, ast.Attribute, ast.Constant))
            )
            for arg, _, dep, _, _ in _py_args(func):
                if _py_name(dep) in {"Depends", "Security"}:
                    headers.update(self.dependency(dep, (*seen, name)))
                elif _py_name(dep) == "Header":
                    header = str(_keyword(dep, "alias") or arg.replace("_", "-"))
                    if auth or _PY_AUTH.search(arg) or _PY_AUTH.search(header):
                        headers.add(header)
        return headers or ({"Authorization"} if auth else set())

    def dependencies(self, call: ast.Call) -> set[str]:
        headers: set[str] = set()
        for kw in call.keywords:
            if kw.arg == "dependencies":
                for dep in ast.walk(kw.value):
                    if isinstance(dep, ast.Call) and _py_name(dep) in {"Depends", "Security"}:
                        headers.update(self.dependency(dep))
        return headers

    def handler(
        self, endpoint: SourceEndpoint, node: _Function, decorator: ast.Call, inherited: set[str]
    ) -> None:
        doc = (ast.get_docstring(node) or "").strip().splitlines()
        if doc:
            endpoint.summary = doc[0]
            endpoint.description = "\n".join(doc[1:]).strip()
        headers = inherited | self.dependencies(decorator)
        if any(
            _py_name(d) in {"login_required", "jwt_required", "auth_required", "token_required"}
            for d in node.decorator_list
        ):
            headers.add("Authorization")
        for name, annotation, marker, required, default in _py_args(node):
            if name in {"self", "cls"} or _py_name(annotation) in {
                "Request",
                "Response",
                "BackgroundTasks",
                "WebSocket",
            }:
                continue
            kind = _py_name(marker)
            if kind in {"Depends", "Security"}:
                headers.update(self.dependency(marker))
                continue
            schema = self.schema(annotation)
            _default(schema, name, default)
            _py_constraints(schema, marker)
            if "{" + name + "}" in endpoint.path:
                location, required = "path", True
            elif kind == "Header":
                location = "header"
                name = str(_keyword(marker, "alias") or name.replace("_", "-"))
                if name.lower() in AUTH_HEADERS:
                    headers.add(name)
            elif (kind == "Body" or "properties" in schema) and endpoint.method in {
                "POST",
                "PUT",
                "PATCH",
                "DELETE",
            }:
                endpoint.request_schema = schema
                endpoint.request_body_required = True
                continue
            else:
                location = "query"
                if marker:
                    name = str(_keyword(marker, "alias") or name)
            endpoint.parameters.append(_parameter(name, location, required, schema))
        for header in sorted(headers):
            _auth(endpoint, header)
        if endpoint.method == "WEBSOCKET":
            endpoint.protocol = "websocket"
            _response(endpoint)
            return
        model = next(
            (kw.value for kw in decorator.keywords if kw.arg == "response_model"), node.returns
        )
        response = self.schema(model) if model else {}
        for child in ast.walk(node):
            if isinstance(child, ast.Call) and (
                _py_name(child) == "EventSourceResponse"
                or (
                    _py_name(child) == "StreamingResponse"
                    and _keyword(child, "media_type") == "text/event-stream"
                )
            ):
                endpoint.protocol = "sse"
                _response(endpoint)
                return
            if isinstance(child, ast.Return) and isinstance(child.value, ast.Dict) and not response:
                properties = {}
                for key, value in zip(child.value.keys, child.value.values, strict=True):
                    if isinstance(k := _literal(key), str):
                        kind = {
                            int: "integer",
                            float: "number",
                            bool: "boolean",
                            list: "array",
                            dict: "object",
                        }.get(type(_literal(value)), "string")
                        properties[k] = {"type": kind}
                response = {"type": "object", "properties": properties}
        if response:
            _response(endpoint, response)


def _python_endpoints(files: list[SourceFile], warnings: list[str]) -> list[SourceEndpoint]:
    """Resolve Python router declarations, literal mounts and cross-file imports through AST."""
    index = _PythonIndex()
    trees = {}
    routers = {}
    imports = {}
    mounts = {}
    declarations = []
    for source in files:
        if not source.path.endswith(".py"):
            continue
        try:
            tree = ast.parse(source.content)
        except (SyntaxError, RecursionError):
            warnings.append(f"{source.path} 无法完成 Python 静态语法分析，保留全文供 AI 核验。")
            continue
        index.add(tree)
        trees[source.path] = tree
        imports[source.path] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                for alias in node.names:
                    imports[source.path][alias.asname or alias.name] = (
                        node.module,
                        alias.name,
                        node.level,
                    )
            if not isinstance(node, (ast.Assign, ast.AnnAssign)) or not isinstance(
                node.value, ast.Call
            ):
                continue
            call = node.value
            name = ast.unparse(call.func).split(".")[-1]
            if name not in {"APIRouter", "FastAPI", "Flask", "Blueprint"}:
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            prefix_key = "url_prefix" if name == "Blueprint" else "prefix"
            prefix = _keyword(call, prefix_key)
            notes = []
            if prefix is None and any(item.arg == prefix_key for item in call.keywords):
                warnings.append(f"{source.path}:{node.lineno} 路由前缀为动态表达式，路径待核验。")
                notes.append("动态路由前缀需核验")
            for target in targets:
                if isinstance(target, ast.Name):
                    routers[(source.path, target.id)] = (
                        prefix if isinstance(prefix, str) else "",
                        name,
                        notes,
                        call,
                    )

    def resolve(file: str, name: str):
        """Resolve an imported router by module suffix, refusing ambiguous source matches."""
        local = (file, name)
        if local in routers:
            return local
        imported = imports.get(file, {}).get(name)
        if not imported:
            return None
        module, attribute, level = imported
        suffix = module.replace(".", "/") + ".py"
        if level:
            base = PurePosixPath(file).parent
            for _ in range(level - 1):
                base = base.parent
            suffix = str(base / suffix)
        matches = [
            key
            for key in routers
            if key[1] == attribute and (key[0] == suffix or key[0].endswith("/" + suffix))
        ]
        return matches[0] if len(matches) == 1 else None

    for file, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                call = node
                owner = resolve(file, ast.unparse(call.func.value))
                if call.func.attr in {"include_router", "register_blueprint", "mount"} and owner:
                    child_node = (
                        call.args[1]
                        if call.func.attr == "mount" and len(call.args) > 1
                        else (call.args[0] if call.args else None)
                    )
                    if child_node is None:
                        child_node = next(
                            (
                                item.value
                                for item in call.keywords
                                if item.arg in {"router", "blueprint", "app"}
                            ),
                            None,
                        )
                    child = resolve(file, ast.unparse(child_node)) if child_node else None
                    prefix = (
                        _literal(call.args[0])
                        if call.func.attr == "mount" and call.args
                        else _keyword(
                            call, "prefix" if call.func.attr == "include_router" else "url_prefix"
                        )
                    )
                    if child:
                        mounts.setdefault(child, []).append(
                            (
                                owner,
                                prefix if isinstance(prefix, str) else "",
                                call.func.attr == "register_blueprint" and prefix is not None,
                                index.dependencies(call),
                            )
                        )
                    else:
                        warnings.append(
                            f"{file}:{node.lineno} 无法静态关联子路由，挂载路径待核验。"
                        )
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                if not isinstance(decorator, ast.Call) or not isinstance(
                    decorator.func, ast.Attribute
                ):
                    continue
                kind = decorator.func.attr.lower()
                if kind not in {item.lower() for item in HTTP_METHODS} | {
                    "route",
                    "api_route",
                    "websocket",
                    "websocket_route",
                }:
                    continue
                owner = resolve(file, ast.unparse(decorator.func.value))
                path = (
                    _literal(decorator.args[0]) if decorator.args else _keyword(decorator, "path")
                )
                if not isinstance(path, str):
                    warnings.append(f"{file}:{decorator.lineno} 接口路径为动态表达式，需核验。")
                    continue
                methods = (
                    _keyword(decorator, "methods")
                    if kind in {"route", "api_route"}
                    else ["WEBSOCKET" if "websocket" in kind else kind.upper()]
                )
                if (
                    kind in {"route", "api_route"}
                    and any(item.arg == "methods" for item in decorator.keywords)
                    and not isinstance(methods, (list, tuple))
                ):
                    warnings.append(f"{file}:{decorator.lineno} HTTP 方法为动态表达式，需核验。")
                    continue
                methods = methods if isinstance(methods, (list, tuple)) else ["GET"]
                if owner and routers[owner][1] in {"Flask", "Blueprint"}:
                    path = re.sub(r"<(?:[\w]+:)?([\w]+)>", r"{\1}", path)
                declarations.append((file, decorator, owner, path, methods, node))

    def prefixes(owner, visited=frozenset()):
        """Expand every static mount path and terminate cyclic registrations explicitly."""
        if owner is None:
            return [("", ["路由对象或挂载前缀无法静态确认"], set())]
        if owner in visited:
            return [(routers[owner][0], ["路由挂载存在循环，前缀待核验"], set())]
        own = routers[owner][0]
        own_notes = routers[owner][2]
        auth = index.dependencies(routers[owner][3])
        if owner not in mounts:
            return [(own, own_notes, auth)]
        output = []
        for parent, mount_prefix, override, dependencies in mounts[owner]:
            for base, notes, inherited in prefixes(parent, visited | {owner}):
                path = _join_path(base, mount_prefix)
                if not override:
                    path = _join_path(path, own)
                output.append(
                    (path.rstrip("/"), notes + own_notes, auth | inherited | dependencies)
                )
        return output

    output = []
    for file, decorator, owner, path, methods, node in declarations:
        for prefix, notes, inherited in prefixes(owner):
            for method in methods:
                if isinstance(method, str):
                    endpoint = SourceEndpoint(
                        method=method.upper(),
                        path=_join_path(prefix, path),
                        file=file,
                        line=decorator.lineno,
                        framework="python",
                        warnings=notes,
                    )
                    index.handler(endpoint, node, decorator, inherited)
                    output.append(endpoint)
    return output


def _annotation_arguments(content: str, start: int) -> tuple[str, int]:
    """Read balanced Java annotation arguments, including multiline nested annotations."""
    position = start
    while position < len(content) and content[position].isspace():
        position += 1
    if position >= len(content) or content[position] != "(":
        return "", position
    depth = 0
    quoted = False
    escaped = False
    for end in range(position, len(content)):
        char = content[end]
        if quoted:
            if char == '"' and not escaped:
                quoted = False
            escaped = char == "\\" and not escaped
        elif char == '"':
            quoted = True
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return content[position + 1 : end], end + 1
    return "", position


def _spring_paths(arguments: str) -> list[str]:
    """Read mapping value/path arrays while ignoring unrelated produces/consumes strings."""
    selected = re.search(r"\b(?:value|path)\s*=\s*(\{[^}]*\}|\"(?:\\.|[^\"])*\")", arguments, re.S)
    if selected is None and re.search(r"\b(?:value|path)\s*=", arguments):
        return []
    fragment = selected.group(1) if selected else re.split(r",\s*\w+\s*=", arguments, maxsplit=1)[0]
    if selected is None and re.match(r"\s*\w+\s*=", fragment):
        return [""]
    without_literals = re.sub(r'"(?:\\.|[^"\\])*"', "", fragment)
    if "+" in without_literals or (
        fragment.strip() and not fragment.lstrip().startswith(('"', "{"))
    ):
        return []
    values = re.findall(r'"((?:\\.|[^"\\])*)"', fragment)
    return values or [""]


def _split_arguments(text: str) -> list[str]:
    """Split top-level arguments while retaining nested annotations and generic types."""
    result = []
    start = depth = 0
    for token in re.finditer(STRING_LITERAL + r"|[<>(){},\[\]]", text):
        if token[0] in "(<{[":
            depth += 1
        elif token[0] in ")>}]":
            depth = max(0, depth - 1)
        elif token[0] == "," and not depth:
            result.append(text[start : token.start()].strip())
            start = token.end()
    if text[start:].strip():
        result.append(text[start:].strip())
    return result


def _java_text(source: SourceFile) -> str:
    # Replace comments with equal-length whitespace to preserve declaration line evidence.
    return re.sub(
        r'"(?:\\.|[^"\\])*"|/\*.*?\*/|//[^\n]*',
        lambda match: match[0] if match[0].startswith('"') else re.sub(r"[^\n]", " ", match[0]),
        source.content,
        flags=re.S,
    )


def _java_annotations(text: str):
    end = 0
    for annotation in re.finditer(r"@([\w.]+)\b", text):
        if annotation.start() < end:
            continue
        args, end = _annotation_arguments(text, annotation.end())
        yield annotation[1].split(".")[-1], args, annotation.start(), end


def _without_annotations(text: str) -> str:
    # Annotation array braces are not Java block boundaries around class declarations.
    result = list(text)
    for _, _, start, end in _java_annotations(text):
        result[start:end] = " " * (end - start)
    return "".join(result)


def _javadoc(fragment: str) -> list[str]:
    comments = re.findall(r"/\*\*(.*?)\*/", fragment, re.S)
    if not comments:
        return []
    lines = (line.strip().lstrip("*").strip() for line in comments[-1].splitlines())
    return [
        line
        for line in lines
        if line
        and not line.startswith("@")
        and not re.match(r"(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+/", line)
    ]


def _java_literal(raw: str) -> Any:
    try:
        return json.loads(re.sub(r"(?<=\d)[lLfFdD]$", "", raw.strip()))
    except (ValueError, RecursionError):
        return None


def _java_constraints(schema: _Schema, annotations: dict[str, str]) -> None:
    if "Email" in annotations:
        schema["format"] = "email"
    size = annotations.get("Size") or annotations.get("Length", "")
    for key, number in re.findall(r"\b(min|max)\s*=\s*(\d{1,9})\b", size):
        schema[key + ("Items" if schema.get("type") == "array" else "Length")] = int(number)
    if pattern := re.search(r'\bregexp\s*=\s*("(?:\\.|[^"\\])*")', annotations.get("Pattern", "")):
        if isinstance(value := _java_literal(pattern[1]), str):
            schema["pattern"] = value
    for key in ("Min", "Max", "DecimalMin", "DecimalMax"):
        if match := re.match(
            r'\s*(?:value\s*=\s*)?"?(-?\d{1,50}(?:\.\d{1,50})?)', annotations.get(key, "")
        ):
            schema["minimum" if key.endswith("Min") else "maximum"] = _java_literal(match[1])


@dataclass
class _JavaField:
    name: str
    type_name: str
    annotations: dict[str, str]
    description: str
    default: object


@dataclass
class _JavaClass:
    body: str
    generics: list[str]
    fields: list[_JavaField] = field(default_factory=list)


_JAVA_TYPE = r"[\w.]+(?:\s*<[^;(){}=]+>)?(?:\s*\[\])?\??"
_JAVA_FIELD = re.compile(rf"\bprivate\s+(?:final\s+)?({_JAVA_TYPE})\s+(\w+)\s*(?:=\s*([^;]*))?;")
_JAVA_TYPES = {
    "String": "string",
    "CharSequence": "string",
    "char": "string",
    **dict.fromkeys(
        "Long Integer Short Byte int long short byte BigInteger Int".split(), "integer"
    ),
    **dict.fromkeys("Double Float BigDecimal double float".split(), "number"),
    "Boolean": "boolean",
    "boolean": "boolean",
}


def _java_classes(source: SourceFile, text: str, clean: str) -> dict[str, _JavaClass]:
    classes = {}
    braces = {}
    stack = []
    for token in re.finditer(STRING_LITERAL + r"|[{}]", clean):
        if token[0] == "{":
            stack.append(token.start())
        elif token[0] == "}" and stack:
            braces[stack.pop()] = token.start()
    for match in re.finditer(r"\bclass\s+(\w+)\s*(?:<([^>{;]+)>)?[^;{]*\{", clean):
        start = match.end()
        end = braces.get(start - 1, len(text))
        generics = [part.split()[0] for part in _split_arguments(match[2] or "") if part]
        cls = _JavaClass(text[start:end], generics)
        classes[match[1]] = cls
        for member in _JAVA_FIELD.finditer(clean, start, end):
            before = max(
                start,
                clean.rfind(";", start, member.start()) + 1,
                clean.rfind("}", start, member.start()) + 1,
            )
            annotations = {
                name: args for name, args, _, _ in _java_annotations(text[before : member.start()])
            }
            description = " ".join(_javadoc(source.content[before : member.start()]))
            cls.fields.append(
                _JavaField(
                    member[2], member[1], annotations, description, _java_literal(member[3] or "")
                )
            )
    return classes


@dataclass
class _SpringIndex:
    classes: dict[str, _JavaClass] = field(default_factory=dict)
    rules: list[tuple[list[str], list[str], str, bool]] = field(default_factory=list)

    def schema(self, raw: str, seen: tuple[str, ...] = (), depth: int = 0) -> _Schema:
        raw = re.sub(r"\s+", "", raw).removesuffix("?")
        if depth > 12:
            return {}
        if raw.endswith("[]"):
            return {"type": "array", "items": self.schema(raw[:-2], seen, depth + 1)}
        base, _, arguments = raw.partition("<")
        name = base.split(".")[-1]
        args = _split_arguments(arguments.removesuffix(">"))
        if name in _JAVA_TYPES:
            return {"type": _JAVA_TYPES[name]}
        if name in {
            "LocalDate",
            "LocalDateTime",
            "OffsetDateTime",
            "ZonedDateTime",
            "Instant",
            "Date",
        }:
            return {"type": "string", "format": "date" if name == "LocalDate" else "date-time"}
        if name in {"List", "Set", "Collection"}:
            return {"type": "array", "items": self.schema(args[0], seen, depth + 1) if args else {}}
        if name in {"ResponseEntity", "Optional", "Mono"} and args:
            return self.schema(args[0], seen, depth + 1)
        if name in {"", "void", "Void", "Unit"}:
            return {}
        if name in seen or len(seen) > 3 or name not in self.classes:
            return {"type": "object"}
        cls = self.classes[name]
        substitutions = dict(zip(cls.generics, args, strict=False))
        properties = {}
        required = []
        for member in cls.fields:
            resolved = re.sub(r"\b\w+\b", lambda m: substitutions.get(m[0], m[0]), member.type_name)
            prop = self.schema(resolved, (*seen, name), depth + 1)
            if {"NotBlank", "NotEmpty", "NotNull"} & member.annotations.keys():
                required.append(member.name)
            _java_constraints(prop, member.annotations)
            _default(prop, member.name, member.default)
            if member.description:
                prop["description"] = member.description
                enum = re.search(
                    r"(?<![A-Za-z0-9_/])[a-z][a-z0-9_]*(?:/[a-z][a-z0-9_]*)+"
                    r"(?![A-Za-z0-9_/])",
                    member.description,
                )
                if enum and prop.get("type") == "string":
                    prop["enum"] = enum[0].split("/")
            properties[member.name] = prop
        return {"type": "object", "properties": properties, "required": required}

    def resolve(self, text: str, expression: str) -> str:
        match = re.match(r"(?:new\s+|this\.)?(\w+)", expression.strip())
        if not match:
            return ""
        bean = match[1]
        declaration = re.search(rf"\b(\w+)\s+{re.escape(bean)}\b", text)
        candidates = [bean, bean[:1].upper() + bean[1:]]
        if declaration:
            candidates.insert(0, declaration[1])
        return next((self.classes[key].body for key in candidates if key in self.classes), "")


def _ant_match(pattern: str, path: str) -> bool:
    parts = []
    for segment in pattern.strip("/").split("/"):
        if segment == "**":
            parts.append(r"(?:/[^/]+)*")
        else:
            parts.append("/" + re.escape(segment).replace(r"\*", "[^/]*"))
    return re.fullmatch("".join(parts), path.rstrip("/")) is not None or pattern == path


def _chain(text: str, start: int) -> dict[str, list[str]]:
    calls: dict[str, list[str]] = {}
    while call := re.compile(r"\s*\.\s*(\w+)\s*(?=\()").match(text, start):
        args, start = _annotation_arguments(text, call.end())
        calls.setdefault(call[1], []).extend(_split_arguments(args))
    return calls


def _spring_rules(index: _SpringIndex, text: str) -> None:
    def add_rule(body: str, calls: dict[str, list[str]]) -> None:
        if not re.search(
            r"401|UNAUTHORIZED|jwt|token|Authorization|未登录|api[-_]?key", body, re.I
        ):
            return
        names = re.findall(r'\bgetHeader\s*\(\s*"([^"]+)"', body)
        header = next(
            (name for name in names if name.lower() in AUTH_HEADERS),
            names[0] if names else "Authorization",
        )
        bearer = bool(re.search(r'"Bearer\s', body, re.I))

        def patterns(key: str) -> list[str]:
            return re.findall(r'"(/[^"\n]*)"', ",".join(calls.get(key, [])))

        include = patterns("addPathPatterns") if "addPathPatterns" in calls else ["/**"]
        index.rules.append((include, patterns("excludePathPatterns"), header, bearer))

    for registration in re.finditer(r"\.\s*addInterceptor\b", text):
        bean, end = _annotation_arguments(text, registration.end())
        add_rule(index.resolve(text, bean), _chain(text, end))
    for cls in re.finditer(r"\bclass\s+(\w+)[^{;]*\b(?:OncePerRequestFilter|Filter)\b", text):
        if cls[1] in index.classes:
            add_rule(index.classes[cls[1]].body, {})


def _spring_parameter(endpoint: SourceEndpoint, raw: str, index: _SpringIndex) -> None:
    annotations = {name: args for name, args, _, _ in _java_annotations(raw)}
    declaration = _without_annotations(raw).strip()
    param = re.search(rf"({_JAVA_TYPE})\s+(\w+)$", declaration)
    if param:
        type_name, name = param.groups()
    elif kotlin := re.match(rf"(\w+)\s*:\s*({_JAVA_TYPE})", declaration):
        name, type_name = kotlin.groups()
    else:
        return
    if type_name.split(".")[-1] in {
        "HttpServletRequest",
        "HttpServletResponse",
        "BindingResult",
        "Model",
        "Principal",
        "Authentication",
    }:
        return
    locations = {
        "PathVariable": "path",
        "RequestParam": "query",
        "RequestHeader": "header",
        "CookieValue": "cookie",
        "RequestBody": "body",
    }
    kind = next((key for key in locations if key in annotations), None)
    schema = index.schema(type_name)
    if not kind:
        if endpoint.method == "GET" and "properties" in schema:
            for key, prop in schema["properties"].items():
                endpoint.parameters.append(_parameter(key, "query", False, prop))
        return
    location = locations[kind]
    args = annotations[kind]
    required = not re.search(r"\brequired\s*=\s*false\b", args)
    if location == "body":
        endpoint.request_schema = schema
        endpoint.request_body_required = required
        return
    if alias := re.search(r'(?:^\s*|\b(?:name|value)\s*=\s*)"([^"]+)"', args):
        name = alias[1]
    if re.search(r"\bdefaultValue\s*=", args):
        required = False
        if match := re.search(r'\bdefaultValue\s*=\s*"([^"]*)"', args):
            value = match[1] if schema.get("type") == "string" else _java_literal(match[1])
            _default(schema, name, value)
    if location == "path":
        required = True
        if schema.get("type") == "integer" and (name == "id" or name.endswith(("Id", "_id"))):
            schema["minimum"] = 1
    _java_constraints(schema, annotations)
    param_info = _parameter(name, location, required, schema)
    if location == "path" and schema.get("type") == "integer":
        param_info["example"] = max(1, schema.get("minimum", 1))
    endpoint.parameters.append(param_info)
    if location == "header" and name.lower() in AUTH_HEADERS:
        _auth(endpoint, name)


def _handshake(endpoint: SourceEndpoint, body: str) -> None:
    """Only a missing-token rejection makes credentials mandatory on a handshake."""
    # Exclude request.getHeaders().getFirst(...) so header lookups are not
    # misclassified as query params.
    query_body = re.sub(r"\bgetHeaders\s*\(\s*\)\s*\.\s*getFirst\s*\([^)]*\)", "", body)
    names = re.findall(r'\b(?:getFirst|getParameter)\s*\(\s*"([^"]+)"', query_body)
    missing = re.compile(
        r"\b(?:\w*token\s*==\s*null|null\s*==\s*\w*token|"
        r"\w*token\.is(?:Blank|Empty)\(\)|is(?:Blank|Empty)\(\w*token\))",
        re.I,
    )
    for branch in re.finditer(r"\bif\s*(?=\()", body):
        condition, end = _annotation_arguments(body, branch.end())
        if not missing.search(condition) or re.search(r"!=\s*null|!\s*\w*token\.", condition, re.I):
            continue
        rejection = body[end:].split("}", 1)[0]
        if re.search(r"401|UNAUTHORIZED", rejection) and re.search(r"return\s+false", rejection):
            endpoint.auth_required = True
            if "token" not in endpoint.auth_schemes:
                endpoint.auth_schemes.append("token")
    existing = {p["name"] for p in endpoint.parameters}
    for name in dict.fromkeys(names):
        if name not in existing:
            required = endpoint.auth_required and name.lower() == "token"
            endpoint.parameters.append(_parameter(name, "query", required, {"type": "string"}))


def _spring_sockets(source: SourceFile, text: str, index: _SpringIndex) -> list[SourceEndpoint]:
    output = []
    for match in re.finditer(r"@(?:[\w.]+\.)?ServerEndpoint\b|\.\s*addHandler\b", text):
        args, end = _annotation_arguments(text, match.end())
        handler = ""
        interceptors = []
        if match[0].startswith("@"):
            paths = _spring_paths(args)
        else:
            fragments = _split_arguments(args)
            if len(fragments) < 2:
                continue
            handler = index.resolve(text, fragments[0])
            paths = [
                value for part in fragments[1:] if isinstance(value := _java_literal(part), str)
            ]
            interceptors = _chain(text, end).get("addInterceptors", [])
        for path in paths:
            if not path.startswith("/"):
                continue
            endpoint = SourceEndpoint(
                method="WEBSOCKET",
                path=path,
                protocol="websocket",
                framework="spring",
                file=source.path,
                line=text.count("\n", 0, match.start()) + 1,
            )
            _response(endpoint)
            for bean in interceptors:
                _handshake(endpoint, index.resolve(text, bean))
            if '"ping"' in handler:
                messages = ['{"type":"ping"}']
                if '"peers"' in handler:
                    messages.append('{"type":"peers"}')
                endpoint.request_example = messages
            output.append(endpoint)
    return output


def _spring_endpoints(
    source: SourceFile, warnings: list[str], index: _SpringIndex | None = None
) -> list[SourceEndpoint]:
    """Extract Spring mappings with class prefixes, arrays and multiline annotations."""
    text = _java_text(source)
    declaration_text = _without_annotations(text)
    if index is None:
        index = _SpringIndex(_java_classes(source, text, declaration_text))
        _spring_rules(index, text)
    mappings = []
    for match in re.finditer(r"@(Get|Post|Put|Patch|Delete|Request)Mapping\b", text):
        arguments, end = _annotation_arguments(text, match.end())
        mappings.append((match, arguments, end))
    classes = []
    class_mappings = set()
    for declaration in re.finditer(r"\bclass\s+\w+", text):
        start = (
            max(
                declaration_text.rfind("}", 0, declaration.start()),
                declaration_text.rfind(";", 0, declaration.start()),
            )
            + 1
        )
        candidates = [
            (match, args)
            for match, args, end in mappings
            if start <= match.start() < declaration.start()
        ]
        paths = [""]
        for match, arguments in candidates:
            paths = _spring_paths(arguments)
            class_mappings.add(match.start())
            if not paths:
                warnings.append(f"{source.path} 类级路由前缀含动态表达式，需核验。")
        secured = bool(re.search(r"@(?:PreAuthorize|Secured)\b", text[start : declaration.start()]))
        classes.append((declaration.start(), paths, secured))
    output = _spring_sockets(source, text, index)
    for match, arguments, _end in mappings:
        if match.start() in class_mappings:
            continue
        ancestors = [item for item in classes if item[0] < match.start()]
        bases = ancestors[-1][1] if ancestors else [""]
        methods = (
            re.findall(r"RequestMethod\.(\w+)", arguments)
            if match[1] == "Request"
            else [match[1].upper()]
        )
        methods = methods or list(HTTP_METHODS)
        paths = _spring_paths(arguments)
        if not paths:
            warnings.append(f"{source.path} 方法路由含动态表达式，需核验。")
        start = 1 + max(declaration_text.rfind(c, 0, match.start()) for c in ";{}")
        docs = _javadoc(source.content[start : match.start()])
        signature = re.compile(
            rf"\s*(?:(?:public|final|private|protected|static|abstract|suspend|open)"
            rf"\s+)*({_JAVA_TYPE})\s+\w+\s*(?=\()"
        )
        method_match = signature.match(declaration_text, _end)
        params, result_type = "", ""
        if method_match:
            params, end = _annotation_arguments(text, method_match.end())
            result_type = method_match[1]
            if result_type == "fun":
                result = re.compile(rf"\s*:\s*({_JAVA_TYPE})").match(text, end)
                result_type = result[1] if result else ""
        secured = (ancestors and ancestors[-1][2]) or re.search(
            r"@(?:PreAuthorize|Secured)\b",
            text[start : method_match.end() if method_match else _end],
        )
        sse = re.search(r"\bproduces\s*=[\s\S]*(?:TEXT_EVENT_STREAM|text/event-stream)", arguments)
        sse = sse or re.search(r"\b(?:Flux\s*<|SseEmitter\b)", result_type)
        for base in bases:
            for path in paths:
                for method in methods:
                    endpoint = SourceEndpoint(
                        method=method,
                        path=_join_path(base, path),
                        file=source.path,
                        line=text.count("\n", 0, match.start()) + 1,
                        framework="spring",
                        summary=docs[0] if docs else "",
                        description="\n".join(docs[1:]),
                        protocol="sse" if sse else "http",
                    )
                    for raw in _split_arguments(params):
                        _spring_parameter(endpoint, raw, index)
                    if secured:
                        endpoint.auth_required = True
                    _response(endpoint, {} if sse else index.schema(result_type))
                    output.append(endpoint)
    for endpoint in output:
        for include, exclude, header, bearer in index.rules:
            if any(_ant_match(p, endpoint.path) for p in include) and not any(
                _ant_match(p, endpoint.path) for p in exclude
            ):
                _auth(endpoint, header, bearer=bearer)
        if endpoint.auth_required and not endpoint.auth_schemes:
            _auth(endpoint)
    return output


def _express_endpoints(source: SourceFile) -> list[SourceEndpoint]:
    """Extract literal Express calls and route chains; imported/dynamic mounts stay qualified."""
    text = re.sub(
        r"/\*.*?\*/|^\s*//[^\n]*",
        lambda match: re.sub(r"[^\n]", " ", match[0]),
        source.content,
        flags=re.S | re.M,
    )
    mounts = {}
    owners = {"app", "router"}
    owners.update(
        re.findall(
            r"\b(?:const|let|var)\s+(\w+)\s*=\s*(?:new\s+)?"
            r"(?:express\s*\(|(?:express\s*\.\s*)?Router\s*\()",
            text,
        )
    )
    auth_pattern = re.compile(
        r"(?:^|,)\s*\[?\s*(?:\w+\.)?(?:auth|authenticate|verifyToken|"
        r"requireAuth|jwt|protect)(?:Middleware)?\b",
        re.I,
    )
    middleware: dict[str, list[tuple[str, int]]] = {}
    for match in re.finditer(r"\b(\w+)\.use\s*(?=\()", text):
        if match[1] not in owners:
            continue
        args, _ = _annotation_arguments(text, match.end())
        prefix = re.match(r"\s*(['\"])(.*?)\1\s*,", args)
        path = prefix[2] if prefix else ""
        handlers = args[prefix.end() :] if prefix else args
        if auth_pattern.search(handlers):
            middleware.setdefault(match[1], []).append((path, match.start()))
        child = handlers.split(",")[-1].strip()
        if child in owners:
            mounts.setdefault(child, []).append((match[1], path, match.start()))

    def guarded(owner: str, path: str, position: int) -> bool:
        return any(
            pos <= position
            and (
                not prefix
                or prefix == "/"
                or path == prefix
                or path.startswith(prefix.rstrip("/") + "/")
            )
            for prefix, pos in middleware.get(owner, [])
        )

    def prefixes(owner: str, path: str, position: int, visited=frozenset()):
        """Expand literal same-file Express mounts and qualify unknown exported roots."""
        auth = guarded(owner, path, position)
        if owner in visited:
            return [(path, ["路由挂载存在循环，前缀待核验"], auth)]
        if owner not in mounts:
            notes = [] if owner == "app" else ["导出路由的跨文件挂载前缀需核验"]
            return [(path, notes, auth)]
        output = []
        for parent, prefix, pos in mounts[owner]:
            for full, notes, inherited in prefixes(
                parent, _join_path(prefix, path), pos, visited | {owner}
            ):
                output.append((full, notes, auth or inherited))
        return output

    output = []
    pattern = r"\b(\w+)\.(get|post|put|patch|delete|head|options|all|route)\s*\(\s*(['\"])(.*?)\3"
    for match in re.finditer(pattern, text, re.S):
        owner, kind, _, path = match.groups()
        if owner not in owners or not path.startswith("/"):
            continue
        args, end = _annotation_arguments(text, text.index("(", match.start()))
        methods = [(kind.upper(), args)]
        if kind == "all":
            methods = [(method, args) for method in HTTP_METHODS]
        if kind == "route":
            methods = [
                (method.upper(), ",".join(handlers))
                for method, handlers in _chain(text, end).items()
                if method.upper() in HTTP_METHODS
            ]
        for full, notes, inherited in prefixes(owner, path, match.start()):
            for method, handlers in methods:
                endpoint = SourceEndpoint(
                    method=method,
                    path=re.sub(r":([A-Za-z_]\w*)", r"{\1}", full),
                    file=source.path,
                    line=text.count("\n", 0, match.start()) + 1,
                    framework="express",
                    warnings=notes,
                )
                if inherited or auth_pattern.search(handlers):
                    _auth(endpoint)
                output.append(endpoint)
    return output


def discover_endpoints(
    files: list[SourceFile], warnings: list[str] | None = None
) -> list[SourceEndpoint]:
    """Merge deterministic declarations across supported frameworks without inventing routes."""
    warnings = warnings if warnings is not None else []
    endpoints: list[SourceEndpoint] = []
    groups: dict[str, list[SourceFile]] = {}
    for source in files:
        groups.setdefault(source_service_folder(source.path), []).append(source)
    for group in groups.values():
        endpoints.extend(_python_endpoints(group, warnings))
        index = _SpringIndex()
        spring = []
        for source in group:
            suffix = PurePosixPath(source.path).suffix.lower()
            if suffix in {".java", ".kt"}:
                text = _java_text(source)
                index.classes.update(_java_classes(source, text, _without_annotations(text)))
                spring.append((source, text))
            elif suffix in {".js", ".mjs", ".cjs", ".ts"}:
                endpoints.extend(_express_endpoints(source))
        for _, text in spring:
            _spring_rules(index, text)
        for source, text in spring:
            if "Mapping" in text or "addHandler" in text or "ServerEndpoint" in text:
                endpoints.extend(_spring_endpoints(source, warnings, index))
    unique = {(item.file, item.line, item.method, item.path): item for item in endpoints}
    for item in unique.values():
        path = PurePosixPath(item.file.lower())
        if (
            set(path.parts) & {"test", "tests", "__tests__", "fixtures", "examples", "samples"}
            or path.name.startswith("test_")
            or ".test." in path.name
            or ".spec." in path.name
        ):
            item.warnings.append("此声明位于测试/示例源码，是否属于实际服务需核对入口注册。")
    return sorted(unique.values(), key=lambda item: (item.path, item.method, item.file, item.line))

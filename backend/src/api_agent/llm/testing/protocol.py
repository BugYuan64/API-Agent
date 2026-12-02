"""模型测试协议识别、URL 规范化、认证请求头与可测试 AsyncClient 工厂。

职责边界：
- 统一解析 OpenAI 兼容 / Anthropic / Gemini 协议与规范化 Base URL；
- 按协议构造最小 JSON 请求头，避免将密钥拼入查询串；
- 提供动态解析 ``api_agent.llm.testing.httpx`` 的 ``create_async_client``，
  确保既有测试对 ``api_agent.llm.testing.httpx.AsyncClient`` 的 monkeypatch 透明生效。
"""

import sys
from typing import Any
from urllib.parse import urlsplit

import httpx

from api_agent.llm.service import same_origin
from api_agent.llm.testing_schemas import ModelProtocol, ResolvedModelProtocol

__all__ = [
    "build_protocol_headers",
    "create_async_client",
    "detect_protocol",
    "normalize_base_url",
    "same_origin",
]


def create_async_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
    """创建 httpx.AsyncClient，动态读取门面包上的 httpx 引用以兼容测试 monkeypatch。"""
    pkg = sys.modules.get("api_agent.llm.testing")
    httpx_mod = getattr(pkg, "httpx", httpx) if pkg is not None else httpx
    return httpx_mod.AsyncClient(*args, **kwargs)


def detect_protocol(base_url: str, requested: ModelProtocol = "auto") -> ResolvedModelProtocol:
    """解析目标协议：显式指定优先，auto 时按主机与路径特征自动识别 Anthropic / Gemini / OpenAI。"""
    if requested != "auto":
        return requested
    parsed = urlsplit(base_url)
    host = (parsed.hostname or "").lower()
    path = parsed.path.lower().rstrip("/")
    if "anthropic.com" in host or path.endswith("/anthropic") or path.endswith("/messages"):
        return "anthropic"
    if (
        "generativelanguage.googleapis.com" in host
        or "/v1beta" in path
        or ":generatecontent" in path
        or ":streamgeneratecontent" in path
    ):
        return "gemini"
    return "openai"


def normalize_base_url(base_url: str | None) -> str | None:
    """规范化用户提交的 Base URL，支持裸域名自动补全协议并剥离常见接口子路径。"""
    if not base_url or not base_url.strip():
        return None
    cleaned = base_url.strip().rstrip("/")
    if len(cleaned) > 2000 or any(
        char.isspace() or ord(char) < 32 or ord(char) == 127 for char in cleaned
    ):
        return None
    if "://" not in cleaned:
        if "@" in cleaned or cleaned.startswith("/"):
            return None
        host_part = cleaned.split("/", 1)[0].lower()
        is_local = (
            host_part == "localhost"
            or host_part.startswith("localhost:")
            or host_part.startswith("127.")
            or host_part.startswith("[::1]")
        )
        if not is_local and "." not in host_part:
            return None
        cleaned = f"{'http' if is_local else 'https'}://{cleaned}"
    for suffix in (
        "/chat/completions",
        "/responses",
        "/models",
        "/embeddings",
        "/rerank",
        "/moderations",
        "/images/generations",
        "/audio/speech",
        "/audio/transcriptions",
        "/messages",
    ):
        if cleaned.endswith(suffix):
            cleaned = cleaned[: -len(suffix)].rstrip("/")
    try:
        parsed = urlsplit(cleaned)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or parsed.port == 0
        ):
            return None
    except ValueError:
        return None
    return cleaned


def build_protocol_headers(
    protocol: ResolvedModelProtocol,
    api_key: str | None,
) -> dict[str, str]:
    """按协议构造最小 JSON 请求头，避免把密钥拼进 URL 查询串。"""
    headers = {"Content-Type": "application/json"}
    key = api_key.strip() if api_key and api_key.strip() else ""
    if protocol == "anthropic":
        headers["anthropic-version"] = "2023-06-01"
        if key:
            headers["x-api-key"] = key
    elif protocol == "gemini":
        if key:
            headers["x-goog-api-key"] = key
    else:
        if key:
            headers["Authorization"] = f"Bearer {key}"
    return headers

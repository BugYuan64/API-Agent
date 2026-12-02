"""多协议模型列表发现（GET /models）与路径版本自动补全。"""

import time
from typing import Any
from urllib.parse import urlsplit

import httpx

from api_agent.llm.testing.profiles import build_initial_profile
from api_agent.llm.testing.protocol import (
    build_protocol_headers,
    create_async_client,
    detect_protocol,
)
from api_agent.llm.testing_schemas import ModelDiscoverResponse, ModelProfile, ModelProtocol

__all__ = ["discover_models"]


async def discover_models(
    base_url: str,
    api_key: str | None,
    *,
    protocol: ModelProtocol = "auto",
    timeout_seconds: float = 20.0,
    trust_env: bool = False,
) -> ModelDiscoverResponse:
    """按协议调用 GET /models 验证凭证与地址，缺版本前缀时自动尝试 /v1 或 /v1beta。"""
    started = time.monotonic()
    resolved_protocol = detect_protocol(base_url, protocol)
    candidates = [base_url]
    parsed_path = urlsplit(base_url).path.rstrip("/")
    if resolved_protocol == "gemini":
        if not parsed_path.endswith("/v1beta") and not parsed_path.endswith("/v1"):
            candidates.append(f"{base_url}/v1beta")
    else:
        if not parsed_path.endswith("/v1"):
            candidates.append(f"{base_url}/v1")

    headers = build_protocol_headers(resolved_protocol, api_key)
    resolved_url = base_url
    response: httpx.Response | None = None
    raw: Any = None
    json_error = False

    try:
        async with create_async_client(timeout=timeout_seconds, trust_env=trust_env) as client:
            for idx, candidate in enumerate(candidates):
                resolved_url = candidate
                response = await client.get(f"{candidate}/models", headers=headers)
                if response.status_code in {401, 403}:
                    break
                if response.status_code == 200:
                    try:
                        raw = response.json()
                        json_error = False
                        items_preview = (
                            raw.get("data") or raw.get("models") if isinstance(raw, dict) else raw
                        )
                        if isinstance(items_preview, list) or idx == len(candidates) - 1:
                            break
                    except (ValueError, RecursionError):
                        json_error = True
                        if idx == len(candidates) - 1:
                            break
                        continue
                if response.status_code != 404 or idx == len(candidates) - 1:
                    break
    except httpx.TimeoutException:
        elapsed = round((time.monotonic() - started) * 1000, 2)
        return ModelDiscoverResponse(
            ok=False,
            protocol=resolved_protocol,
            base_url=resolved_url,
            latency_ms=elapsed,
            message=f"拉取模型超时（>{timeout_seconds:g}s），请检查服务地址与网络连通性",
        )
    except (httpx.HTTPError, OSError):
        elapsed = round((time.monotonic() - started) * 1000, 2)
        return ModelDiscoverResponse(
            ok=False,
            protocol=resolved_protocol,
            base_url=resolved_url,
            latency_ms=elapsed,
            message="无法连接到指定的 Base URL，请确认地址正确且服务可达",
        )

    assert response is not None
    elapsed = round((time.monotonic() - started) * 1000, 2)
    if response.status_code in {401, 403}:
        return ModelDiscoverResponse(
            ok=False,
            protocol=resolved_protocol,
            base_url=resolved_url,
            http_status=response.status_code,
            latency_ms=elapsed,
            message=f"鉴权失败（HTTP {response.status_code}），请检查 API Key 是否有效",
        )
    if response.status_code != 200:
        return ModelDiscoverResponse(
            ok=False,
            protocol=resolved_protocol,
            base_url=resolved_url,
            http_status=response.status_code,
            latency_ms=elapsed,
            message=f"模型列表接口返回 HTTP {response.status_code}",
        )

    if json_error:
        return ModelDiscoverResponse(
            ok=False,
            protocol=resolved_protocol,
            base_url=resolved_url,
            http_status=response.status_code,
            latency_ms=elapsed,
            message="服务端返回内容不是合法 JSON",
        )

    items = raw.get("data") or raw.get("models") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return ModelDiscoverResponse(
            ok=False,
            protocol=resolved_protocol,
            base_url=resolved_url,
            http_status=response.status_code,
            latency_ms=elapsed,
            message="响应体缺少 data/models 模型数组结构",
        )

    deduped: dict[str, ModelProfile] = {}
    for entry in items:
        profile = build_initial_profile(entry, protocol=resolved_protocol)
        if profile and profile.id not in deduped:
            deduped[profile.id] = profile

    models = sorted(deduped.values(), key=lambda item: item.id.lower())
    return ModelDiscoverResponse(
        ok=True,
        protocol=resolved_protocol,
        base_url=resolved_url,
        http_status=response.status_code,
        latency_ms=elapsed,
        count=len(models),
        message=f"成功拉取 {len(models)} 个模型" if models else "接口连通，但未返回任何模型",
        models=models,
    )

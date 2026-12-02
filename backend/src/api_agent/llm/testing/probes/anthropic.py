"""Anthropic Messages API 能力探测实现（可用性、工具调用、视觉输入、流式 SSE、结构化输出）。

本模块仅接收调用方已创建的 httpx.AsyncClient，不自行创建客户端。
"""

import json
import time

import httpx

from api_agent.llm.testing.probes.common import (
    _MAX_SSE_BYTES,
    _MAX_SSE_LINES,
    ANTHROPIC_STRUCTURED_TOOL_SPEC,
    ANTHROPIC_TOOL_SPEC,
    TINY_PNG_BASE64,
)
from api_agent.llm.testing_schemas import CapabilityResult, ModalityItem

__all__ = [
    "probe_anthropic_availability",
    "probe_anthropic_streaming",
    "probe_anthropic_structured_output",
    "probe_anthropic_tool_calling",
    "probe_anthropic_vision",
]


async def probe_anthropic_availability(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
) -> tuple[CapabilityResult, list[ModalityItem]]:
    """探测 Anthropic POST /messages 基础可用性。"""
    started = time.monotonic()
    try:
        resp = await client.post(
            f"{base_url}/messages",
            headers=headers,
            json={
                "model": model_id,
                "max_tokens": 16,
                "messages": [{"role": "user", "content": "Reply with OK"}],
            },
        )
    except httpx.TimeoutException:
        return (
            CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=round((time.monotonic() - started) * 1000, 2),
                detail="Anthropic /messages 探测超时",
            ),
            [],
        )
    except (httpx.HTTPError, OSError):
        return (
            CapabilityResult(
                status="error",
                source="probed",
                latency_ms=round((time.monotonic() - started) * 1000, 2),
                detail="连接失败",
            ),
            [],
        )

    elapsed = round((time.monotonic() - started) * 1000, 2)
    if resp.status_code in {401, 403}:
        return (
            CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=elapsed,
                detail=f"鉴权失败（HTTP {resp.status_code}）",
            ),
            [],
        )
    if resp.status_code != 200:
        return (
            CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=elapsed,
                detail=f"Anthropic /messages 返回 HTTP {resp.status_code}",
            ),
            [],
        )
    try:
        body = resp.json()
        content = body.get("content") if isinstance(body, dict) else None
        if not isinstance(content, list) or not content:
            return (
                CapabilityResult(
                    status="unavailable",
                    source="probed",
                    latency_ms=elapsed,
                    detail="Anthropic 响应缺少 content 数组",
                ),
                [],
            )
        out_mods = [
            ModalityItem(
                modality="text", status="supported", source="probed", detail="实测支持文本回复"
            )
        ]
        if any(isinstance(block, dict) and block.get("type") == "thinking" for block in content):
            out_mods.append(
                ModalityItem(
                    modality="reasoning",
                    status="supported",
                    source="probed",
                    detail="实测返回 thinking 推理块",
                )
            )
        return (
            CapabilityResult(
                status="available",
                source="probed",
                latency_ms=elapsed,
                detail="Anthropic Messages 可用（/messages）",
            ),
            out_mods,
        )
    except (ValueError, TypeError, AttributeError):
        return (
            CapabilityResult(
                status="unavailable", source="probed", latency_ms=elapsed, detail="返回结构非法"
            ),
            [],
        )


async def probe_anthropic_tool_calling(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
) -> CapabilityResult:
    """探测 Anthropic Messages API 工具调用（tool_use）。"""
    started = time.monotonic()
    try:
        resp = await client.post(
            f"{base_url}/messages",
            headers=headers,
            json={
                "model": model_id,
                "max_tokens": 96,
                "messages": [
                    {
                        "role": "user",
                        "content": (
                            "You must call the probe_ping tool with echo='ok'. "
                            "Do not answer directly."
                        ),
                    }
                ],
                "tools": ANTHROPIC_TOOL_SPEC,
                "tool_choice": {"type": "auto"},
            },
        )
    except httpx.TimeoutException:
        return CapabilityResult(
            status="error",
            source="probed",
            latency_ms=round((time.monotonic() - started) * 1000, 2),
            detail="Anthropic 工具探测超时",
        )
    except (httpx.HTTPError, OSError):
        return CapabilityResult(
            status="error",
            source="probed",
            latency_ms=round((time.monotonic() - started) * 1000, 2),
            detail="连接失败",
        )

    elapsed = round((time.monotonic() - started) * 1000, 2)
    if resp.status_code in {400, 404, 422, 501}:
        return CapabilityResult(
            status="unsupported",
            source="probed",
            latency_ms=elapsed,
            detail=f"Anthropic 端点拒绝 tools 参数（HTTP {resp.status_code}）",
        )
    if resp.status_code != 200:
        return CapabilityResult(
            status="error", source="probed", latency_ms=elapsed, detail=f"HTTP {resp.status_code}"
        )
    try:
        content = resp.json().get("content") or []
        if isinstance(content, list) and any(
            isinstance(block, dict) and block.get("type") == "tool_use" for block in content
        ):
            return CapabilityResult(
                status="supported",
                source="probed",
                latency_ms=elapsed,
                detail="实测返回有效 tool_use（Anthropic）",
            )
        return CapabilityResult(
            status="partial",
            source="probed",
            latency_ms=elapsed,
            detail="接受 tools 参数但本次未触发 tool_use",
        )
    except (ValueError, TypeError, AttributeError):
        return CapabilityResult(
            status="error", source="probed", latency_ms=elapsed, detail="工具响应解析失败"
        )


async def probe_anthropic_vision(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
) -> ModalityItem:
    """用 1x1 PNG base64 块探测 Anthropic 视觉输入支持。"""
    try:
        resp = await client.post(
            f"{base_url}/messages",
            headers=headers,
            json={
                "model": model_id,
                "max_tokens": 16,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": "image/png",
                                    "data": TINY_PNG_BASE64,
                                },
                            },
                            {"type": "text", "text": "Reply OK if you received the image."},
                        ],
                    }
                ],
            },
        )
    except (httpx.HTTPError, OSError):
        return ModalityItem(
            modality="image", status="error", source="probed", detail="图像输入探测请求失败"
        )
    if resp.status_code == 200:
        return ModalityItem(
            modality="image",
            status="supported",
            source="probed",
            detail="实测接受 base64 image 输入（Anthropic）",
        )
    if resp.status_code in {400, 415, 422}:
        return ModalityItem(
            modality="image",
            status="unsupported",
            source="probed",
            detail=f"服务端拒绝图像输入（HTTP {resp.status_code}）",
        )
    return ModalityItem(
        modality="image", status="unknown", source="probed", detail=f"HTTP {resp.status_code}"
    )


async def probe_anthropic_streaming(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
) -> CapabilityResult:
    """探测 Anthropic /messages SSE 流式输出与首字延迟 TTFT。"""
    started = time.monotonic()
    try:
        async with client.stream(
            "POST",
            f"{base_url}/messages",
            headers={**headers, "Accept": "text/event-stream"},
            json={
                "model": model_id,
                "max_tokens": 16,
                "messages": [{"role": "user", "content": "Reply with OK"}],
                "stream": True,
            },
        ) as resp:
            if resp.status_code != 200:
                await resp.aread()
                elapsed = round((time.monotonic() - started) * 1000, 2)
                status = "unsupported" if resp.status_code in {400, 404, 422, 501} else "error"
                return CapabilityResult(
                    status=status,
                    source="probed",
                    latency_ms=elapsed,
                    detail=f"Anthropic 流式返回 HTTP {resp.status_code}",
                )
            ttft_ms: float | None = None
            chunks = 0
            total_bytes = 0
            lines_read = 0
            async for line in resp.aiter_lines():
                lines_read += 1
                total_bytes += len(line.encode("utf-8", errors="ignore"))
                if lines_read > _MAX_SSE_LINES or total_bytes > _MAX_SSE_BYTES:
                    break
                if not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if not data_str:
                    continue
                chunks += 1
                if ttft_ms is None:
                    try:
                        event = json.loads(data_str)
                        if isinstance(event, dict) and event.get("type") == "content_block_delta":
                            ttft_ms = round((time.monotonic() - started) * 1000, 2)
                    except (ValueError, TypeError):
                        pass
            elapsed = round((time.monotonic() - started) * 1000, 2)
            if chunks == 0:
                return CapabilityResult(
                    status="partial",
                    source="probed",
                    latency_ms=elapsed,
                    detail="Anthropic SSE 未收到有效分片",
                )
            effective_ttft = ttft_ms if ttft_ms is not None else elapsed
            return CapabilityResult(
                status="supported",
                source="probed",
                latency_ms=elapsed,
                ttft_ms=effective_ttft,
                detail=f"Anthropic SSE 可用（首字 {effective_ttft:.0f}ms，收到 {chunks} 块）",
            )
    except httpx.TimeoutException:
        return CapabilityResult(
            status="error",
            source="probed",
            latency_ms=round((time.monotonic() - started) * 1000, 2),
            detail="Anthropic 流式探测超时",
        )
    except (httpx.HTTPError, OSError):
        return CapabilityResult(
            status="error",
            source="probed",
            latency_ms=round((time.monotonic() - started) * 1000, 2),
            detail="连接失败",
        )


async def probe_anthropic_structured_output(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
) -> tuple[CapabilityResult, ModalityItem | None]:
    """通过强制工具 Schema 探测 Anthropic 结构化 JSON 输出能力。"""
    started = time.monotonic()
    try:
        resp = await client.post(
            f"{base_url}/messages",
            headers=headers,
            json={
                "model": model_id,
                "max_tokens": 96,
                "messages": [{"role": "user", "content": "Emit status='ok'."}],
                "tools": ANTHROPIC_STRUCTURED_TOOL_SPEC,
                "tool_choice": {"type": "tool", "name": "emit_probe"},
            },
        )
    except httpx.TimeoutException:
        return (
            CapabilityResult(
                status="error",
                source="probed",
                latency_ms=round((time.monotonic() - started) * 1000, 2),
                detail="Anthropic 结构化输出探测超时",
            ),
            None,
        )
    except (httpx.HTTPError, OSError):
        return (
            CapabilityResult(
                status="error",
                source="probed",
                latency_ms=round((time.monotonic() - started) * 1000, 2),
                detail="连接失败",
            ),
            None,
        )

    elapsed = round((time.monotonic() - started) * 1000, 2)
    if resp.status_code in {400, 404, 422, 501}:
        return (
            CapabilityResult(
                status="unsupported",
                source="probed",
                latency_ms=elapsed,
                detail=f"Anthropic 端点拒绝强制 Schema 工具（HTTP {resp.status_code}）",
            ),
            None,
        )
    if resp.status_code != 200:
        return (
            CapabilityResult(
                status="error",
                source="probed",
                latency_ms=elapsed,
                detail=f"HTTP {resp.status_code}",
            ),
            None,
        )
    try:
        content = resp.json().get("content") or []
        for block in content:
            if (
                isinstance(block, dict)
                and block.get("type") == "tool_use"
                and isinstance(block.get("input"), dict)
                and isinstance(block["input"].get("status"), str)
            ):
                return (
                    CapabilityResult(
                        status="supported",
                        source="probed",
                        latency_ms=elapsed,
                        detail="实测支持工具 Schema 约束 JSON 输出（Anthropic）",
                    ),
                    ModalityItem(
                        modality="json",
                        status="supported",
                        source="probed",
                        detail="实测支持结构化 JSON 输出（Anthropic）",
                    ),
                )
        return (
            CapabilityResult(
                status="partial",
                source="probed",
                latency_ms=elapsed,
                detail="端点接受 Schema 工具但未返回匹配对象",
            ),
            None,
        )
    except (ValueError, TypeError, AttributeError):
        return (
            CapabilityResult(
                status="error", source="probed", latency_ms=elapsed, detail="响应解析失败"
            ),
            None,
        )

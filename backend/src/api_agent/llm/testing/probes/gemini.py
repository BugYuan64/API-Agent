"""Gemini generateContent / embedContent API 能力探测实现。

本模块仅接收调用方已创建的 httpx.AsyncClient，不自行创建客户端。
"""

import json
import time
from urllib.parse import quote

import httpx

from api_agent.llm.testing.probes.common import (
    _MAX_SSE_BYTES,
    _MAX_SSE_LINES,
    GEMINI_RESPONSE_SCHEMA,
    GEMINI_TOOL_SPEC,
    TINY_PNG_BASE64,
    extract_json_object,
)
from api_agent.llm.testing_schemas import CapabilityResult, ModalityItem, ModelCategory

__all__ = [
    "gemini_model_url",
    "probe_gemini_availability",
    "probe_gemini_streaming",
    "probe_gemini_structured_output",
    "probe_gemini_tool_calling",
    "probe_gemini_vision",
]


def gemini_model_url(base_url: str, model_id: str, action: str) -> str:
    """构造 Gemini 模型动作 URL（自动兼容是否带 models/ 前缀）。"""
    clean_id = model_id.removeprefix("models/")
    encoded_id = quote(clean_id, safe="")
    return f"{base_url}/models/{encoded_id}:{action}"


async def probe_gemini_availability(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
    category: ModelCategory,
) -> tuple[CapabilityResult, list[ModalityItem]]:
    """探测 Gemini :generateContent 或 :embedContent 基础可用性。"""
    started = time.monotonic()
    if category == "embedding":
        try:
            resp = await client.post(
                gemini_model_url(base_url, model_id, "embedContent"),
                headers=headers,
                json={"content": {"parts": [{"text": "ping"}]}},
            )
        except httpx.TimeoutException:
            return (
                CapabilityResult(
                    status="unavailable",
                    source="probed",
                    latency_ms=round((time.monotonic() - started) * 1000, 2),
                    detail="Gemini embedContent 探测超时",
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
        if resp.status_code == 200:
            try:
                body = resp.json()
                values = (
                    (body.get("embedding") or {}).get("values") if isinstance(body, dict) else None
                )
                if isinstance(values, list) and values:
                    return (
                        CapabilityResult(
                            status="available",
                            source="probed",
                            latency_ms=elapsed,
                            detail="Gemini embedContent 可用",
                        ),
                        [
                            ModalityItem(
                                modality="embedding",
                                status="supported",
                                source="probed",
                                detail="实测返回向量响应（Gemini）",
                            )
                        ],
                    )
            except (ValueError, TypeError, AttributeError):
                pass
        return (
            CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=elapsed,
                detail=f"Gemini embedContent 返回 HTTP {resp.status_code}",
            ),
            [],
        )

    try:
        resp = await client.post(
            gemini_model_url(base_url, model_id, "generateContent"),
            headers=headers,
            json={
                "contents": [{"role": "user", "parts": [{"text": "Reply with OK"}]}],
                "generationConfig": {"maxOutputTokens": 16, "temperature": 0},
            },
        )
    except httpx.TimeoutException:
        return (
            CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=round((time.monotonic() - started) * 1000, 2),
                detail="Gemini generateContent 探测超时",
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
                detail=f"Gemini generateContent 返回 HTTP {resp.status_code}",
            ),
            [],
        )
    try:
        body = resp.json()
        candidates = body.get("candidates") if isinstance(body, dict) else None
        if not isinstance(candidates, list) or not candidates:
            return (
                CapabilityResult(
                    status="unavailable",
                    source="probed",
                    latency_ms=elapsed,
                    detail="Gemini 响应缺少 candidates",
                ),
                [],
            )
        parts = ((candidates[0] or {}).get("content") or {}).get("parts") or []
        out_mods = [
            ModalityItem(
                modality="text", status="supported", source="probed", detail="实测支持文本回复"
            )
        ]
        if any(isinstance(part, dict) and part.get("thought") for part in parts):
            out_mods.append(
                ModalityItem(
                    modality="reasoning",
                    status="supported",
                    source="probed",
                    detail="实测返回 thought 推理片段（Gemini）",
                )
            )
        return (
            CapabilityResult(
                status="available",
                source="probed",
                latency_ms=elapsed,
                detail="Gemini generateContent 可用",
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


async def probe_gemini_tool_calling(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
    category: ModelCategory,
) -> CapabilityResult:
    """探测 Gemini functionDeclarations 函数调用支持。"""
    if category not in {"chat", "reasoning", "unknown"}:
        return CapabilityResult(
            status="unsupported", source="inferred", detail="非对话模型不适用 Function Calling"
        )
    started = time.monotonic()
    try:
        resp = await client.post(
            gemini_model_url(base_url, model_id, "generateContent"),
            headers=headers,
            json={
                "contents": [
                    {
                        "role": "user",
                        "parts": [
                            {
                                "text": (
                                    "You must call the probe_ping tool with echo='ok'. "
                                    "Do not answer directly."
                                )
                            }
                        ],
                    }
                ],
                "tools": GEMINI_TOOL_SPEC,
                "generationConfig": {"maxOutputTokens": 64, "temperature": 0},
            },
        )
    except httpx.TimeoutException:
        return CapabilityResult(
            status="error",
            source="probed",
            latency_ms=round((time.monotonic() - started) * 1000, 2),
            detail="Gemini 工具探测超时",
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
            detail=f"Gemini 端点拒绝 tools 参数（HTTP {resp.status_code}）",
        )
    if resp.status_code != 200:
        return CapabilityResult(
            status="error", source="probed", latency_ms=elapsed, detail=f"HTTP {resp.status_code}"
        )
    try:
        candidates = resp.json().get("candidates") or []
        parts = (
            ((candidates[0] or {}).get("content") or {}).get("parts") or [] if candidates else []
        )
        if any(isinstance(part, dict) and part.get("functionCall") for part in parts):
            return CapabilityResult(
                status="supported",
                source="probed",
                latency_ms=elapsed,
                detail="实测返回有效 functionCall（Gemini）",
            )
        return CapabilityResult(
            status="partial",
            source="probed",
            latency_ms=elapsed,
            detail="接受 tools 参数但本次未触发 functionCall",
        )
    except (ValueError, TypeError, AttributeError):
        return CapabilityResult(
            status="error", source="probed", latency_ms=elapsed, detail="工具响应解析失败"
        )


async def probe_gemini_vision(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
    category: ModelCategory,
) -> ModalityItem:
    """用 1x1 PNG inlineData 探测 Gemini 图像输入能力。"""
    if category not in {"chat", "reasoning", "unknown"}:
        return ModalityItem(
            modality="image", status="unsupported", source="inferred", detail="非对话模型"
        )
    try:
        resp = await client.post(
            gemini_model_url(base_url, model_id, "generateContent"),
            headers=headers,
            json={
                "contents": [
                    {
                        "role": "user",
                        "parts": [
                            {"text": "Reply OK if you received the image."},
                            {
                                "inlineData": {
                                    "mimeType": "image/png",
                                    "data": TINY_PNG_BASE64,
                                }
                            },
                        ],
                    }
                ],
                "generationConfig": {"maxOutputTokens": 16, "temperature": 0},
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
            detail="实测接受 inlineData 图像输入（Gemini）",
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


async def probe_gemini_streaming(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
    category: ModelCategory,
) -> CapabilityResult:
    """探测 Gemini :streamGenerateContent?alt=sse 流式输出与首字延迟 TTFT。"""
    if category not in {"chat", "reasoning", "unknown"}:
        return CapabilityResult(
            status="unsupported", source="inferred", detail="非对话模型不适用流式文本探测"
        )
    started = time.monotonic()
    try:
        async with client.stream(
            "POST",
            f"{gemini_model_url(base_url, model_id, 'streamGenerateContent')}?alt=sse",
            headers={**headers, "Accept": "text/event-stream"},
            json={
                "contents": [{"role": "user", "parts": [{"text": "Reply with OK"}]}],
                "generationConfig": {"maxOutputTokens": 16, "temperature": 0},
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
                    detail=f"Gemini 流式返回 HTTP {resp.status_code}",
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
                        candidates = event.get("candidates") if isinstance(event, dict) else None
                        if isinstance(candidates, list) and candidates:
                            ttft_ms = round((time.monotonic() - started) * 1000, 2)
                    except (ValueError, TypeError):
                        pass
            elapsed = round((time.monotonic() - started) * 1000, 2)
            if chunks == 0:
                return CapabilityResult(
                    status="partial",
                    source="probed",
                    latency_ms=elapsed,
                    detail="Gemini SSE 未收到有效分片",
                )
            effective_ttft = ttft_ms if ttft_ms is not None else elapsed
            return CapabilityResult(
                status="supported",
                source="probed",
                latency_ms=elapsed,
                ttft_ms=effective_ttft,
                detail=f"Gemini SSE 可用（首字 {effective_ttft:.0f}ms，收到 {chunks} 块）",
            )
    except httpx.TimeoutException:
        return CapabilityResult(
            status="error",
            source="probed",
            latency_ms=round((time.monotonic() - started) * 1000, 2),
            detail="Gemini 流式探测超时",
        )
    except (httpx.HTTPError, OSError):
        return CapabilityResult(
            status="error",
            source="probed",
            latency_ms=round((time.monotonic() - started) * 1000, 2),
            detail="连接失败",
        )


async def probe_gemini_structured_output(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
    category: ModelCategory,
) -> tuple[CapabilityResult, ModalityItem | None]:
    """探测 Gemini responseMimeType + responseSchema 结构化输出。"""
    if category not in {"chat", "reasoning", "unknown"}:
        return (
            CapabilityResult(
                status="unsupported", source="inferred", detail="非对话模型不适用结构化输出探测"
            ),
            None,
        )
    started = time.monotonic()
    url = gemini_model_url(base_url, model_id, "generateContent")
    try:
        resp = await client.post(
            url,
            headers=headers,
            json={
                "contents": [{"role": "user", "parts": [{"text": 'Return JSON {"status":"ok"}.'}]}],
                "generationConfig": {
                    "responseMimeType": "application/json",
                    "responseSchema": GEMINI_RESPONSE_SCHEMA,
                    "maxOutputTokens": 64,
                    "temperature": 0,
                },
            },
        )
    except httpx.TimeoutException:
        return (
            CapabilityResult(
                status="error",
                source="probed",
                latency_ms=round((time.monotonic() - started) * 1000, 2),
                detail="Gemini 结构化输出探测超时",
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
    if resp.status_code == 200:
        try:
            candidates = resp.json().get("candidates") or []
            parts = (
                ((candidates[0] or {}).get("content") or {}).get("parts") or []
                if candidates
                else []
            )
            text = "".join(
                part.get("text", "")
                for part in parts
                if isinstance(part, dict) and part.get("text")
            )
            parsed = extract_json_object(text)
            if parsed is not None and isinstance(parsed.get("status"), str):
                return (
                    CapabilityResult(
                        status="supported",
                        source="probed",
                        latency_ms=elapsed,
                        detail="实测支持 responseSchema 严格 JSON 输出（Gemini）",
                    ),
                    ModalityItem(
                        modality="json",
                        status="supported",
                        source="probed",
                        detail="实测支持 responseSchema 结构化输出（Gemini）",
                    ),
                )
            return (
                CapabilityResult(
                    status="partial",
                    source="probed",
                    latency_ms=elapsed,
                    detail="接受 responseSchema 但输出未严格匹配",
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

    if resp.status_code not in {400, 404, 422, 501}:
        return (
            CapabilityResult(
                status="error",
                source="probed",
                latency_ms=elapsed,
                detail=f"HTTP {resp.status_code}",
            ),
            None,
        )

    # 回退仅验证 responseMimeType: application/json
    fb_started = time.monotonic()
    try:
        fb_resp = await client.post(
            url,
            headers=headers,
            json={
                "contents": [{"role": "user", "parts": [{"text": 'Return JSON {"status":"ok"}.'}]}],
                "generationConfig": {
                    "responseMimeType": "application/json",
                    "maxOutputTokens": 64,
                    "temperature": 0,
                },
            },
        )
    except (httpx.HTTPError, OSError):
        return (
            CapabilityResult(
                status="unsupported",
                source="probed",
                latency_ms=elapsed,
                detail=f"Gemini 拒绝 responseSchema（HTTP {resp.status_code}）",
            ),
            None,
        )

    fb_elapsed = round((time.monotonic() - fb_started) * 1000, 2)
    if fb_resp.status_code == 200:
        try:
            candidates = fb_resp.json().get("candidates") or []
            parts = (
                ((candidates[0] or {}).get("content") or {}).get("parts") or []
                if candidates
                else []
            )
            text = "".join(
                part.get("text", "")
                for part in parts
                if isinstance(part, dict) and part.get("text")
            )
            if extract_json_object(text) is not None:
                return (
                    CapabilityResult(
                        status="partial",
                        source="probed",
                        latency_ms=fb_elapsed,
                        detail="不支持 responseSchema，实测支持 JSON MIME 输出（Gemini）",
                    ),
                    ModalityItem(
                        modality="json",
                        status="supported",
                        source="probed",
                        detail="实测支持 JSON MIME 输出（Gemini）",
                    ),
                )
        except (ValueError, TypeError, AttributeError):
            pass

    return (
        CapabilityResult(
            status="unsupported",
            source="probed",
            latency_ms=fb_elapsed,
            detail=f"Gemini 不支持结构化输出（HTTP {fb_resp.status_code}）",
        ),
        None,
    )

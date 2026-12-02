"""OpenAI Chat Completions 与 Responses API 能力探测实现。

覆盖基础可用性、工具调用、视觉输入、SSE 流式（含 TTFT）与结构化输出，
并在站点禁用 ``/chat/completions`` 时自动回退 ``/responses``。
"""

import json
import time

import httpx

from api_agent.llm.testing.probes.common import (
    _MAX_SSE_BYTES,
    _MAX_SSE_LINES,
    PROBE_JSON_SCHEMA,
    PROBE_RESPONSES_TOOL_SPEC,
    PROBE_TOOL_SPEC,
    TINY_PNG_DATA_URI,
    extract_error_detail,
    extract_json_object,
    should_fallback_responses,
)
from api_agent.llm.testing_schemas import CapabilityResult, ModalityItem, ModelCategory

__all__ = [
    "probe_openai_availability",
    "probe_openai_availability_responses",
    "probe_openai_streaming",
    "probe_openai_streaming_responses",
    "probe_openai_structured_output",
    "probe_openai_structured_output_responses",
    "probe_openai_tool_calling",
    "probe_openai_tool_calling_responses",
    "probe_openai_vision",
    "probe_openai_vision_responses",
]


async def probe_openai_availability(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
    category: ModelCategory,
) -> tuple[CapabilityResult, list[ModalityItem], list[ModalityItem]]:
    """探测 OpenAI /chat/completions 可用性，超时回退 SSE 流式，禁用时回退 /responses。"""
    started = time.monotonic()
    try:
        resp = await client.post(
            f"{base_url}/chat/completions",
            headers=headers,
            json={
                "model": model_id,
                "messages": [{"role": "user", "content": "Reply with OK"}],
                "max_tokens": 64,
                "stream": False,
            },
        )
    except httpx.TimeoutException:
        # 推理或封装上下文较重的模型非流式容易超时，自动回退流式首包验证可用性。
        stream_cap = await probe_openai_streaming(client, base_url, headers, model_id, category)
        if stream_cap.status == "supported":
            ttft_hint = (
                f"；首字 {stream_cap.ttft_ms:.0f}ms" if stream_cap.ttft_ms is not None else ""
            )
            return (
                CapabilityResult(
                    status="available",
                    source="probed",
                    latency_ms=stream_cap.latency_ms,
                    ttft_ms=stream_cap.ttft_ms,
                    detail=f"流式对话可用（非流式探测超时，已通过 SSE 验证{ttft_hint}）",
                ),
                [
                    ModalityItem(
                        modality="text",
                        status="supported",
                        source="probed",
                        detail="实测支持文本输入",
                    )
                ],
                [
                    ModalityItem(
                        modality="text",
                        status="supported",
                        source="probed",
                        detail="实测支持流式文本回复",
                    )
                ],
            )
        return (
            CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=round((time.monotonic() - started) * 1000, 2),
                detail="对话探测超时（非流式与流式回退均未在超时内返回）",
            ),
            [],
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
            [],
        )

    elapsed = round((time.monotonic() - started) * 1000, 2)
    if should_fallback_responses(resp):
        avail, outputs = await probe_openai_availability_responses(
            client, base_url, headers, model_id
        )
        inputs = (
            [
                ModalityItem(
                    modality="text", status="supported", source="probed", detail="实测支持文本输入"
                )
            ]
            if avail.status == "available"
            else []
        )
        return avail, inputs, outputs
    if resp.status_code in {401, 403}:
        err_hint = extract_error_detail(resp)
        detail = f"鉴权失败（HTTP {resp.status_code}）"
        if err_hint:
            detail = f"{detail} · {err_hint}"
        return (
            CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=elapsed,
                detail=detail,
            ),
            [],
            [],
        )
    if resp.status_code != 200:
        err_hint = extract_error_detail(resp)
        detail = f"HTTP {resp.status_code}"
        if err_hint:
            detail = f"{detail} · {err_hint}"
        return (
            CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=elapsed,
                detail=detail,
            ),
            [],
            [],
        )

    try:
        body = resp.json()
        choices = body.get("choices")
        if not isinstance(choices, list) or not choices:
            return (
                CapabilityResult(
                    status="unavailable",
                    source="probed",
                    latency_ms=elapsed,
                    detail="响应缺少 choices",
                ),
                [],
                [],
            )
        msg = choices[0].get("message") or {}
        out_mods = [
            ModalityItem(
                modality="text", status="supported", source="probed", detail="实测支持文本回复"
            )
        ]
        if msg.get("reasoning_content") or msg.get("reasoning"):
            out_mods.append(
                ModalityItem(
                    modality="reasoning",
                    status="supported",
                    source="probed",
                    detail="实测返回 reasoning 字段",
                )
            )
        return (
            CapabilityResult(
                status="available",
                source="probed",
                latency_ms=elapsed,
                detail="Chat Completions 可用",
            ),
            [
                ModalityItem(
                    modality="text", status="supported", source="probed", detail="实测支持文本输入"
                )
            ],
            out_mods,
        )
    except (ValueError, TypeError, AttributeError):
        return (
            CapabilityResult(
                status="unavailable", source="probed", latency_ms=elapsed, detail="返回结构非法"
            ),
            [],
            [],
        )


async def probe_openai_availability_responses(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
) -> tuple[CapabilityResult, list[ModalityItem]]:
    """当站点停用 /chat/completions 时，自动回退至 OpenAI Responses API（/responses）。"""
    started = time.monotonic()
    try:
        resp = await client.post(
            f"{base_url}/responses",
            headers=headers,
            json={"model": model_id, "input": "Reply with OK", "max_output_tokens": 64},
        )
    except httpx.TimeoutException:
        return CapabilityResult(
            status="unavailable",
            source="probed",
            latency_ms=round((time.monotonic() - started) * 1000, 2),
            detail="Responses API 探测超时",
        ), []
    except (httpx.HTTPError, OSError):
        return CapabilityResult(
            status="error",
            source="probed",
            latency_ms=round((time.monotonic() - started) * 1000, 2),
            detail="连接失败",
        ), []

    elapsed = round((time.monotonic() - started) * 1000, 2)
    if resp.status_code != 200:
        err_hint = extract_error_detail(resp)
        detail = f"Responses API 返回 HTTP {resp.status_code}"
        if err_hint:
            detail = f"{detail} · {err_hint}"
        return CapabilityResult(
            status="unavailable",
            source="probed",
            latency_ms=elapsed,
            detail=detail,
        ), []

    try:
        body = resp.json()
        output = body.get("output")
        has_content = isinstance(output, list) and len(output) > 0 or bool(body.get("output_text"))
        if not has_content:
            return CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=elapsed,
                detail="Responses API 响应缺少 output",
            ), []
        out_mods = [
            ModalityItem(
                modality="text", status="supported", source="probed", detail="实测支持文本回复"
            )
        ]
        if isinstance(output, list) and any(
            isinstance(item, dict) and item.get("type") == "reasoning" for item in output
        ):
            out_mods.append(
                ModalityItem(
                    modality="reasoning",
                    status="supported",
                    source="probed",
                    detail="实测返回 reasoning 节点（Responses API）",
                )
            )
        return CapabilityResult(
            status="available",
            source="probed",
            latency_ms=elapsed,
            detail="Responses API 可用（/responses）",
        ), out_mods
    except (ValueError, TypeError, AttributeError):
        return CapabilityResult(
            status="unavailable", source="probed", latency_ms=elapsed, detail="返回结构非法"
        ), []


async def probe_openai_tool_calling(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
) -> CapabilityResult:
    """通过 OpenAI /chat/completions 探测函数工具调用能力，禁用时回退 /responses。"""
    started = time.monotonic()
    try:
        resp = await client.post(
            f"{base_url}/chat/completions",
            headers=headers,
            json={
                "model": model_id,
                "messages": [
                    {
                        "role": "user",
                        "content": (
                            "You must call the probe_ping tool with echo='ok'. "
                            "Do not answer directly."
                        ),
                    }
                ],
                "tools": PROBE_TOOL_SPEC,
                "tool_choice": "auto",
                "max_tokens": 64,
                "stream": False,
            },
        )
    except httpx.TimeoutException:
        return CapabilityResult(
            status="error",
            source="probed",
            latency_ms=round((time.monotonic() - started) * 1000, 2),
            detail="工具探测超时",
        )
    except (httpx.HTTPError, OSError):
        return CapabilityResult(
            status="error",
            source="probed",
            latency_ms=round((time.monotonic() - started) * 1000, 2),
            detail="连接失败",
        )

    elapsed = round((time.monotonic() - started) * 1000, 2)
    if should_fallback_responses(resp):
        return await probe_openai_tool_calling_responses(client, base_url, headers, model_id)
    if resp.status_code in {400, 404, 422, 501}:
        err_hint = extract_error_detail(resp)
        detail = f"服务端拒绝 tools 参数（HTTP {resp.status_code}）"
        if err_hint:
            detail = f"{detail} · {err_hint}"
        return CapabilityResult(
            status="unsupported",
            source="probed",
            latency_ms=elapsed,
            detail=detail,
        )
    if resp.status_code != 200:
        err_hint = extract_error_detail(resp)
        detail = f"HTTP {resp.status_code}"
        if err_hint:
            detail = f"{detail} · {err_hint}"
        return CapabilityResult(status="error", source="probed", latency_ms=elapsed, detail=detail)

    try:
        body = resp.json()
        choices = body.get("choices") or []
        msg = choices[0].get("message") if choices else {}
        calls = msg.get("tool_calls") if isinstance(msg, dict) else None
        if isinstance(calls, list) and len(calls) > 0:
            return CapabilityResult(
                status="supported",
                source="probed",
                latency_ms=elapsed,
                detail="实测返回有效 tool_calls",
            )
        return CapabilityResult(
            status="partial",
            source="probed",
            latency_ms=elapsed,
            detail="接受 tools 参数但本次未触发 tool_calls",
        )
    except (ValueError, TypeError, IndexError, AttributeError):
        return CapabilityResult(
            status="error", source="probed", latency_ms=elapsed, detail="工具响应解析失败"
        )


async def probe_openai_tool_calling_responses(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
) -> CapabilityResult:
    """通过 OpenAI Responses API（/responses）探测函数工具调用能力。"""
    started = time.monotonic()
    try:
        resp = await client.post(
            f"{base_url}/responses",
            headers=headers,
            json={
                "model": model_id,
                "input": (
                    "You must call the probe_ping tool with echo='ok'. Do not answer directly."
                ),
                "tools": PROBE_RESPONSES_TOOL_SPEC,
                "tool_choice": "auto",
                "max_output_tokens": 64,
            },
        )
    except httpx.TimeoutException:
        return CapabilityResult(
            status="error",
            source="probed",
            latency_ms=round((time.monotonic() - started) * 1000, 2),
            detail="Responses 工具探测超时",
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
            detail=f"Responses 端点拒绝 tools 参数（HTTP {resp.status_code}）",
        )
    if resp.status_code != 200:
        return CapabilityResult(
            status="error", source="probed", latency_ms=elapsed, detail=f"HTTP {resp.status_code}"
        )

    try:
        body = resp.json()
        output = body.get("output") or []
        if isinstance(output, list) and any(
            isinstance(item, dict) and item.get("type") == "function_call" for item in output
        ):
            return CapabilityResult(
                status="supported",
                source="probed",
                latency_ms=elapsed,
                detail="实测返回有效 function_call（/responses）",
            )
        return CapabilityResult(
            status="partial",
            source="probed",
            latency_ms=elapsed,
            detail="Responses 端点接受 tools 但本次未触发调用",
        )
    except (ValueError, TypeError, AttributeError):
        return CapabilityResult(
            status="error", source="probed", latency_ms=elapsed, detail="工具响应解析失败"
        )


async def probe_openai_vision(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
) -> ModalityItem:
    """用 1x1 透明 PNG 测试 OpenAI 端点是否接受图像多模态输入，禁用时回退 /responses。"""
    try:
        resp = await client.post(
            f"{base_url}/chat/completions",
            headers=headers,
            json={
                "model": model_id,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "Reply OK if you received the image."},
                            {"type": "image_url", "image_url": {"url": TINY_PNG_DATA_URI}},
                        ],
                    }
                ],
                "max_tokens": 32,
                "stream": False,
            },
        )
    except (httpx.HTTPError, OSError):
        return ModalityItem(
            modality="image", status="error", source="probed", detail="图像输入探测请求失败"
        )

    if should_fallback_responses(resp):
        return await probe_openai_vision_responses(client, base_url, headers, model_id)
    if resp.status_code == 200:
        return ModalityItem(
            modality="image", status="supported", source="probed", detail="实测接受 image_url 输入"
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


async def probe_openai_vision_responses(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
) -> ModalityItem:
    """通过 OpenAI Responses API（/responses）探测 input_image 多模态输入。"""
    try:
        resp = await client.post(
            f"{base_url}/responses",
            headers=headers,
            json={
                "model": model_id,
                "input": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "input_text", "text": "Reply OK if you received the image."},
                            {"type": "input_image", "image_url": TINY_PNG_DATA_URI},
                        ],
                    }
                ],
                "max_output_tokens": 16,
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
            detail="实测接受 input_image 输入（/responses）",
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


async def probe_openai_streaming(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
    category: ModelCategory,
) -> CapabilityResult:
    """探测 OpenAI /chat/completions 流式 SSE（含首字延迟 TTFT），自动回退 /responses。"""
    if category not in {"chat", "reasoning", "unknown"}:
        return CapabilityResult(
            status="unsupported", source="inferred", detail="非对话模型不适用流式文本探测"
        )
    started = time.monotonic()
    fallback_needed = False
    try:
        async with client.stream(
            "POST",
            f"{base_url}/chat/completions",
            headers={**headers, "Accept": "text/event-stream"},
            json={
                "model": model_id,
                "messages": [{"role": "user", "content": "Reply with OK"}],
                "max_tokens": 64,
                "stream": True,
            },
        ) as resp:
            if resp.status_code != 200:
                await resp.aread()
                if should_fallback_responses(resp):
                    fallback_needed = True
                else:
                    elapsed = round((time.monotonic() - started) * 1000, 2)
                    status = "unsupported" if resp.status_code in {400, 404, 422, 501} else "error"
                    err_hint = extract_error_detail(resp)
                    detail = f"流式端点返回 HTTP {resp.status_code}"
                    if err_hint:
                        detail = f"{detail} · {err_hint}"
                    return CapabilityResult(
                        status=status,
                        source="probed",
                        latency_ms=elapsed,
                        detail=detail,
                    )
            else:
                content_type = (resp.headers.get("content-type") or "").lower()
                if "application/json" in content_type and "text/event-stream" not in content_type:
                    await resp.aread()
                    elapsed = round((time.monotonic() - started) * 1000, 2)
                    return CapabilityResult(
                        status="partial",
                        source="probed",
                        latency_ms=elapsed,
                        detail="服务端返回普通 JSON 而非 SSE 事件流",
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
                    if data_str == "[DONE]":
                        break
                    chunks += 1
                    if ttft_ms is None:
                        try:
                            event = json.loads(data_str)
                            choices = event.get("choices") if isinstance(event, dict) else None
                            delta = (
                                choices[0].get("delta")
                                if isinstance(choices, list)
                                and choices
                                and isinstance(choices[0], dict)
                                else None
                            )
                            if isinstance(delta, dict) and (
                                delta.get("content")
                                or delta.get("reasoning_content")
                                or delta.get("reasoning")
                            ):
                                ttft_ms = round((time.monotonic() - started) * 1000, 2)
                        except (ValueError, TypeError, AttributeError):
                            pass
                elapsed = round((time.monotonic() - started) * 1000, 2)
                if chunks == 0:
                    return CapabilityResult(
                        status="partial",
                        source="probed",
                        latency_ms=elapsed,
                        detail="SSE 连接已建立但未收到有效数据分片",
                    )
                effective_ttft = ttft_ms if ttft_ms is not None else elapsed
                return CapabilityResult(
                    status="supported",
                    source="probed",
                    latency_ms=elapsed,
                    ttft_ms=effective_ttft,
                    detail=f"SSE 流式可用（首字 {effective_ttft:.0f}ms，收到 {chunks} 块）",
                )
    except httpx.TimeoutException:
        return CapabilityResult(
            status="error",
            source="probed",
            latency_ms=round((time.monotonic() - started) * 1000, 2),
            detail="流式探测超时",
        )
    except (httpx.HTTPError, OSError):
        return CapabilityResult(
            status="error",
            source="probed",
            latency_ms=round((time.monotonic() - started) * 1000, 2),
            detail="连接失败",
        )

    if fallback_needed:
        return await probe_openai_streaming_responses(client, base_url, headers, model_id)
    return CapabilityResult(status="error", source="probed", detail="流式探测未取得响应")


async def probe_openai_streaming_responses(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
) -> CapabilityResult:
    """通过 OpenAI /responses 端点探测 SSE 流式输出与 TTFT。"""
    started = time.monotonic()
    try:
        async with client.stream(
            "POST",
            f"{base_url}/responses",
            headers={**headers, "Accept": "text/event-stream"},
            json={
                "model": model_id,
                "input": "Reply with OK",
                "max_output_tokens": 64,
                "stream": True,
            },
        ) as resp:
            if resp.status_code != 200:
                await resp.aread()
                elapsed = round((time.monotonic() - started) * 1000, 2)
                status = "unsupported" if resp.status_code in {400, 404, 422, 501} else "error"
                err_hint = extract_error_detail(resp)
                detail = f"Responses 流式返回 HTTP {resp.status_code}"
                if err_hint:
                    detail = f"{detail} · {err_hint}"
                return CapabilityResult(
                    status=status,
                    source="probed",
                    latency_ms=elapsed,
                    detail=detail,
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
                if not data_str or data_str == "[DONE]":
                    if data_str == "[DONE]":
                        break
                    continue
                chunks += 1
                if ttft_ms is None:
                    try:
                        event = json.loads(data_str)
                        if isinstance(event, dict) and (
                            event.get("delta")
                            or event.get("type")
                            in {
                                "response.output_text.delta",
                                "response.reasoning_summary_text.delta",
                            }
                        ):
                            ttft_ms = round((time.monotonic() - started) * 1000, 2)
                    except (ValueError, TypeError):
                        pass
            elapsed = round((time.monotonic() - started) * 1000, 2)
            if chunks == 0:
                return CapabilityResult(
                    status="partial",
                    source="probed",
                    latency_ms=elapsed,
                    detail="Responses SSE 未收到有效分片",
                )
            effective_ttft = ttft_ms if ttft_ms is not None else elapsed
            return CapabilityResult(
                status="supported",
                source="probed",
                latency_ms=elapsed,
                ttft_ms=effective_ttft,
                detail=f"Responses SSE 流式可用（首字 {effective_ttft:.0f}ms，收到 {chunks} 块）",
            )
    except httpx.TimeoutException:
        return CapabilityResult(
            status="error",
            source="probed",
            latency_ms=round((time.monotonic() - started) * 1000, 2),
            detail="Responses 流式探测超时",
        )
    except (httpx.HTTPError, OSError):
        return CapabilityResult(
            status="error",
            source="probed",
            latency_ms=round((time.monotonic() - started) * 1000, 2),
            detail="连接失败",
        )


async def probe_openai_structured_output(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
    category: ModelCategory,
) -> tuple[CapabilityResult, ModalityItem | None]:
    """探测结构化输出：优先验证 json_schema，不支持时降级验证 json_object，自动兼容 /responses。"""
    if category not in {"chat", "reasoning", "unknown"}:
        return (
            CapabilityResult(
                status="unsupported", source="inferred", detail="非对话模型不适用结构化输出探测"
            ),
            None,
        )

    started = time.monotonic()
    schema_payload = {
        "model": model_id,
        "messages": [
            {"role": "user", "content": 'Return a JSON object strictly matching {"status":"ok"}.'}
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "probe_schema",
                "strict": True,
                "schema": PROBE_JSON_SCHEMA,
            },
        },
        "max_tokens": 64,
        "stream": False,
    }
    try:
        resp = await client.post(
            f"{base_url}/chat/completions", headers=headers, json=schema_payload
        )
    except httpx.TimeoutException:
        return (
            CapabilityResult(
                status="error",
                source="probed",
                latency_ms=round((time.monotonic() - started) * 1000, 2),
                detail="结构化输出探测超时",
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
    if should_fallback_responses(resp):
        return await probe_openai_structured_output_responses(client, base_url, headers, model_id)

    if resp.status_code == 200:
        try:
            body = resp.json()
            content = ((body.get("choices") or [{}])[0].get("message") or {}).get("content")
            parsed = extract_json_object(content)
            if parsed is not None and isinstance(parsed.get("status"), str):
                return (
                    CapabilityResult(
                        status="supported",
                        source="probed",
                        latency_ms=elapsed,
                        detail="实测支持 json_schema 严格结构化输出",
                    ),
                    ModalityItem(
                        modality="json",
                        status="supported",
                        source="probed",
                        detail="实测支持 json_schema 结构化输出",
                    ),
                )
            return (
                CapabilityResult(
                    status="partial",
                    source="probed",
                    latency_ms=elapsed,
                    detail="接受 json_schema 但输出未严格匹配 Schema",
                ),
                None,
            )
        except (ValueError, TypeError, IndexError, AttributeError):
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

    # 回退验证 json_object 模式
    fallback_started = time.monotonic()
    try:
        fb_resp = await client.post(
            f"{base_url}/chat/completions",
            headers=headers,
            json={
                "model": model_id,
                "messages": [{"role": "user", "content": 'Return JSON {"status":"ok"}.'}],
                "response_format": {"type": "json_object"},
                "max_tokens": 64,
                "temperature": 0,
                "stream": False,
            },
        )
    except (httpx.HTTPError, OSError):
        return (
            CapabilityResult(
                status="unsupported",
                source="probed",
                latency_ms=elapsed,
                detail=f"服务端拒绝 json_schema（HTTP {resp.status_code}）",
            ),
            None,
        )

    fb_elapsed = round((time.monotonic() - fallback_started) * 1000, 2)
    if fb_resp.status_code == 200:
        try:
            body = fb_resp.json()
            content = ((body.get("choices") or [{}])[0].get("message") or {}).get("content")
            if extract_json_object(content) is not None:
                return (
                    CapabilityResult(
                        status="partial",
                        source="probed",
                        latency_ms=fb_elapsed,
                        detail="不支持 json_schema，实测支持 json_object",
                    ),
                    ModalityItem(
                        modality="json",
                        status="supported",
                        source="probed",
                        detail="实测支持 json_object 结构化输出",
                    ),
                )
        except (ValueError, TypeError, IndexError, AttributeError):
            pass

    return (
        CapabilityResult(
            status="unsupported",
            source="probed",
            latency_ms=fb_elapsed,
            detail=f"不支持 json_schema 与 json_object（HTTP {fb_resp.status_code}）",
        ),
        None,
    )


async def probe_openai_structured_output_responses(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
) -> tuple[CapabilityResult, ModalityItem | None]:
    """通过 /responses 的 text.format 探测 json_schema 结构化输出。"""
    started = time.monotonic()
    try:
        resp = await client.post(
            f"{base_url}/responses",
            headers=headers,
            json={
                "model": model_id,
                "input": 'Return JSON matching {"status":"ok"}.',
                "text": {
                    "format": {
                        "type": "json_schema",
                        "name": "probe_schema",
                        "strict": True,
                        "schema": PROBE_JSON_SCHEMA,
                    }
                },
                "max_output_tokens": 64,
            },
        )
    except httpx.TimeoutException:
        return (
            CapabilityResult(
                status="error",
                source="probed",
                latency_ms=round((time.monotonic() - started) * 1000, 2),
                detail="Responses 结构化输出探测超时",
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
                detail=f"Responses 端点拒绝 text.format（HTTP {resp.status_code}）",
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
        body = resp.json()
        text = body.get("output_text")
        if not text and isinstance(body.get("output"), list):
            for item in body["output"]:
                if isinstance(item, dict) and item.get("type") == "message":
                    content = item.get("content")
                    if isinstance(content, str):
                        text = content
                        break
                    if isinstance(content, list):
                        text = "".join(
                            part.get("text", "")
                            for part in content
                            if isinstance(part, dict) and isinstance(part.get("text"), str)
                        )
                        if text:
                            break
        parsed = extract_json_object(text)
        if parsed is not None and isinstance(parsed.get("status"), str):
            return (
                CapabilityResult(
                    status="supported",
                    source="probed",
                    latency_ms=elapsed,
                    detail="实测支持 json_schema 结构化输出（/responses）",
                ),
                ModalityItem(
                    modality="json",
                    status="supported",
                    source="probed",
                    detail="实测支持结构化 JSON 输出（/responses）",
                ),
            )
        return (
            CapabilityResult(
                status="partial",
                source="probed",
                latency_ms=elapsed,
                detail="Responses 端点接受 text.format 但输出未严格匹配",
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

"""OpenAI 兼容专用端点探测（Embeddings、Rerank、Moderations、Images、Audio ASR/TTS）。

本模块仅接收调用方已创建的 httpx.AsyncClient，不自行创建客户端。
"""

import time
from typing import Any

import httpx

from api_agent.llm.testing.probes.common import TINY_WAV_BYTES, is_asr_model
from api_agent.llm.testing_schemas import CapabilityResult, ModalityItem

__all__ = [
    "probe_audio",
    "probe_embedding",
    "probe_image_generation",
    "probe_moderation",
    "probe_rerank",
]


async def probe_embedding(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
) -> tuple[CapabilityResult, list[ModalityItem], list[ModalityItem]]:
    """探测 POST /embeddings 向量端点可用性。"""
    started = time.monotonic()
    try:
        resp = await client.post(
            f"{base_url}/embeddings",
            headers=headers,
            json={"model": model_id, "input": "ping"},
        )
    except httpx.TimeoutException:
        return (
            CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=round((time.monotonic() - started) * 1000, 2),
                detail="探测超时",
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
    if resp.status_code == 200:
        return (
            CapabilityResult(
                status="available",
                source="probed",
                latency_ms=elapsed,
                detail="Embeddings 端点响应正常",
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
                    modality="embedding",
                    status="supported",
                    source="probed",
                    detail="实测返回向量响应",
                )
            ],
        )
    return (
        CapabilityResult(
            status="unavailable",
            source="probed",
            latency_ms=elapsed,
            detail=f"HTTP {resp.status_code}",
        ),
        [],
        [],
    )


async def probe_rerank(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
) -> tuple[CapabilityResult, list[ModalityItem], list[ModalityItem]]:
    """探测 POST /rerank 重排模型可用性与结果结构。"""
    started = time.monotonic()
    try:
        resp = await client.post(
            f"{base_url}/rerank",
            headers=headers,
            json={
                "model": model_id,
                "query": "API testing",
                "documents": [
                    "API testing verifies HTTP status and JSON contracts.",
                    "Cooking pasta takes ten minutes.",
                ],
                "top_n": 2,
            },
        )
    except httpx.TimeoutException:
        return (
            CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=round((time.monotonic() - started) * 1000, 2),
                detail="Rerank 探测超时",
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
    if resp.status_code in {401, 403}:
        return (
            CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=elapsed,
                detail=f"鉴权失败（HTTP {resp.status_code}）",
            ),
            [],
            [],
        )
    if resp.status_code != 200:
        return (
            CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=elapsed,
                detail=f"Rerank 端点返回 HTTP {resp.status_code}",
            ),
            [],
            [],
        )
    try:
        body = resp.json()
        results = body.get("results") if isinstance(body, dict) else None
        if not isinstance(results, list):
            results = body.get("data") if isinstance(body, dict) else None
        if not isinstance(results, list) or not results:
            return (
                CapabilityResult(
                    status="unavailable",
                    source="probed",
                    latency_ms=elapsed,
                    detail="Rerank 响应缺少 results/data 排序数组",
                ),
                [],
                [],
            )
    except (ValueError, TypeError, AttributeError):
        return (
            CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=elapsed,
                detail="Rerank 返回结构非法",
            ),
            [],
            [],
        )
    return (
        CapabilityResult(
            status="available",
            source="probed",
            latency_ms=elapsed,
            detail="Rerank 端点响应正常（/rerank）",
        ),
        [
            ModalityItem(
                modality="text", status="supported", source="probed", detail="实测支持文本重排输入"
            )
        ],
        [
            ModalityItem(
                modality="json", status="supported", source="probed", detail="实测返回重排分数结果"
            )
        ],
    )


async def probe_moderation(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
) -> tuple[CapabilityResult, list[ModalityItem], list[ModalityItem]]:
    """探测 POST /moderations 安全审核端点可用性。"""
    started = time.monotonic()
    try:
        resp = await client.post(
            f"{base_url}/moderations",
            headers=headers,
            json={"model": model_id, "input": "hello world"},
        )
    except httpx.TimeoutException:
        return (
            CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=round((time.monotonic() - started) * 1000, 2),
                detail="Moderations 探测超时",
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
    if resp.status_code != 200:
        return (
            CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=elapsed,
                detail=f"Moderations 端点返回 HTTP {resp.status_code}",
            ),
            [],
            [],
        )
    try:
        body = resp.json()
        results = body.get("results") if isinstance(body, dict) else None
        if not isinstance(results, list) or not results:
            return (
                CapabilityResult(
                    status="unavailable",
                    source="probed",
                    latency_ms=elapsed,
                    detail="Moderations 响应缺少 results 数组",
                ),
                [],
                [],
            )
    except (ValueError, TypeError, AttributeError):
        return (
            CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=elapsed,
                detail="Moderations 返回结构非法",
            ),
            [],
            [],
        )
    return (
        CapabilityResult(
            status="available",
            source="probed",
            latency_ms=elapsed,
            detail="Moderations 端点响应正常（/moderations）",
        ),
        [
            ModalityItem(
                modality="text", status="supported", source="probed", detail="实测支持文本审核输入"
            )
        ],
        [
            ModalityItem(
                modality="json", status="supported", source="probed", detail="实测返回审核分类结果"
            )
        ],
    )


async def probe_image_generation(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
) -> tuple[CapabilityResult, list[ModalityItem], list[ModalityItem]]:
    """探测 POST /images/generations 文生图端点（默认 256x256，尺寸不兼容时省略尺寸重试一次）。"""
    started = time.monotonic()
    payload: dict[str, Any] = {
        "model": model_id,
        "prompt": "a solid blue dot",
        "size": "256x256",
        "n": 1,
    }
    try:
        resp = await client.post(
            f"{base_url}/images/generations",
            headers=headers,
            json=payload,
        )
        if resp.status_code in {400, 422} and "size" in (resp.text or "").lower():
            retry_payload = {k: v for k, v in payload.items() if k != "size"}
            resp = await client.post(
                f"{base_url}/images/generations",
                headers=headers,
                json=retry_payload,
            )
    except httpx.TimeoutException:
        return (
            CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=round((time.monotonic() - started) * 1000, 2),
                detail="图像生成探测超时",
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
    if resp.status_code != 200:
        return (
            CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=elapsed,
                detail=f"Images 端点返回 HTTP {resp.status_code}",
            ),
            [],
            [],
        )
    try:
        body = resp.json()
        data = body.get("data") if isinstance(body, dict) else None
        has_image = isinstance(data, list) and any(
            isinstance(item, dict) and (item.get("url") or item.get("b64_json")) for item in data
        )
        if not has_image:
            return (
                CapabilityResult(
                    status="unavailable",
                    source="probed",
                    latency_ms=elapsed,
                    detail="Images 响应缺少有效 url/b64_json",
                ),
                [],
                [],
            )
    except (ValueError, TypeError, AttributeError):
        return (
            CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=elapsed,
                detail="Images 返回结构非法",
            ),
            [],
            [],
        )
    return (
        CapabilityResult(
            status="available",
            source="probed",
            latency_ms=elapsed,
            detail="Images 端点响应正常（/images/generations）",
        ),
        [
            ModalityItem(
                modality="text", status="supported", source="probed", detail="实测支持文本提示输入"
            )
        ],
        [
            ModalityItem(
                modality="image", status="supported", source="probed", detail="实测返回生成图像"
            )
        ],
    )


async def probe_audio(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
) -> tuple[CapabilityResult, list[ModalityItem], list[ModalityItem]]:
    """按模型特征探测音频转写（/audio/transcriptions）或语音合成（/audio/speech）。"""
    started = time.monotonic()
    if is_asr_model(model_id):
        multipart_headers = {k: v for k, v in headers.items() if k.lower() != "content-type"}
        try:
            resp = await client.post(
                f"{base_url}/audio/transcriptions",
                headers=multipart_headers,
                data={"model": model_id},
                files={"file": ("probe.wav", TINY_WAV_BYTES, "audio/wav")},
            )
        except httpx.TimeoutException:
            return (
                CapabilityResult(
                    status="unavailable",
                    source="probed",
                    latency_ms=round((time.monotonic() - started) * 1000, 2),
                    detail="语音识别探测超时",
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
        if resp.status_code != 200:
            return (
                CapabilityResult(
                    status="unavailable",
                    source="probed",
                    latency_ms=elapsed,
                    detail=f"Audio Transcriptions 端点返回 HTTP {resp.status_code}",
                ),
                [],
                [],
            )
        try:
            body = resp.json()
            if not isinstance(body, dict) or "text" not in body:
                return (
                    CapabilityResult(
                        status="unavailable",
                        source="probed",
                        latency_ms=elapsed,
                        detail="语音识别响应缺少 text 字段",
                    ),
                    [],
                    [],
                )
        except (ValueError, TypeError):
            if not (resp.text or "").strip():
                return (
                    CapabilityResult(
                        status="unavailable",
                        source="probed",
                        latency_ms=elapsed,
                        detail="语音识别响应为空",
                    ),
                    [],
                    [],
                )
        return (
            CapabilityResult(
                status="available",
                source="probed",
                latency_ms=elapsed,
                detail="Audio Transcriptions 端点响应正常（/audio/transcriptions）",
            ),
            [
                ModalityItem(
                    modality="audio",
                    status="supported",
                    source="probed",
                    detail="实测接受 WAV 音频输入",
                )
            ],
            [
                ModalityItem(
                    modality="text",
                    status="supported",
                    source="probed",
                    detail="实测返回转写文本",
                )
            ],
        )

    # TTS：POST /audio/speech
    try:
        resp = await client.post(
            f"{base_url}/audio/speech",
            headers=headers,
            json={"model": model_id, "input": "OK", "voice": "alloy", "response_format": "mp3"},
        )
    except httpx.TimeoutException:
        return (
            CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=round((time.monotonic() - started) * 1000, 2),
                detail="语音合成探测超时",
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
    if resp.status_code != 200:
        return (
            CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=elapsed,
                detail=f"Audio Speech 端点返回 HTTP {resp.status_code}",
            ),
            [],
            [],
        )
    content_type = (resp.headers.get("content-type") or "").lower()
    if not resp.content or "application/json" in content_type:
        return (
            CapabilityResult(
                status="unavailable",
                source="probed",
                latency_ms=elapsed,
                detail="Audio Speech 未返回音频二进制流",
            ),
            [],
            [],
        )
    return (
        CapabilityResult(
            status="available",
            source="probed",
            latency_ms=elapsed,
            detail=f"Audio Speech 端点响应正常（/audio/speech，{len(resp.content)} B）",
        ),
        [
            ModalityItem(
                modality="text", status="supported", source="probed", detail="实测支持文本合成输入"
            )
        ],
        [
            ModalityItem(
                modality="audio", status="supported", source="probed", detail="实测返回音频流"
            )
        ],
    )

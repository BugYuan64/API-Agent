"""单模型探测端点路径推导与脱敏观测摘要生成。"""

from typing import Any

from api_agent.llm.testing.probes.common import is_asr_model
from api_agent.llm.testing_schemas import (
    ModelCategory,
    ModelProfile,
    ProbeCheckName,
    ResolvedModelProtocol,
)

__all__ = [
    "_CANONICAL_CHECK_ORDER",
    "build_probe_observation",
    "resolve_probe_endpoint_path",
]

_CANONICAL_CHECK_ORDER: tuple[ProbeCheckName, ...] = (
    "availability",
    "tool_calling",
    "streaming",
    "structured_output",
    "input_modalities",
    "output_modalities",
)


def resolve_probe_endpoint_path(
    protocol: ResolvedModelProtocol,
    category: ModelCategory,
    model_id: str,
    *,
    availability_detail: str | None = None,
    checks: set[ProbeCheckName] | list[ProbeCheckName] | None = None,
) -> str:
    """根据解析协议、模型类别与实际回退结果推导本次探测的主要端点路径（不含密钥）。"""
    if availability_detail and "/responses" in availability_detail:
        return "/responses"
    if protocol == "anthropic":
        return "/messages"
    if protocol == "gemini":
        if category == "embedding":
            return f"/models/{model_id}:embedContent"
        check_set = set(checks or ())
        if check_set == {"streaming"}:
            return f"/models/{model_id}:streamGenerateContent"
        return f"/models/{model_id}:generateContent"
    if category == "embedding":
        return "/embeddings"
    if category == "rerank":
        return "/rerank"
    if category == "moderation":
        return "/moderations"
    if category == "image":
        return "/images/generations"
    if category == "audio":
        return "/audio/transcriptions" if is_asr_model(model_id) else "/audio/speech"
    if category == "video":
        return "/videos"
    return "/chat/completions"


def build_probe_observation(
    profile: ModelProfile,
    *,
    base_url: str,
    protocol: ResolvedModelProtocol,
    checks: list[ProbeCheckName] | set[ProbeCheckName],
) -> dict[str, Any]:
    """生成轻量、脱敏的单模型探测观测摘要，供只读回放与 AI 工具读取。"""
    if isinstance(checks, list):
        ordered_checks = list(dict.fromkeys(checks))
    else:
        ordered_checks = [name for name in _CANONICAL_CHECK_ORDER if name in checks]

    endpoint_path = resolve_probe_endpoint_path(
        protocol,
        profile.model_type,
        profile.id,
        availability_detail=profile.availability.detail,
        checks=ordered_checks,
    )
    latency_ms = next(
        (
            val
            for val in (
                profile.availability.latency_ms,
                profile.streaming.latency_ms,
                profile.tool_calling.latency_ms,
                profile.structured_output.latency_ms,
            )
            if val is not None
        ),
        None,
    )
    ttft_ms = (
        profile.streaming.ttft_ms
        if profile.streaming.ttft_ms is not None
        else profile.availability.ttft_ms
    )
    details = {
        key: value
        for key, value in (
            ("availability", profile.availability.detail),
            ("tool_calling", profile.tool_calling.detail),
            ("streaming", profile.streaming.detail),
            ("structured_output", profile.structured_output.detail),
        )
        if value
    }
    return {
        "protocol": protocol,
        "base_url": base_url,
        "endpoint_path": endpoint_path,
        "model_type": profile.model_type,
        "type_source": profile.type_source,
        "checks_executed": ordered_checks,
        "latency_ms": latency_ms,
        "ttft_ms": ttft_ms,
        "capability_summary": {
            "availability": profile.availability.status,
            "tool_calling": profile.tool_calling.status,
            "streaming": profile.streaming.status,
            "structured_output": profile.structured_output.status,
        },
        "details": details,
    }

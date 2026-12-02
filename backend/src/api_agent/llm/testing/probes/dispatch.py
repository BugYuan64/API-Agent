"""多协议能力探测统一分发入口（可用性、工具调用、视觉输入、流式、结构化输出）。"""

import httpx

from api_agent.llm.testing.probes.anthropic import (
    probe_anthropic_availability,
    probe_anthropic_streaming,
    probe_anthropic_structured_output,
    probe_anthropic_tool_calling,
    probe_anthropic_vision,
)
from api_agent.llm.testing.probes.gemini import (
    probe_gemini_availability,
    probe_gemini_streaming,
    probe_gemini_structured_output,
    probe_gemini_tool_calling,
    probe_gemini_vision,
)
from api_agent.llm.testing.probes.openai_chat import (
    probe_openai_availability,
    probe_openai_streaming,
    probe_openai_structured_output,
    probe_openai_tool_calling,
    probe_openai_vision,
)
from api_agent.llm.testing.probes.openai_specialized import (
    probe_audio,
    probe_embedding,
    probe_image_generation,
    probe_moderation,
    probe_rerank,
)
from api_agent.llm.testing_schemas import (
    CapabilityResult,
    ModalityItem,
    ModelCategory,
    ResolvedModelProtocol,
)

__all__ = [
    "_probe_availability",
    "_probe_streaming",
    "_probe_structured_output",
    "_probe_tool_calling",
    "_probe_vision_input",
]


async def _probe_availability(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
    category: ModelCategory,
    protocol: ResolvedModelProtocol = "openai",
) -> tuple[CapabilityResult, list[ModalityItem], list[ModalityItem]]:
    """探测单个模型基础可用性，覆盖多协议及专用端点，返回 (可用性, 观察输入模态, 观察输出模态)。"""
    if protocol == "anthropic":
        avail, outputs = await probe_anthropic_availability(client, base_url, headers, model_id)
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

    if protocol == "gemini":
        avail, outputs = await probe_gemini_availability(
            client, base_url, headers, model_id, category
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

    # OpenAI 兼容协议分支
    if category == "embedding":
        return await probe_embedding(client, base_url, headers, model_id)
    if category == "rerank":
        return await probe_rerank(client, base_url, headers, model_id)
    if category == "moderation":
        return await probe_moderation(client, base_url, headers, model_id)
    if category == "image":
        return await probe_image_generation(client, base_url, headers, model_id)
    if category == "audio":
        return await probe_audio(client, base_url, headers, model_id)
    if category == "video":
        return (
            CapabilityResult(
                status="unsupported",
                source="untested",
                detail="video 类模型暂未接入专用端点探测（框架预留扩展）",
            ),
            [],
            [],
        )

    return await probe_openai_availability(client, base_url, headers, model_id, category)


async def _probe_tool_calling(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
    category: ModelCategory,
    protocol: ResolvedModelProtocol = "openai",
) -> CapabilityResult:
    """通过声明最小函数工具测试模型是否接受 tools 参数并能生成工具调用。"""
    if category not in {"chat", "reasoning", "unknown"}:
        return CapabilityResult(
            status="unsupported", source="inferred", detail="非对话模型不适用 Function Calling"
        )
    if protocol == "anthropic":
        return await probe_anthropic_tool_calling(client, base_url, headers, model_id)
    if protocol == "gemini":
        return await probe_gemini_tool_calling(client, base_url, headers, model_id, category)
    return await probe_openai_tool_calling(client, base_url, headers, model_id)


async def _probe_vision_input(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
    category: ModelCategory,
    protocol: ResolvedModelProtocol = "openai",
) -> ModalityItem:
    """用 1x1 透明 PNG 测试模型是否接受图像多模态输入。"""
    if category not in {"chat", "reasoning", "unknown"}:
        return ModalityItem(
            modality="image", status="unsupported", source="inferred", detail="非对话模型"
        )
    if protocol == "anthropic":
        return await probe_anthropic_vision(client, base_url, headers, model_id)
    if protocol == "gemini":
        return await probe_gemini_vision(client, base_url, headers, model_id, category)
    return await probe_openai_vision(client, base_url, headers, model_id)


async def _probe_streaming(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
    category: ModelCategory,
    protocol: ResolvedModelProtocol,
) -> CapabilityResult:
    """按协议分发 SSE 流式能力与 TTFT 探测。"""
    if protocol == "anthropic":
        return await probe_anthropic_streaming(client, base_url, headers, model_id)
    if protocol == "gemini":
        return await probe_gemini_streaming(client, base_url, headers, model_id, category)
    return await probe_openai_streaming(client, base_url, headers, model_id, category)


async def _probe_structured_output(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
    category: ModelCategory,
    protocol: ResolvedModelProtocol,
) -> tuple[CapabilityResult, ModalityItem | None]:
    """按协议分发结构化 JSON 输出探测。"""
    if protocol == "anthropic":
        return await probe_anthropic_structured_output(client, base_url, headers, model_id)
    if protocol == "gemini":
        return await probe_gemini_structured_output(client, base_url, headers, model_id, category)
    return await probe_openai_structured_output(client, base_url, headers, model_id, category)

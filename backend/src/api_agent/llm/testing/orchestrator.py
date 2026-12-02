"""单模型探测编排、并发消费流式推送与批量汇总响应构造。"""

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx

from api_agent.infrastructure.privacy import Context
from api_agent.llm.testing.probes.dispatch import (
    _probe_availability,
    _probe_streaming,
    _probe_structured_output,
    _probe_tool_calling,
    _probe_vision_input,
)
from api_agent.llm.testing.profiles import _upsert_modality, build_initial_profile
from api_agent.llm.testing.protocol import (
    build_protocol_headers,
    create_async_client,
    detect_protocol,
)
from api_agent.llm.testing_schemas import (
    CapabilityResult,
    ModelProbeResponse,
    ModelProfile,
    ModelProtocol,
    ProbeCheckName,
    ResolvedModelProtocol,
)

__all__ = [
    "_build_probe_response",
    "_probe_single_model",
    "probe_models",
    "probe_models_stream",
    "probe_single_model",
]


async def _apply_availability_probe(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
    profile: ModelProfile,
    resolved_protocol: ResolvedModelProtocol,
) -> None:
    """执行基础可用性探测并合并观察到的输入/输出模态与类型修订。"""
    avail, observed_inputs, observed_outputs = await _probe_availability(
        client, base_url, headers, model_id, profile.model_type, resolved_protocol
    )
    profile.availability = avail
    for mod in observed_inputs:
        profile.input_modalities = _upsert_modality(profile.input_modalities, mod)
    for mod in observed_outputs:
        profile.output_modalities = _upsert_modality(profile.output_modalities, mod)
    if avail.status == "available" and profile.model_type == "unknown":
        has_reasoning = any(
            mod.modality == "reasoning" and mod.status == "supported" for mod in observed_outputs
        )
        profile.model_type = "reasoning" if has_reasoning else "chat"
        profile.type_source = "probed"


async def probe_single_model(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    model_id: str,
    check_set: set[ProbeCheckName],
    resolved_protocol: ResolvedModelProtocol,
    *,
    initial_profile: ModelProfile | None = None,
) -> ModelProfile:
    """对单个模型执行所选能力探测，隔离单模型异常以免阻塞消费队列中的其他模型。

    传入 ``initial_profile`` 时深拷贝并保留其已发现的 ``raw_metadata``、``owned_by``、
    ``created``、``model_type``、``type_source`` 及初始模态清单，避免覆盖 /models 元数据。
    """
    if initial_profile is not None:
        profile = initial_profile.model_copy(deep=True)
        if not profile.id and model_id.strip():
            profile.id = model_id.strip()
    else:
        profile = build_initial_profile(model_id, protocol=resolved_protocol)
        if profile is None:
            raise ValueError(f"Invalid model_id: {model_id!r}")
    try:
        if "availability" in check_set:
            await _apply_availability_probe(
                client, base_url, headers, model_id, profile, resolved_protocol
            )
        if "tool_calling" in check_set:
            profile.tool_calling = await _probe_tool_calling(
                client, base_url, headers, model_id, profile.model_type, resolved_protocol
            )
        if "streaming" in check_set:
            profile.streaming = await _probe_streaming(
                client, base_url, headers, model_id, profile.model_type, resolved_protocol
            )
        if "structured_output" in check_set:
            structured_cap, json_mod = await _probe_structured_output(
                client, base_url, headers, model_id, profile.model_type, resolved_protocol
            )
            profile.structured_output = structured_cap
            if json_mod is not None:
                profile.output_modalities = _upsert_modality(profile.output_modalities, json_mod)
        if "input_modalities" in check_set:
            vision = await _probe_vision_input(
                client, base_url, headers, model_id, profile.model_type, resolved_protocol
            )
            profile.input_modalities = _upsert_modality(profile.input_modalities, vision)
        if "output_modalities" in check_set and "availability" not in check_set:
            # 仅选输出模态时复用基础可用性探测来观测文本/推理/图像/音频/向量输出。
            await _apply_availability_probe(
                client, base_url, headers, model_id, profile, resolved_protocol
            )
    except Exception as exc:
        logging.getLogger("api_agent.llm").warning(
            "Single model probe failed for model=%s: %s", model_id, type(exc).__name__
        )
        detail = f"模型探测异常：{type(exc).__name__}"
        if "availability" in check_set or "output_modalities" in check_set:
            profile.availability = CapabilityResult(status="error", source="probed", detail=detail)
        elif "tool_calling" in check_set:
            profile.tool_calling = CapabilityResult(status="error", source="probed", detail=detail)
        elif "streaming" in check_set:
            profile.streaming = CapabilityResult(status="error", source="probed", detail=detail)
        elif "structured_output" in check_set:
            profile.structured_output = CapabilityResult(
                status="error", source="probed", detail=detail
            )
        elif "input_modalities" in check_set:
            profile.availability = CapabilityResult(status="error", source="probed", detail=detail)
    return profile


# 保留私有别名以兼容既有内部引用与测试。
_probe_single_model = probe_single_model


def _build_probe_response(
    base_url: str,
    resolved_protocol: ResolvedModelProtocol,
    results: list[ModelProfile],
    check_set: set[ProbeCheckName],
) -> ModelProbeResponse:
    """汇总全部模型的探测结果统计与可读摘要。"""
    available_count = sum(1 for item in results if item.availability.status == "available")
    tool_supported_count = sum(1 for item in results if item.tool_calling.status == "supported")
    streaming_supported_count = sum(1 for item in results if item.streaming.status == "supported")
    structured_output_supported_count = sum(
        1 for item in results if item.structured_output.status in {"supported", "partial"}
    )
    summary_parts = [
        f"已完成 {len(results)} 个模型探测：可用 {available_count} 个",
        f"支持工具调用 {tool_supported_count} 个",
    ]
    if "streaming" in check_set:
        summary_parts.append(f"流式可用 {streaming_supported_count} 个")
    if "structured_output" in check_set:
        summary_parts.append(f"结构化输出可用 {structured_output_supported_count} 个")
    return ModelProbeResponse(
        ok=True,
        protocol=resolved_protocol,
        base_url=base_url,
        tested_count=len(results),
        available_count=available_count,
        tool_supported_count=tool_supported_count,
        streaming_supported_count=streaming_supported_count,
        structured_output_supported_count=structured_output_supported_count,
        message="，".join(summary_parts),
        results=results,
    )


async def probe_models_stream(
    base_url: str,
    api_key: str | None,
    model_ids: list[str],
    checks: list[ProbeCheckName],
    *,
    protocol: ModelProtocol = "auto",
    timeout_seconds: float = 30.0,
    trust_env: bool = False,
    concurrency: int = 5,
    heartbeat_seconds: float = 10.0,
    initial_profiles: dict[str, ModelProfile] | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """基于异步消费队列并发探测模型，跳过网络 IO 阻塞并在单模型完成时立即逐条推送结果。"""
    resolved_protocol = detect_protocol(base_url, protocol)
    check_set = set(checks)
    headers = build_protocol_headers(resolved_protocol, api_key)
    scrub_context = Context(secrets=(api_key.strip(),) if api_key and api_key.strip() else ())
    cleaned_ids = list(dict.fromkeys(mid.strip() for mid in model_ids if mid and mid.strip()))
    profile_map = initial_profiles or {}
    total = len(cleaned_ids)
    worker_count = min(max(1, concurrency), max(1, total))

    yield {
        "type": "start",
        "protocol": resolved_protocol,
        "base_url": scrub_context.text(base_url),
        "models": cleaned_ids,
        "total": total,
        "concurrency": worker_count,
    }

    if not cleaned_ids:
        empty_summary = _build_probe_response(base_url, resolved_protocol, [], check_set)
        yield {"type": "done", "result": scrub_context.clean(empty_summary.model_dump(mode="json"))}
        return

    task_queue: asyncio.Queue[str | None] = asyncio.Queue()
    for mid in cleaned_ids:
        task_queue.put_nowait(mid)
    for _ in range(worker_count):
        task_queue.put_nowait(None)

    event_queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    results_by_id: dict[str, ModelProfile] = {}
    completed = 0

    async with create_async_client(timeout=timeout_seconds, trust_env=trust_env) as client:

        async def consumer() -> None:
            nonlocal completed
            while True:
                model_id = await task_queue.get()
                if model_id is None:
                    task_queue.task_done()
                    return
                try:
                    await event_queue.put({"type": "model_start", "model_id": model_id})
                    profile = await probe_single_model(
                        client,
                        base_url,
                        headers,
                        model_id,
                        check_set,
                        resolved_protocol,
                        initial_profile=profile_map.get(model_id),
                    )
                    scrubbed_model_dict = scrub_context.clean(profile.model_dump(mode="json"))
                    scrubbed_profile = ModelProfile.model_validate(scrubbed_model_dict)
                    results_by_id[model_id] = scrubbed_profile
                    completed += 1
                    await event_queue.put(
                        {
                            "type": "model_result",
                            "model_id": model_id,
                            "model": scrubbed_model_dict,
                            "completed": completed,
                            "total": total,
                        }
                    )
                finally:
                    task_queue.task_done()

        workers = [asyncio.create_task(consumer()) for _ in range(worker_count)]

        async def wait_consumers() -> None:
            try:
                await asyncio.gather(*workers)
            finally:
                await event_queue.put(None)

        coordinator = asyncio.create_task(wait_consumers())
        try:
            while True:
                try:
                    event = await asyncio.wait_for(event_queue.get(), timeout=heartbeat_seconds)
                except TimeoutError:
                    yield {"type": "heartbeat"}
                    continue
                if event is None:
                    break
                yield event
            await coordinator
        finally:
            for worker in workers:
                if not worker.done():
                    worker.cancel()
            if not coordinator.done():
                coordinator.cancel()
            await asyncio.gather(*workers, coordinator, return_exceptions=True)

    ordered_results = [results_by_id[mid] for mid in cleaned_ids if mid in results_by_id]
    summary = _build_probe_response(base_url, resolved_protocol, ordered_results, check_set)
    yield {"type": "done", "result": scrub_context.clean(summary.model_dump(mode="json"))}


async def probe_models(
    base_url: str,
    api_key: str | None,
    model_ids: list[str],
    checks: list[ProbeCheckName],
    *,
    protocol: ModelProtocol = "auto",
    timeout_seconds: float = 30.0,
    trust_env: bool = False,
    concurrency: int = 5,
    initial_profiles: dict[str, ModelProfile] | None = None,
) -> ModelProbeResponse:
    """并发受控地探测所选模型的可用性、工具调用、流式响应、结构化输出与模态能力。"""
    final_result: ModelProbeResponse | None = None
    async for frame in probe_models_stream(
        base_url,
        api_key,
        model_ids,
        checks,
        protocol=protocol,
        timeout_seconds=timeout_seconds,
        trust_env=trust_env,
        concurrency=concurrency,
        initial_profiles=initial_profiles,
    ):
        if frame.get("type") == "done":
            final_result = ModelProbeResponse.model_validate(frame["result"])
    if final_result is not None:
        return final_result
    resolved_protocol = detect_protocol(base_url, protocol)
    return _build_probe_response(base_url, resolved_protocol, [], set(checks))

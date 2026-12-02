"""模型探测任务默认标题生成、子用例状态收敛与统计汇总计算。"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from api_agent.llm.testing_schemas import ModelProfile, ModelTestRunSummary, ProbeCheckName

__all__ = [
    "_build_run_summary",
    "_default_run_title",
    "_derive_sub_case_status",
]


def _default_run_title(
    base_url: str,
    models: list[str],
    *,
    source: str,
    rounds: int,
) -> str:
    """根据来源、目标模型列表、主机名与轮次数生成默认任务标题。"""
    host = urlsplit(base_url).hostname or base_url
    prefix = "AI 模型探测" if source == "ai" else "模型能力探测"
    if len(models) == 1:
        model_label = models[0]
    else:
        model_label = f"{models[0]} 等 {len(models)} 个模型"
    round_hint = f"（{rounds} 轮）" if rounds > 1 else ""
    return f"{prefix} · {model_label} @ {host}{round_hint}"[:200]


def _derive_sub_case_status(profile: ModelProfile, check_set: set[ProbeCheckName]) -> str:
    """根据本次实测项收敛单个子用例的稳定状态值。"""
    if "availability" in check_set or "output_modalities" in check_set:
        return profile.availability.status
    statuses: list[str] = []
    if "tool_calling" in check_set:
        statuses.append(profile.tool_calling.status)
    if "streaming" in check_set:
        statuses.append(profile.streaming.status)
    if "structured_output" in check_set:
        statuses.append(profile.structured_output.status)
    if statuses:
        if any(s == "error" for s in statuses):
            return "error"
        if all(s == "supported" for s in statuses):
            return "supported"
        if any(s in {"supported", "partial"} for s in statuses):
            return "partial"
        if any(s == "unsupported" for s in statuses):
            return "unsupported"
        return statuses[0]
    if "input_modalities" in check_set:
        for mod in profile.input_modalities:
            if mod.modality == "image" and mod.source == "probed":
                return mod.status
    return "unknown"


def _build_run_summary(
    *,
    target_models: list[str],
    latest_profiles: dict[str, ModelProfile],
    sub_cases: list[dict[str, Any]],
    check_set: set[ProbeCheckName],
    completed_rounds: int,
    total_rounds: int,
) -> tuple[dict[str, Any], str]:
    """基于最新模型画像与全部子用例快照聚合结构化统计和可读摘要。"""
    probed_models = [latest_profiles[mid] for mid in target_models if mid in latest_profiles]
    tested_ids = {sc.get("model_id") for sc in sub_cases if isinstance(sc, dict)}
    tested_profiles = [p for p in probed_models if p.id in tested_ids]

    available_count = sum(1 for p in tested_profiles if p.availability.status == "available")
    unavailable_count = sum(1 for p in tested_profiles if p.availability.status == "unavailable")
    error_count = sum(1 for p in tested_profiles if p.availability.status == "error")
    tool_supported_count = sum(1 for p in tested_profiles if p.tool_calling.status == "supported")
    streaming_supported_count = sum(1 for p in tested_profiles if p.streaming.status == "supported")
    structured_output_supported_count = sum(
        1 for p in tested_profiles if p.structured_output.status in {"supported", "partial"}
    )
    vision_supported_count = sum(
        1
        for p in tested_profiles
        if any(
            m.modality == "image" and m.status == "supported" and m.source == "probed"
            for m in p.input_modalities
        )
    )

    latencies = [
        float(sc["latency_ms"])
        for sc in sub_cases
        if isinstance(sc, dict) and isinstance(sc.get("latency_ms"), (int, float))
    ]
    ttfts = [
        float(sc["ttft_ms"])
        for sc in sub_cases
        if isinstance(sc, dict) and isinstance(sc.get("ttft_ms"), (int, float))
    ]
    avg_latency_ms = round(sum(latencies) / len(latencies), 2) if latencies else None
    avg_ttft_ms = round(sum(ttfts) / len(ttfts), 2) if ttfts else None

    total_cases = len(target_models) * total_rounds
    round_detail = (
        f"（{completed_rounds}/{total_rounds} 轮，{len(sub_cases)}/{total_cases} 条用例）"
        if total_rounds > 1
        else ""
    )
    parts = [f"共探测 {len(tested_profiles)}/{len(target_models)} 个模型{round_detail}"]
    if "availability" in check_set or "output_modalities" in check_set:
        parts.append(f"可用 {available_count} 个")
        if unavailable_count:
            parts.append(f"不可用 {unavailable_count} 个")
        if error_count:
            parts.append(f"异常 {error_count} 个")
    if "tool_calling" in check_set:
        parts.append(f"支持工具调用 {tool_supported_count} 个")
    if "streaming" in check_set:
        parts.append(f"流式可用 {streaming_supported_count} 个")
    if "structured_output" in check_set:
        parts.append(f"结构化输出可用 {structured_output_supported_count} 个")
    if "input_modalities" in check_set:
        parts.append(f"支持图像输入 {vision_supported_count} 个")
    if avg_latency_ms is not None:
        parts.append(f"平均耗时 {avg_latency_ms:.0f}ms")

    message = "，".join(parts)
    summary = ModelTestRunSummary(
        tested_count=len(tested_profiles),
        total_cases=total_cases,
        completed_cases=len(sub_cases),
        available_count=available_count,
        unavailable_count=unavailable_count,
        error_count=error_count,
        tool_supported_count=tool_supported_count,
        streaming_supported_count=streaming_supported_count,
        structured_output_supported_count=structured_output_supported_count,
        vision_supported_count=vision_supported_count,
        avg_latency_ms=avg_latency_ms,
        avg_ttft_ms=avg_ttft_ms,
        completed_rounds=completed_rounds,
        total_rounds=total_rounds,
        message=message,
    )
    return summary.model_dump(mode="json"), message

"""模型元数据脱敏裁剪、类型与模态推断及初始画像构造。

职责边界：
- 仅保留白名单内的公开模型元字段，防止嵌套过深或超大字段膨胀历史快照；
- 区分供应商元数据声明与命名启发式推断，未实测维度保持 untested。
"""

import re
from typing import Any

from api_agent.llm.testing_schemas import (
    CapabilityResult,
    ModalityItem,
    ModelCategory,
    ModelProfile,
    ResolvedModelProtocol,
)

__all__ = [
    "SAFE_METADATA_KEYS",
    "_collect_modality_hints",
    "_trim_metadata_value",
    "_upsert_modality",
    "build_initial_profile",
    "extract_safe_metadata",
    "infer_modalities",
    "infer_model_category",
]

SAFE_METADATA_KEYS = (
    "id",
    "name",
    "display_name",
    "displayName",
    "object",
    "owned_by",
    "created",
    "type",
    "model_type",
    "context_length",
    "max_context_length",
    "inputTokenLimit",
    "outputTokenLimit",
    "supportedGenerationMethods",
    "architecture",
    "modalities",
    "input_modalities",
    "output_modalities",
    "supported_parameters",
    "capabilities",
)


def _trim_metadata_value(value: Any, *, depth: int = 0) -> Any:
    """对第三方模型元字段值执行深度与体积限制，避免超大或恶意嵌套膨胀历史快照。"""
    if depth >= 4:
        return None
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:500]
    if isinstance(value, list):
        return [_trim_metadata_value(item, depth=depth + 1) for item in value[:32]]
    if isinstance(value, dict):
        return {
            str(k)[:100]: _trim_metadata_value(v, depth=depth + 1)
            for k, v in list(value.items())[:32]
        }
    return str(value)[:500]


def extract_safe_metadata(raw_item: Any) -> dict[str, Any]:
    """仅保留白名单内的公开模型元字段，并限制嵌套深度与单项体积。"""
    if not isinstance(raw_item, dict):
        return {}
    return {
        key: _trim_metadata_value(raw_item[key]) for key in SAFE_METADATA_KEYS if key in raw_item
    }


def _collect_modality_hints(raw_item: dict[str, Any], field: str) -> list[str]:
    """从顶层字段、architecture 与 modalities 字典中汇总去重后的模态声明。"""
    values: list[str] = []
    direct = raw_item.get(field)
    if isinstance(direct, list):
        values.extend(str(item).lower() for item in direct)
    arch = raw_item.get("architecture")
    if isinstance(arch, dict) and isinstance(arch.get(field), list):
        values.extend(str(item).lower() for item in arch[field])
    modalities = raw_item.get("modalities")
    if isinstance(modalities, dict):
        short_key = "input" if field.startswith("input") else "output"
        if isinstance(modalities.get(short_key), list):
            values.extend(str(item).lower() for item in modalities[short_key])
    return list(dict.fromkeys(values))


def infer_model_category(model_id: str, raw_item: dict[str, Any]) -> tuple[ModelCategory, str]:
    """结合供应商元数据与常见模型命名特征识别模型类型（明确标注来源）。"""
    meta_type = str(raw_item.get("type") or raw_item.get("model_type") or "").lower().strip()
    if meta_type in {
        "chat",
        "reasoning",
        "embedding",
        "rerank",
        "image",
        "audio",
        "video",
        "moderation",
    }:
        return meta_type, "metadata"  # type: ignore[return-value]

    # Gemini /v1beta/models 元数据中的 supportedGenerationMethods
    methods = raw_item.get("supportedGenerationMethods")
    if isinstance(methods, list) and methods:
        method_set = {str(m) for m in methods}
        if "embedContent" in method_set and "generateContent" not in method_set:
            return "embedding", "metadata"
        if "generateContent" in method_set:
            lower_id = model_id.lower()
            if "thinking" in lower_id:
                return "reasoning", "inferred"
            return "chat", "metadata"

    lower = model_id.lower()
    if "rerank" in lower:
        return "rerank", "inferred"
    if any(token in lower for token in ("embed", "bge-", "text-embedding", "e5-", "gte-")):
        return "embedding", "inferred"
    if any(token in lower for token in ("moderation", "omni-moderation", "guard")):
        return "moderation", "inferred"
    if any(
        token in lower
        for token in (
            "dall-e",
            "flux",
            "imagen",
            "sdxl",
            "stable-diffusion",
            "midjourney",
            "gpt-image",
            "wanx",
            "kolors",
        )
    ):
        return "image", "inferred"
    if any(
        token in lower
        for token in (
            "whisper",
            "tts",
            "transcribe",
            "speech",
            "audio",
            "cosyvoice",
            "paraformer",
            "sensevoice",
        )
    ):
        return "audio", "inferred"
    if any(token in lower for token in ("sora", "veo", "kling", "video", "wan2.")):
        return "video", "inferred"
    if re.search(r"(?:^|[/:_-])o[134](?:$|[-_/.])", lower) or any(
        token in lower for token in ("deepseek-r1", "reasoner", "qwq", "thinking", "-r1")
    ):
        return "reasoning", "inferred"
    if any(
        token in lower
        for token in (
            "gpt",
            "claude",
            "gemini",
            "deepseek",
            "qwen",
            "llama",
            "mistral",
            "mixtral",
            "glm",
            "doubao",
            "moonshot",
            "kimi",
            "yi-",
            "ernie",
            "hunyuan",
            "hy4",
            "mimo",
            "step-",
            "minimax",
            "chat",
            "instruct",
        )
    ):
        return "chat", "inferred"
    return "unknown", "unknown"


def infer_modalities(
    model_id: str, model_type: ModelCategory, raw_item: dict[str, Any]
) -> tuple[list[ModalityItem], list[ModalityItem]]:
    """构造初始输入/输出模态清单，优先采纳供应商声明，缺失时按常见家族做保守推断。"""
    lower = model_id.lower()
    meta_in = _collect_modality_hints(raw_item, "input_modalities")
    meta_out = _collect_modality_hints(raw_item, "output_modalities")

    inputs: list[ModalityItem] = []
    outputs: list[ModalityItem] = []

    if meta_in:
        for mod in ("text", "image", "audio", "video", "file"):
            if mod in meta_in:
                inputs.append(
                    ModalityItem(
                        modality=mod,
                        status="supported",
                        source="metadata",
                        detail="来自 /models 元数据",
                    )
                )
    else:
        if model_type in {
            "chat",
            "reasoning",
            "embedding",
            "rerank",
            "image",
            "moderation",
            "unknown",
        }:
            inputs.append(
                ModalityItem(
                    modality="text", status="inferred", source="inferred", detail="按模型类型推断"
                )
            )
        if any(
            token in lower
            for token in (
                "vision",
                "-vl",
                "gpt-4o",
                "gpt-4.1",
                "gpt-4.5",
                "gemini",
                "claude-3",
                "claude-4",
                "claude-sonnet",
                "claude-opus",
                "qvq",
                "pixtral",
                "omni",
            )
        ):
            inputs.append(
                ModalityItem(
                    modality="image",
                    status="inferred",
                    source="inferred",
                    detail="命名疑似多模态，待实测",
                )
            )
        if model_type == "audio" or "omni" in lower or "gemini" in lower:
            inputs.append(
                ModalityItem(
                    modality="audio",
                    status="inferred",
                    source="inferred",
                    detail="命名疑似音频输入，待实测",
                )
            )
        if "gemini" in lower or "omni" in lower:
            inputs.append(
                ModalityItem(
                    modality="video",
                    status="inferred",
                    source="inferred",
                    detail="命名疑似视频输入，待实测",
                )
            )

    if meta_out:
        for mod in ("text", "image", "audio", "embedding", "reasoning", "json"):
            if mod in meta_out:
                outputs.append(
                    ModalityItem(
                        modality=mod,
                        status="supported",
                        source="metadata",
                        detail="来自 /models 元数据",
                    )
                )
    else:
        if model_type == "embedding":
            outputs.append(
                ModalityItem(
                    modality="embedding", status="inferred", source="inferred", detail="向量输出"
                )
            )
        elif model_type in {"rerank", "moderation"}:
            outputs.append(
                ModalityItem(
                    modality="json", status="inferred", source="inferred", detail="结构化结果输出"
                )
            )
        elif model_type == "image":
            outputs.append(
                ModalityItem(
                    modality="image", status="inferred", source="inferred", detail="图像生成输出"
                )
            )
        elif model_type == "audio":
            outputs.append(
                ModalityItem(
                    modality="audio", status="inferred", source="inferred", detail="音频/转写输出"
                )
            )
        elif model_type == "reasoning":
            outputs.append(
                ModalityItem(
                    modality="text", status="inferred", source="inferred", detail="文本输出"
                )
            )
            outputs.append(
                ModalityItem(
                    modality="reasoning", status="inferred", source="inferred", detail="推理链输出"
                )
            )
        elif model_type in {"chat", "unknown"}:
            outputs.append(
                ModalityItem(
                    modality="text", status="inferred", source="inferred", detail="文本输出"
                )
            )

    return inputs, outputs


def build_initial_profile(
    raw_item: Any, *, protocol: ResolvedModelProtocol = "openai"
) -> ModelProfile | None:
    """将 /models 列表中的单条记录标准化为初始 ModelProfile。"""
    if isinstance(raw_item, str):
        model_id = raw_item.strip()
        item_dict: dict[str, Any] = {}
    elif isinstance(raw_item, dict):
        raw_id = raw_item.get("id") or raw_item.get("name")
        model_id = raw_id.strip() if isinstance(raw_id, str) else ""
        item_dict = raw_item
    else:
        return None
    if protocol == "gemini" and model_id.startswith("models/"):
        model_id = model_id.removeprefix("models/")
    if not model_id:
        return None

    category, type_source = infer_model_category(model_id, item_dict)
    inputs, outputs = infer_modalities(model_id, category, item_dict)

    supported_params = item_dict.get("supported_parameters")
    if isinstance(supported_params, list) and any(
        str(param).lower() in {"tools", "tool_choice", "functions"} for param in supported_params
    ):
        tool_cap = CapabilityResult(
            status="inferred", source="metadata", detail="元数据声明支持 tools 参数，待实测"
        )
    else:
        tool_cap = CapabilityResult(status="untested", source="untested")

    created_raw = item_dict.get("created")
    created_val = created_raw if type(created_raw) is int else None
    owned_raw = item_dict.get("owned_by")
    owned_val = owned_raw.strip() if isinstance(owned_raw, str) and owned_raw.strip() else None
    if not owned_val and protocol == "anthropic":
        owned_val = "anthropic"
    elif not owned_val and protocol == "gemini":
        owned_val = "google"

    return ModelProfile(
        id=model_id,
        owned_by=owned_val,
        created=created_val,
        model_type=category,
        type_source=type_source,  # type: ignore[arg-type]
        availability=CapabilityResult(status="untested", source="untested"),
        tool_calling=tool_cap,
        streaming=CapabilityResult(status="untested", source="untested"),
        structured_output=CapabilityResult(status="untested", source="untested"),
        input_modalities=inputs,
        output_modalities=outputs,
        raw_metadata=extract_safe_metadata(item_dict),
    )


def _upsert_modality(items: list[ModalityItem], updated: ModalityItem) -> list[ModalityItem]:
    """以实测或更新后的模态条目替换同名项。"""
    result = [item for item in items if item.modality != updated.modality]
    result.append(updated)
    return result

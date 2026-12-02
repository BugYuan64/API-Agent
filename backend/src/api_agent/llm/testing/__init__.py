"""模型测试服务核心框架门面：多协议模型拉取、类型与模态识别、专用端点及进阶能力探测。

职责边界：
- 仅面向用户提交的 OpenAI 兼容 / Anthropic / Gemini 端点执行只读或轻量探测，不改设置库；
- 复用已保存密钥时遵循同源约束（不同 origin 绝不转发旧密钥）；
- 区分供应商元数据、命名推断与真实探测结果，未实测维度保持 untested；
- 保留包级 ``httpx`` 引用与既有兼容符号导出，保证测试 monkeypatch 与既有调用方零破坏迁移。
"""

import httpx  # noqa: F401 - 供测试 monkeypatch("api_agent.llm.testing.httpx.AsyncClient", ...)

from api_agent.llm.testing.discovery import discover_models
from api_agent.llm.testing.observation import build_probe_observation, resolve_probe_endpoint_path
from api_agent.llm.testing.orchestrator import (
    _probe_single_model,  # noqa: F401 - 兼容既有私有别名引用
    probe_models,
    probe_models_stream,
    probe_single_model,
)
from api_agent.llm.testing.probes.common import (
    _should_fallback_responses,  # noqa: F401 - 兼容既有内部引用
)
from api_agent.llm.testing.profiles import (
    build_initial_profile,
    extract_safe_metadata,  # noqa: F401 - 兼容既有内部引用
    infer_modalities,  # noqa: F401 - 兼容既有内部引用
    infer_model_category,  # noqa: F401 - 兼容既有测试引用
)
from api_agent.llm.testing.protocol import (
    build_protocol_headers,
    detect_protocol,
    normalize_base_url,
    same_origin,
)

__all__ = [
    "build_initial_profile",
    "build_probe_observation",
    "build_protocol_headers",
    "detect_protocol",
    "discover_models",
    "normalize_base_url",
    "probe_models",
    "probe_models_stream",
    "probe_single_model",
    "resolve_probe_endpoint_path",
    "same_origin",
]

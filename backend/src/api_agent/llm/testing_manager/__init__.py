"""模型测试后台执行管理器、凭证解析器与历史持久化仓储门面。

职责边界：
- ``resolve_testing_credentials`` 脱离 FastAPI Request/ApiError，统一执行 Base URL 规范化
  与同源已保存密钥复用策略；
- ``ModelTestRepository`` 负责 ``model_test_runs`` 表的读写、脱敏清洗与重启中断恢复，
  绝不落库任何明文 ``api_key``；
- ``ModelTestManager`` 参照 ``TaskManager`` / ``StreamManager`` 生命周期管理手动与 AI 多轮
  后台模型探测任务，支持轮间可中断冷却、可重连 NDJSON 实时流、主动取消与优雅停机回收。
"""

from __future__ import annotations

from api_agent.llm.testing_manager.credentials import (
    ModelTestingConfigError,
    ModelTestRunActiveError,
    resolve_testing_credentials,
)
from api_agent.llm.testing_manager.live import (
    LiveModelTestRun,
    build_case_link_block,
    status_tone,
)
from api_agent.llm.testing_manager.manager import (
    COOLDOWN_SLICE_SECONDS,
    DEFAULT_AI_BADGE,
    MAX_ACTIVE_RUNS,
    ModelTestManager,
)
from api_agent.llm.testing_manager.repository import ModelTestRepository
from api_agent.llm.testing_schemas import ModelTestAiSuiteSpec

__all__ = [
    "COOLDOWN_SLICE_SECONDS",
    "DEFAULT_AI_BADGE",
    "LiveModelTestRun",
    "MAX_ACTIVE_RUNS",
    "ModelTestAiSuiteSpec",
    "ModelTestManager",
    "ModelTestRepository",
    "ModelTestRunActiveError",
    "ModelTestingConfigError",
    "build_case_link_block",
    "resolve_testing_credentials",
    "status_tone",
]

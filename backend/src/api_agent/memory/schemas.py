"""长期记忆 Pydantic 数据契约：覆盖项目级记忆与全站唯一全局记忆的校验与脱敏边界。

职责：定义项目级偏好/问题记忆及全站唯一全局记忆（GlobalMemory）的输入输出模型、
memory_key 规范校验与标签归一化逻辑。
主要依赖：memory.models、infrastructure.api。
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import Field, JsonValue, field_validator

from api_agent.infrastructure.api import ApiInput, ApiModel, UtcDatetime
from api_agent.memory.models import (
    MemoryKind,
    MemorySourceType,
    MemoryStatus,
    MemoryTaskType,
)

MEMORY_KEY_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{1,119}$")

PREFERENCE_KEY_PRESETS: tuple[dict[str, str], ...] = (
    {
        "key": "report.failed_first",
        "label": "失败用例优先",
        "task_type": "report",
        "example": "验收总结先列失败用例，再列通过项",
    },
    {
        "key": "report.conclusion_first",
        "label": "结论先行",
        "task_type": "report",
        "example": "回复先给核心结论与风险等级，再展开细节",
    },
    {
        "key": "report.node_comparison",
        "label": "强调跨节点对比",
        "task_type": "report",
        "example": "多节点验收时优先对比同接口在不同节点的差异",
    },
    {
        "key": "case.pagination_boundary",
        "label": "分页与末页边界",
        "task_type": "case_design",
        "example": "列表接口回归优先补充空页、首页、末页与超大页码用例",
    },
    {
        "key": "case.boundary_focus",
        "label": "参数边界强化",
        "task_type": "case_design",
        "example": "设计用例时重点覆盖缺参、空值、非法类型与越界值",
    },
    {
        "key": "response.concise",
        "label": "简洁要点输出",
        "task_type": "general",
        "example": "回答保持简洁，优先用要点列表和表格展示",
    },
)


def _normalize_tags(raw: list[str] | None) -> list[str]:
    if not raw:
        return []
    cleaned: list[str] = []
    for item in raw:
        val = str(item or "").strip()[:48]
        if val and val not in cleaned:
            cleaned.append(val)
    return cleaned[:12]


class ProjectMemoryPreferenceCreate(ApiInput):
    """保存或按语义键更新一条项目测试偏好（聊天旁「记住这条」或记忆弹窗手动新增）。"""

    memory_key: str | None = Field(default=None, max_length=120)
    title: str = Field(default="", max_length=180)
    content: str = Field(min_length=1, max_length=1200)
    task_type: MemoryTaskType = "general"
    environment_id: str | None = Field(default=None, max_length=36)
    environment_name: str = Field(default="", max_length=80)
    target_url_id: str | None = Field(default=None, max_length=36)
    endpoint_key: str = Field(default="", max_length=320)
    tags: list[str] = Field(default_factory=list, max_length=12)
    source_type: MemorySourceType = "chat"
    source_run_id: str | None = Field(default=None, max_length=36)
    source_thread_id: str | None = Field(default=None, max_length=64)
    source_message_id: str | None = Field(default=None, max_length=36)
    source_excerpt: str = Field(default="", max_length=600)

    @field_validator(
        "memory_key",
        "environment_id",
        "target_url_id",
        "source_run_id",
        "source_thread_id",
        "source_message_id",
        mode="before",
    )
    @classmethod
    def _empty_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("memory_key")
    @classmethod
    def _validate_memory_key(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().lower()
        if not MEMORY_KEY_PATTERN.fullmatch(normalized):
            raise ValueError(
                "memory_key must be 2..120 lowercase chars matching [a-z0-9._-] "
                "(e.g. report.failed_first)"
            )
        return normalized

    @field_validator("tags")
    @classmethod
    def _clean_tags(cls, value: list[str]) -> list[str]:
        return _normalize_tags(value)


class ProjectMemoryFindingCreate(ApiInput):
    """从已完成的持久化验收结果收藏一条历史发现（服务端回查真实结构化证据并去重）。"""

    run_id: str = Field(min_length=1, max_length=36)
    evidence_id: str | None = Field(default=None, max_length=36)
    environment_id: str | None = Field(default=None, max_length=36)
    target_url_id: str | None = Field(default=None, max_length=36)
    endpoint_key: str | None = Field(default=None, max_length=320)
    case_id: str | None = Field(default=None, max_length=100)
    round_index: int | None = Field(default=None, ge=0, le=100)
    title: str | None = Field(default=None, max_length=180)
    content: str | None = Field(default=None, max_length=1200)
    task_type: MemoryTaskType | None = None
    tags: list[str] = Field(default_factory=list, max_length=12)

    @field_validator(
        "evidence_id",
        "environment_id",
        "target_url_id",
        "endpoint_key",
        "case_id",
        "title",
        "content",
        mode="before",
    )
    @classmethod
    def _empty_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("tags")
    @classmethod
    def _clean_tags(cls, value: list[str]) -> list[str]:
        return _normalize_tags(value)


class ProjectMemoryUpdate(ApiInput):
    """编辑已有项目记忆的内容、标题、语义键、适用任务、标签或启停状态。"""

    memory_key: str | None = Field(default=None, max_length=120)
    title: str | None = Field(default=None, max_length=180)
    content: str | None = Field(default=None, min_length=1, max_length=1200)
    task_type: MemoryTaskType | None = None
    environment_id: str | None = Field(default=None, max_length=36)
    environment_name: str | None = Field(default=None, max_length=80)
    endpoint_key: str | None = Field(default=None, max_length=320)
    tags: list[str] | None = Field(default=None, max_length=12)
    status: MemoryStatus | None = None

    @field_validator("memory_key", "environment_id", mode="before")
    @classmethod
    def _empty_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("memory_key")
    @classmethod
    def _validate_memory_key(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().lower()
        if not MEMORY_KEY_PATTERN.fullmatch(normalized):
            raise ValueError("memory_key must be 2..120 lowercase chars matching [a-z0-9._-]")
        return normalized

    @field_validator("tags")
    @classmethod
    def _clean_tags(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return _normalize_tags(value)


class ProjectMemoryResponse(ApiModel):
    """单条项目记忆公开视图（含适用范围、来源证据快照、状态与更新时间）。"""

    id: str
    project_id: str
    kind: MemoryKind
    memory_key: str | None = None
    dedupe_key: str | None = None
    title: str = ""
    content: str
    task_type: MemoryTaskType = "general"
    environment_id: str | None = None
    environment_name: str = ""
    target_url_id: str | None = None
    target_label: str = ""
    target_url: str = ""
    endpoint_key: str = ""
    catalog_version: int | None = None
    scope_json: dict[str, JsonValue] = Field(default_factory=dict)
    source_type: MemorySourceType = "chat"
    source_run_id: str | None = None
    source_evidence_id: str | None = None
    source_thread_id: str | None = None
    source_message_id: str | None = None
    source_json: dict[str, JsonValue] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    status: MemoryStatus = "active"
    observed_at: UtcDatetime | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime
    deduplicated: bool = False


class ProjectMemoryListResponse(ApiModel):
    """项目记忆列表响应及预设偏好键元数据。"""

    project_id: str
    total: int
    active_count: int
    items: list[ProjectMemoryResponse] = Field(default_factory=list)
    preference_presets: list[dict[str, str]] = Field(
        default_factory=lambda: [dict(item) for item in PREFERENCE_KEY_PRESETS]
    )


GlobalMemoryCategory = Literal["preference", "style", "testing", "report", "general"]


class GlobalMemoryCreate(ApiInput):
    """创建或按语义键更新全局唯一记忆。"""

    title: str = Field(default="", max_length=180)
    content: str = Field(min_length=1, max_length=1200)
    memory_key: str | None = Field(default=None, max_length=120)
    category: GlobalMemoryCategory = "preference"
    source_scope: str = Field(default="manual", max_length=32)
    tags: list[str] = Field(default_factory=list, max_length=12)

    @field_validator("memory_key", mode="before")
    @classmethod
    def _clean_memory_key(cls, value: Any) -> str | None:
        if value is None:
            return None
        cleaned = str(value).strip().lower()
        if not cleaned:
            return None
        if not MEMORY_KEY_PATTERN.fullmatch(cleaned):
            return None
        return cleaned

    @field_validator("tags")
    @classmethod
    def _clean_global_tags(cls, value: list[str]) -> list[str]:
        return _normalize_tags(value)


class GlobalMemoryUpdate(ApiInput):
    """编辑全局唯一记忆的标题、内容、分类、标签或启停状态。"""

    title: str | None = Field(default=None, max_length=180)
    content: str | None = Field(default=None, min_length=1, max_length=1200)
    memory_key: str | None = Field(default=None, max_length=120)
    category: GlobalMemoryCategory | None = None
    tags: list[str] | None = Field(default=None, max_length=12)
    status: MemoryStatus | None = None

    @field_validator("memory_key", mode="before")
    @classmethod
    def _clean_global_update_memory_key(cls, value: Any) -> str | None:
        """校验更新后的记忆键格式与创建接口保持一致，非法格式回退为空并触发自动推导。"""
        if value is None:
            return None
        cleaned = str(value).strip().lower()
        if not cleaned or not MEMORY_KEY_PATTERN.fullmatch(cleaned):
            return None
        return cleaned

    @field_validator("tags")
    @classmethod
    def _clean_global_update_tags(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return _normalize_tags(value)


class GlobalMemoryResponse(ApiModel):
    """单条全局唯一记忆响应。"""

    id: str
    kind: str = "preference"
    memory_key: str | None = None
    dedupe_key: str
    title: str = ""
    content: str
    category: str = "preference"
    source_scope: str = "manual"
    tags: list[str] = Field(default_factory=list)
    status: MemoryStatus = "active"
    created_at: UtcDatetime
    updated_at: UtcDatetime
    deduplicated: bool = False


class GlobalMemoryListResponse(ApiModel):
    """全局唯一记忆列表响应。"""

    total: int
    active_count: int
    items: list[GlobalMemoryResponse] = Field(default_factory=list)
    preference_presets: list[dict[str, str]] = Field(
        default_factory=lambda: [dict(item) for item in PREFERENCE_KEY_PRESETS]
    )


__all__ = [
    "GlobalMemoryCategory",
    "GlobalMemoryCreate",
    "GlobalMemoryListResponse",
    "GlobalMemoryResponse",
    "GlobalMemoryUpdate",
    "PREFERENCE_KEY_PRESETS",
    "ProjectMemoryFindingCreate",
    "ProjectMemoryListResponse",
    "ProjectMemoryPreferenceCreate",
    "ProjectMemoryResponse",
    "ProjectMemoryUpdate",
]

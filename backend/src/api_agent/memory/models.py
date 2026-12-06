"""SQLite ORM model for project-scoped long-term memories (preferences and acceptance findings).

模块职责：
- 持久化项目工作台小 Y 的两类长期记忆：用户明确确认的测试偏好（``preference``）
  与关联结构化验收运行/证据的历史发现（``finding``）；
- 通过 ``project_id`` 严格执行本地实例内的项目隔离，并用 ``dedupe_key`` 保障
  偏好按语义键更新、历史发现按证据引用去重。

边界与依赖：
- 仅依赖公共 ORM 基类 ``Base``、``IdMixin``、``CreatedAtMixin`` 与 ``utc_now``；
- 删除项目时级联删除其全部记忆；删除环境、目标 URL 或验收运行时仅置空关联外键，
  保留快照字段以便历史记录继续可读与可清理。
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from api_agent.infrastructure.orm import Base, CreatedAtMixin, IdMixin, utc_now

MemoryKind = Literal["preference", "finding"]
MemoryStatus = Literal["active", "archived"]
MemoryTaskType = Literal["general", "report", "case_design", "execution", "debugging"]
MemorySourceType = Literal["chat", "acceptance_finding", "manual"]

VALID_MEMORY_KINDS: frozenset[str] = frozenset({"preference", "finding"})
VALID_MEMORY_STATUSES: frozenset[str] = frozenset({"active", "archived"})
VALID_MEMORY_TASK_TYPES: frozenset[str] = frozenset(
    {"general", "report", "case_design", "execution", "debugging"}
)
VALID_MEMORY_SOURCE_TYPES: frozenset[str] = frozenset({"chat", "acceptance_finding", "manual"})


class ProjectMemory(IdMixin, CreatedAtMixin, Base):
    """项目工作台小 Y 的单条项目级长期记忆。

    设计要点：
    - ``kind='preference'`` 通过稳定语义键（如 ``report.failed_first``）派生 ``dedupe_key``，
      同一偏好重复保存或改写时原地更新，仅保留一条生效值；
    - ``kind='finding'`` 由服务端依据已落库的验收运行与断言证据生成 ``dedupe_key``，
      并固化观测时间、环境、目标节点、``endpoint_key``、目录版本及不可变来源摘要。
    """

    __tablename__ = "project_memories"

    project_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    kind: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    memory_key: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    dedupe_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    title: Mapped[str] = mapped_column(String(180), nullable=False, default="", server_default="")
    content: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")

    # 适用范围字段（高频筛选维度建独立列，其余扩展信息落入 scope_json）
    task_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="general", server_default="general", index=True
    )
    environment_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("environments.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    environment_name: Mapped[str] = mapped_column(
        String(80), nullable=False, default="", server_default=""
    )
    target_url_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("project_target_urls.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    target_label: Mapped[str] = mapped_column(
        String(160), nullable=False, default="", server_default=""
    )
    target_url: Mapped[str] = mapped_column(
        String(500), nullable=False, default="", server_default=""
    )
    endpoint_key: Mapped[str] = mapped_column(
        String(320), nullable=False, default="", server_default="", index=True
    )
    catalog_version: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    scope_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    # 来源与证据溯源
    source_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="chat", server_default="chat"
    )
    source_run_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("acceptance_runs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    source_evidence_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("acceptance_evidence.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    source_thread_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_message_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    source_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    tags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="active", server_default="active", index=True
    )
    observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        server_default=func.now(),
        nullable=False,
    )

    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "kind",
            "dedupe_key",
            name="uq_project_memories_project_kind_dedupe",
        ),
        Index("ix_project_memories_project_status_kind", "project_id", "status", "kind"),
        Index("ix_project_memories_project_endpoint", "project_id", "endpoint_key"),
    )


class GlobalMemory(IdMixin, CreatedAtMixin, Base):
    """全局唯一的 Agent 长期记忆表（跨全部测试页共享，无项目隔离）。

    设计要点：
    - 记忆代表用户个人的长期偏好、风格与通用指令（例如「我喜欢失败项置顶」「以后都输出精简表格」）；
    - 通过全局唯一 ``dedupe_key`` 保证同类偏好不重复，用户修改或再次表达时原地更新；
    - 项目级配置（如允许写入、测试账号、JWT）归属 ``project_configs``，严禁混入全局记忆。
    """

    __tablename__ = "global_memories"

    kind: Mapped[str] = mapped_column(
        String(24), nullable=False, default="preference", server_default="preference", index=True
    )
    memory_key: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    dedupe_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(180), nullable=False, default="", server_default="")
    content: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    category: Mapped[str] = mapped_column(
        String(32), nullable=False, default="preference", server_default="preference", index=True
    )
    source_scope: Mapped[str] = mapped_column(
        String(32), nullable=False, default="manual", server_default="manual", index=True
    )
    tags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="active", server_default="active", index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        server_default=func.now(),
        nullable=False,
    )

    __table_args__ = (Index("ix_global_memories_status_category", "status", "category"),)

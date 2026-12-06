"""Append-only API catalog versions and per-service multi-URL targets."""

from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from api_agent.infrastructure.orm import Base, CreatedAtMixin, IdMixin, utc_now


class ProjectCatalogVersion(IdMixin, CreatedAtMixin, Base):
    """项目下的不可变接口目录版本（只追加不覆盖）。

    作用：把 OpenAPI/Swagger 文档导入与本机源码目录静态扫描收敛为同一套
    规范接口目录，按版本号递增保存，确保重新导入不破坏历史验收报告的依据。
    """

    __tablename__ = "project_catalog_versions"

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    source_type: Mapped[str] = mapped_column(String(24), default="openapi")
    source_label: Mapped[str] = mapped_column(String(255), default="")
    source_sha256: Mapped[str] = mapped_column(String(64), default="")
    title: Mapped[str] = mapped_column(String(160), default="")
    server_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    endpoint_count: Mapped[int] = mapped_column(Integer, default=0)
    pending_review_count: Mapped[int] = mapped_column(Integer, default=0)
    endpoints: Mapped[list[dict]] = mapped_column(JSON, default=list)
    diff_summary: Mapped[dict] = mapped_column(JSON, default=dict)
    warnings: Mapped[list[str]] = mapped_column(JSON, default=list)
    security_findings: Mapped[list[dict]] = mapped_column(JSON, default=list)
    raw_meta: Mapped[dict] = mapped_column(JSON, default=dict)

    __table_args__ = (UniqueConstraint("project_id", "version"),)


class ProjectTargetUrl(IdMixin, CreatedAtMixin, Base):
    """项目内“服务 ↔ 多个目标运行 URL”映射表。

    作用：打破传统单环境单 origin 限制，支持同一服务配置多个节点 URL
    （如订单节点 A、节点 B）以及同时管理多个服务；当目录识别到服务接口但尚无运行基址时，
    ``base_url`` 为 ``None``（前端呈现为「待绑定」），填好地址后即可参与勾选与多 URL 批量测试。
    """

    __tablename__ = "project_target_urls"

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    service_key: Mapped[str] = mapped_column(String(120), default="default", index=True)
    service_name: Mapped[str] = mapped_column(String(160), default="默认服务")
    label: Mapped[str] = mapped_column(String(160), default="默认节点")
    base_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    selected: Mapped[bool] = mapped_column(Boolean, default=False)
    auth_ref: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

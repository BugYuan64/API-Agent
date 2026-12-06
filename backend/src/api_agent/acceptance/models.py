"""SQLite ORM models for project cases, scenarios, test profiles, and acceptance runs."""

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from api_agent.infrastructure.orm import Base, CreatedAtMixin, IdMixin, utc_now


class ProjectCase(IdMixin, CreatedAtMixin, Base):
    """归属于项目接口的已保存测试用例（支持草稿审核、分类标签与版本演进）。

    边界：每次修改都会递增 ``version`` 并在 ``project_case_versions`` 保留只读快照，
    保证历史验收报告永远按当时的用例版本回看。
    """

    __tablename__ = "project_cases"

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    catalog_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("project_catalog_versions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    endpoint_key: Mapped[str] = mapped_column(String(320), index=True)
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(32), default="functional", index=True)
    approval_status: Mapped[str] = mapped_column(String(24), default="approved", index=True)
    basis: Mapped[str] = mapped_column(String(24), default="manual")
    rationale: Mapped[str] = mapped_column(Text, default="")
    source_quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)
    review_reason: Mapped[str] = mapped_column(String(500), default="")
    request_spec: Mapped[dict] = mapped_column(JSON, default=dict)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class ProjectCaseVersion(IdMixin, CreatedAtMixin, Base):
    """项目用例的不可变历史版本快照，供验收任务冻结与历史回看使用。"""

    __tablename__ = "project_case_versions"

    case_id: Mapped[str] = mapped_column(
        ForeignKey("project_cases.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(160))
    category: Mapped[str] = mapped_column(String(32))
    approval_status: Mapped[str] = mapped_column(String(24))
    basis: Mapped[str] = mapped_column(String(24))
    rationale: Mapped[str] = mapped_column(Text, default="")
    request_spec: Mapped[dict] = mapped_column(JSON, default=dict)

    __table_args__ = (UniqueConstraint("case_id", "version"),)


class ProjectScenario(IdMixin, CreatedAtMixin, Base):
    """项目下的多步骤业务场景（携带会话变量、步骤提取与依赖链）。"""

    __tablename__ = "project_scenarios"

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    catalog_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("project_catalog_versions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text, default="")
    categories: Mapped[list[str]] = mapped_column(JSON, default=list)
    version: Mapped[int] = mapped_column(Integer, default=1)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)
    review_reason: Mapped[str] = mapped_column(String(500), default="")
    variables: Mapped[dict] = mapped_column(JSON, default=dict)
    steps: Mapped[list[dict]] = mapped_column(JSON, default=list)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class ProjectScenarioVersion(IdMixin, CreatedAtMixin, Base):
    """业务场景的不可变历史版本快照。"""

    __tablename__ = "project_scenario_versions"

    scenario_id: Mapped[str] = mapped_column(
        ForeignKey("project_scenarios.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(160))
    categories: Mapped[list[str]] = mapped_column(JSON, default=list)
    variables: Mapped[dict] = mapped_column(JSON, default=dict)
    steps: Mapped[list[dict]] = mapped_column(JSON, default=list)

    __table_args__ = (UniqueConstraint("scenario_id", "version"),)


class ProjectTestProfile(IdMixin, CreatedAtMixin, Base):
    """项目在指定环境下的扩展测试配置（鉴权矩阵、只读库验证器、依赖替身与性能基线）。

    安全边界：仅保存环境变量名引用、只读 SQL/路径与非秘密阈值，绝不落盘明文密码或 Token。
    """

    __tablename__ = "project_test_profiles"

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    environment_id: Mapped[str | None] = mapped_column(
        ForeignKey("environments.id", ondelete="CASCADE"), nullable=True, index=True
    )
    auth_matrix: Mapped[list[dict]] = mapped_column(JSON, default=list)
    db_validators: Mapped[list[dict]] = mapped_column(JSON, default=list)
    fault_stubs: Mapped[list[dict]] = mapped_column(JSON, default=list)
    perf_config: Mapped[dict] = mapped_column(JSON, default=dict)
    security_rules: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

    __table_args__ = (UniqueConstraint("project_id", "environment_id"),)


class AcceptanceRun(IdMixin, CreatedAtMixin, Base):
    """冻结配置的一次自动化验收任务及其确定性裁定报告。"""

    __tablename__ = "acceptance_runs"

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(180), default="")
    catalog_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("project_catalog_versions.id", ondelete="SET NULL"), nullable=True
    )
    catalog_version: Mapped[int] = mapped_column(Integer, default=1)
    baseline_catalog_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    environment_id: Mapped[str | None] = mapped_column(
        ForeignKey("environments.id", ondelete="SET NULL"), nullable=True
    )
    environment_name: Mapped[str] = mapped_column(String(80), default="")
    environment_version: Mapped[int] = mapped_column(Integer, default=1)
    engine: Mapped[str] = mapped_column(String(40), default="native")
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    verdict: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    stop_reason: Mapped[str | None] = mapped_column(String(80), nullable=True)
    categories: Mapped[list[str]] = mapped_column(JSON, default=list)
    required_categories: Mapped[list[str]] = mapped_column(JSON, default=list)
    frozen_config: Mapped[dict] = mapped_column(JSON, default=dict)
    coverage_matrix: Mapped[list[dict]] = mapped_column(JSON, default=list)
    missing_evidence: Mapped[list[dict]] = mapped_column(JSON, default=list)
    summary_metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    performance_report: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    compatibility_report: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    security_report: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    commentary: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    budget_usage: Mapped[dict] = mapped_column(JSON, default=dict)
    events: Mapped[list[dict]] = mapped_column(JSON, default=list)
    url_summaries: Mapped[list[dict]] = mapped_column(JSON, default=list)
    applied_skills: Mapped[list[dict]] = mapped_column(JSON, default=list)
    duration_ms: Mapped[float] = mapped_column(Float, default=0.0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AcceptanceRound(IdMixin, CreatedAtMixin, Base):
    """验收任务中的单轮执行记录（首轮冻结计划、Agent 补测或专项执行器轮次）。"""

    __tablename__ = "acceptance_rounds"

    run_id: Mapped[str] = mapped_column(
        ForeignKey("acceptance_runs.id", ondelete="CASCADE"), index=True
    )
    round_index: Mapped[int] = mapped_column(Integer, default=0)
    kind: Mapped[str] = mapped_column(String(32), default="initial_frozen")
    trigger_reason: Mapped[str] = mapped_column(Text, default="")
    target_expectation: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(24), default="completed")
    plan_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    executions: Mapped[list[dict]] = mapped_column(JSON, default=list)
    diagnosis: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    adaptation: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    duration_ms: Mapped[float] = mapped_column(Float, default=0.0)

    __table_args__ = (UniqueConstraint("run_id", "round_index"),)


class AcceptanceEvidence(IdMixin, CreatedAtMixin, Base):
    """可精确追溯到轮次、用例版本、请求与断言的脱敏观测证据。"""

    __tablename__ = "acceptance_evidence"

    run_id: Mapped[str] = mapped_column(
        ForeignKey("acceptance_runs.id", ondelete="CASCADE"), index=True
    )
    round_index: Mapped[int] = mapped_column(Integer, default=0)
    evidence_key: Mapped[str] = mapped_column(String(160), index=True)
    target_url_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    target_url: Mapped[str] = mapped_column(String(500), default="")
    service_key: Mapped[str] = mapped_column(String(120), default="")
    service_name: Mapped[str] = mapped_column(String(160), default="")
    target_label: Mapped[str] = mapped_column(String(160), default="")
    target_type: Mapped[str] = mapped_column(String(20), default="endpoint")
    target_key: Mapped[str] = mapped_column(String(320), index=True)
    category: Mapped[str] = mapped_column(String(32), index=True)
    case_id: Mapped[str] = mapped_column(String(100), default="")
    case_version: Mapped[int] = mapped_column(Integer, default=1)
    case_name: Mapped[str] = mapped_column(String(180), default="")
    assertion_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kind: Mapped[str] = mapped_column(String(48), default="status")
    pointer: Mapped[str] = mapped_column(String(250), default="")
    expected: Mapped[object | None] = mapped_column(JSON, nullable=True)
    actual: Mapped[object | None] = mapped_column(JSON, nullable=True)
    actual_present: Mapped[bool] = mapped_column(Boolean, default=False)
    actual_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    error_kind: Mapped[str | None] = mapped_column(String(64), nullable=True)
    message: Mapped[str] = mapped_column(Text, default="")


class TestSkill(IdMixin, CreatedAtMixin, Base):
    """小T 使用的系统测试 Skill 与项目专属测试 Skill。

    边界：小T 的身份和职责固定写在 Agent 系统提示词里，
    而测试边界、覆盖要点、补测条件与业务测试方法由生效的 System/Project Skill 提供，
    并在每次多 URL 运行启动时冻结快照进入报告。
    """

    __tablename__ = "test_skills"

    scope: Mapped[str] = mapped_column(String(20), default="system", index=True)
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True
    )
    slug: Mapped[str] = mapped_column(String(120), default="")
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(String(500), default="")
    content: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class ProjectSkillBinding(IdMixin, CreatedAtMixin, Base):
    """项目与生效测试 Skill 的绑定关系表（项目可保存多个 Skill，同时最多 1 个生效）。"""

    __tablename__ = "project_skill_bindings"

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    skill_id: Mapped[str] = mapped_column(
        ForeignKey("test_skills.id", ondelete="CASCADE"), index=True
    )

    __table_args__ = (UniqueConstraint("project_id", "skill_id"),)

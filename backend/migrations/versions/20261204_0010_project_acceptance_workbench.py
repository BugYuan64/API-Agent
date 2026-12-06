"""Add project catalog versions, versioned cases/scenarios, test profiles, and acceptance runs.

Revision ID: 20261204_0010
Revises: 20261202_0009
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261204_0010"
down_revision: str | Sequence[str] | None = "20261202_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """新增项目接口目录版本、版本化用例与业务场景、测试环境扩展配置及自动验收任务表。"""
    op.create_table(
        "project_catalog_versions",
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("source_type", sa.String(length=24), nullable=False, server_default="openapi"),
        sa.Column("source_label", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("source_sha256", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("title", sa.String(length=160), nullable=False, server_default=""),
        sa.Column("server_url", sa.String(length=500), nullable=True),
        sa.Column("endpoint_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("pending_review_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("endpoints", sa.JSON(), nullable=False),
        sa.Column("diff_summary", sa.JSON(), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("security_findings", sa.JSON(), nullable=False),
        sa.Column("raw_meta", sa.JSON(), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "version", name="uq_project_catalog_version"),
    )
    op.create_index(
        "ix_project_catalog_versions_project_id",
        "project_catalog_versions",
        ["project_id", "version"],
    )

    op.create_table(
        "project_cases",
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("catalog_version_id", sa.String(length=36), nullable=True),
        sa.Column("endpoint_key", sa.String(length=320), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("category", sa.String(length=32), nullable=False, server_default="functional"),
        sa.Column(
            "approval_status", sa.String(length=24), nullable=False, server_default="approved"
        ),
        sa.Column("basis", sa.String(length=24), nullable=False, server_default="manual"),
        sa.Column("rationale", sa.Text(), nullable=False, server_default=""),
        sa.Column("source_quote", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("needs_review", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("review_reason", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("request_spec", sa.JSON(), nullable=False),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["catalog_version_id"], ["project_catalog_versions.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_project_cases_project_endpoint",
        "project_cases",
        ["project_id", "endpoint_key"],
    )
    op.create_index("ix_project_cases_category", "project_cases", ["project_id", "category"])
    op.create_index("ix_project_cases_approval", "project_cases", ["project_id", "approval_status"])

    op.create_table(
        "project_case_versions",
        sa.Column("case_id", sa.String(length=36), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("approval_status", sa.String(length=24), nullable=False),
        sa.Column("basis", sa.String(length=24), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False, server_default=""),
        sa.Column("request_spec", sa.JSON(), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["case_id"], ["project_cases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("case_id", "version", name="uq_project_case_version"),
    )
    op.create_index("ix_project_case_versions_case_id", "project_case_versions", ["case_id"])

    op.create_table(
        "project_scenarios",
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("catalog_version_id", sa.String(length=36), nullable=True),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("categories", sa.JSON(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("needs_review", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("review_reason", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("variables", sa.JSON(), nullable=False),
        sa.Column("steps", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["catalog_version_id"], ["project_catalog_versions.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_project_scenarios_project_id", "project_scenarios", ["project_id"])

    op.create_table(
        "project_scenario_versions",
        sa.Column("scenario_id", sa.String(length=36), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("categories", sa.JSON(), nullable=False),
        sa.Column("variables", sa.JSON(), nullable=False),
        sa.Column("steps", sa.JSON(), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["scenario_id"], ["project_scenarios.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scenario_id", "version", name="uq_project_scenario_version"),
    )
    op.create_index(
        "ix_project_scenario_versions_scenario_id", "project_scenario_versions", ["scenario_id"]
    )

    op.create_table(
        "project_test_profiles",
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("environment_id", sa.String(length=36), nullable=True),
        sa.Column("auth_matrix", sa.JSON(), nullable=False),
        sa.Column("db_validators", sa.JSON(), nullable=False),
        sa.Column("fault_stubs", sa.JSON(), nullable=False),
        sa.Column("perf_config", sa.JSON(), nullable=False),
        sa.Column("security_rules", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["environment_id"], ["environments.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "environment_id", name="uq_project_env_profile"),
    )
    op.create_index("ix_project_test_profiles_project_id", "project_test_profiles", ["project_id"])

    op.create_table(
        "acceptance_runs",
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=180), nullable=False, server_default=""),
        sa.Column("catalog_version_id", sa.String(length=36), nullable=True),
        sa.Column("catalog_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("baseline_catalog_version", sa.Integer(), nullable=True),
        sa.Column("environment_id", sa.String(length=36), nullable=True),
        sa.Column("environment_name", sa.String(length=80), nullable=False, server_default=""),
        sa.Column("environment_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("engine", sa.String(length=40), nullable=False, server_default="native"),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="queued"),
        sa.Column("verdict", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("stop_reason", sa.String(length=80), nullable=True),
        sa.Column("categories", sa.JSON(), nullable=False),
        sa.Column("required_categories", sa.JSON(), nullable=False),
        sa.Column("frozen_config", sa.JSON(), nullable=False),
        sa.Column("coverage_matrix", sa.JSON(), nullable=False),
        sa.Column("missing_evidence", sa.JSON(), nullable=False),
        sa.Column("summary_metrics", sa.JSON(), nullable=False),
        sa.Column("performance_report", sa.JSON(), nullable=True),
        sa.Column("compatibility_report", sa.JSON(), nullable=True),
        sa.Column("security_report", sa.JSON(), nullable=True),
        sa.Column("commentary", sa.JSON(), nullable=True),
        sa.Column("budget_usage", sa.JSON(), nullable=False),
        sa.Column("events", sa.JSON(), nullable=False),
        sa.Column("duration_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["catalog_version_id"], ["project_catalog_versions.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["environment_id"], ["environments.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_acceptance_runs_project_created",
        "acceptance_runs",
        ["project_id", "created_at", "id"],
    )
    op.create_index("ix_acceptance_runs_status", "acceptance_runs", ["status"])

    op.create_table(
        "acceptance_rounds",
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("round_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("kind", sa.String(length=32), nullable=False, server_default="initial_frozen"),
        sa.Column("trigger_reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("target_expectation", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="completed"),
        sa.Column("plan_snapshot", sa.JSON(), nullable=False),
        sa.Column("executions", sa.JSON(), nullable=False),
        sa.Column("diagnosis", sa.JSON(), nullable=True),
        sa.Column("adaptation", sa.JSON(), nullable=True),
        sa.Column("duration_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["run_id"], ["acceptance_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "round_index", name="uq_acceptance_round_index"),
    )
    op.create_index("ix_acceptance_rounds_run_id", "acceptance_rounds", ["run_id", "round_index"])

    op.create_table(
        "acceptance_evidence",
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("round_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("evidence_key", sa.String(length=160), nullable=False),
        sa.Column("target_type", sa.String(length=20), nullable=False, server_default="endpoint"),
        sa.Column("target_key", sa.String(length=320), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("case_id", sa.String(length=100), nullable=False, server_default=""),
        sa.Column("case_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("case_name", sa.String(length=180), nullable=False, server_default=""),
        sa.Column("assertion_index", sa.Integer(), nullable=True),
        sa.Column("kind", sa.String(length=48), nullable=False, server_default="status"),
        sa.Column("pointer", sa.String(length=250), nullable=False, server_default=""),
        sa.Column("expected", sa.JSON(), nullable=True),
        sa.Column("actual", sa.JSON(), nullable=True),
        sa.Column("actual_present", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("actual_type", sa.String(length=32), nullable=True),
        sa.Column("passed", sa.Boolean(), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("error_kind", sa.String(length=64), nullable=True),
        sa.Column("message", sa.Text(), nullable=False, server_default=""),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["run_id"], ["acceptance_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_acceptance_evidence_run_round",
        "acceptance_evidence",
        ["run_id", "round_index", "category"],
    )
    op.create_index(
        "ix_acceptance_evidence_run_target",
        "acceptance_evidence",
        ["run_id", "target_key"],
    )


def downgrade() -> None:
    """按外键依赖逆序删除自动验收工作台新增的数据表。"""
    for table in (
        "acceptance_evidence",
        "acceptance_rounds",
        "acceptance_runs",
        "project_test_profiles",
        "project_scenario_versions",
        "project_scenarios",
        "project_case_versions",
        "project_cases",
        "project_catalog_versions",
    ):
        op.drop_table(table)

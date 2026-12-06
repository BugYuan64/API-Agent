"""Add project_memories table for workbench project-level long-term memory.

Revision ID: 20261205_0012
Revises: 20261204_0011
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261205_0012"
down_revision: str | Sequence[str] | None = "20261204_0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """新增 project_memories 表及去重/范围查询索引，支持项目偏好与验收发现长期记忆。"""
    op.create_table(
        "project_memories",
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("memory_key", sa.String(length=160), nullable=True),
        sa.Column("dedupe_key", sa.String(length=255), nullable=True),
        sa.Column("title", sa.String(length=180), nullable=False, server_default=""),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        sa.Column("task_type", sa.String(length=32), nullable=False, server_default="general"),
        sa.Column("environment_id", sa.String(length=36), nullable=True),
        sa.Column("environment_name", sa.String(length=80), nullable=False, server_default=""),
        sa.Column("target_url_id", sa.String(length=36), nullable=True),
        sa.Column("target_label", sa.String(length=160), nullable=False, server_default=""),
        sa.Column("target_url", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("endpoint_key", sa.String(length=320), nullable=False, server_default=""),
        sa.Column("catalog_version", sa.Integer(), nullable=True),
        sa.Column("scope_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("source_type", sa.String(length=32), nullable=False, server_default="chat"),
        sa.Column("source_run_id", sa.String(length=36), nullable=True),
        sa.Column("source_evidence_id", sa.String(length=36), nullable=True),
        sa.Column("source_thread_id", sa.String(length=64), nullable=True),
        sa.Column("source_message_id", sa.String(length=36), nullable=True),
        sa.Column("source_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("tags", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="active"),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["environment_id"], ["environments.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["target_url_id"], ["project_target_urls.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["source_run_id"], ["acceptance_runs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["source_evidence_id"], ["acceptance_evidence.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id",
            "kind",
            "dedupe_key",
            name="uq_project_memories_project_kind_dedupe",
        ),
    )
    op.create_index("ix_project_memories_project_id", "project_memories", ["project_id"])
    op.create_index("ix_project_memories_kind", "project_memories", ["kind"])
    op.create_index("ix_project_memories_memory_key", "project_memories", ["memory_key"])
    op.create_index("ix_project_memories_task_type", "project_memories", ["task_type"])
    op.create_index("ix_project_memories_environment_id", "project_memories", ["environment_id"])
    op.create_index("ix_project_memories_target_url_id", "project_memories", ["target_url_id"])
    op.create_index("ix_project_memories_endpoint_key", "project_memories", ["endpoint_key"])
    op.create_index("ix_project_memories_catalog_version", "project_memories", ["catalog_version"])
    op.create_index("ix_project_memories_source_run_id", "project_memories", ["source_run_id"])
    op.create_index(
        "ix_project_memories_source_evidence_id", "project_memories", ["source_evidence_id"]
    )
    op.create_index("ix_project_memories_status", "project_memories", ["status"])
    op.create_index(
        "ix_project_memories_project_status_kind",
        "project_memories",
        ["project_id", "status", "kind"],
    )
    op.create_index(
        "ix_project_memories_project_endpoint",
        "project_memories",
        ["project_id", "endpoint_key"],
    )


def downgrade() -> None:
    """回滚 project_memories 表及其全部索引。"""
    op.drop_index("ix_project_memories_project_endpoint", table_name="project_memories")
    op.drop_index("ix_project_memories_project_status_kind", table_name="project_memories")
    op.drop_index("ix_project_memories_status", table_name="project_memories")
    op.drop_index("ix_project_memories_source_evidence_id", table_name="project_memories")
    op.drop_index("ix_project_memories_source_run_id", table_name="project_memories")
    op.drop_index("ix_project_memories_catalog_version", table_name="project_memories")
    op.drop_index("ix_project_memories_endpoint_key", table_name="project_memories")
    op.drop_index("ix_project_memories_target_url_id", table_name="project_memories")
    op.drop_index("ix_project_memories_environment_id", table_name="project_memories")
    op.drop_index("ix_project_memories_task_type", table_name="project_memories")
    op.drop_index("ix_project_memories_memory_key", table_name="project_memories")
    op.drop_index("ix_project_memories_kind", table_name="project_memories")
    op.drop_index("ix_project_memories_project_id", table_name="project_memories")
    op.drop_table("project_memories")

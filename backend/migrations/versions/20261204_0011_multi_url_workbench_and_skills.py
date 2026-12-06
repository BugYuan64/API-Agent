"""Add project_target_urls, test_skills, project_skill_bindings, and multi-URL acceptance columns.

Revision ID: 20261204_0011
Revises: 20261204_0010
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261204_0011"
down_revision: str | Sequence[str] | None = "20261204_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """新增多服务多目标 URL 映射表、测试 Skill 与绑定表，并扩展验收任务/证据的逐 URL 溯源字段。"""
    op.create_table(
        "project_target_urls",
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("service_key", sa.String(length=120), nullable=False, server_default="default"),
        sa.Column("service_name", sa.String(length=160), nullable=False, server_default="默认服务"),
        sa.Column("label", sa.String(length=160), nullable=False, server_default="默认节点"),
        sa.Column("base_url", sa.String(length=500), nullable=True),
        sa.Column("selected", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("auth_ref", sa.JSON(), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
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
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_project_target_urls_project_id", "project_target_urls", ["project_id"])
    op.create_index("ix_project_target_urls_service_key", "project_target_urls", ["service_key"])

    op.create_table(
        "test_skills",
        sa.Column("scope", sa.String(length=20), nullable=False, server_default="system"),
        sa.Column("project_id", sa.String(length=36), nullable=True),
        sa.Column("slug", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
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
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_test_skills_scope", "test_skills", ["scope"])
    op.create_index("ix_test_skills_project_id", "test_skills", ["project_id"])

    op.create_table(
        "project_skill_bindings",
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("skill_id", sa.String(length=36), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["skill_id"], ["test_skills.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "skill_id"),
    )
    op.create_index(
        "ix_project_skill_bindings_project_id",
        "project_skill_bindings",
        ["project_id"],
    )
    op.create_index("ix_project_skill_bindings_skill_id", "project_skill_bindings", ["skill_id"])

    with op.batch_alter_table("acceptance_runs") as batch_op:
        batch_op.add_column(
            sa.Column("url_summaries", sa.JSON(), nullable=False, server_default="[]")
        )
        batch_op.add_column(
            sa.Column("applied_skills", sa.JSON(), nullable=False, server_default="[]")
        )

    with op.batch_alter_table("acceptance_evidence") as batch_op:
        batch_op.add_column(sa.Column("target_url_id", sa.String(length=36), nullable=True))
        batch_op.add_column(
            sa.Column("target_url", sa.String(length=500), nullable=False, server_default="")
        )
        batch_op.add_column(
            sa.Column("service_key", sa.String(length=120), nullable=False, server_default="")
        )
        batch_op.add_column(
            sa.Column("service_name", sa.String(length=160), nullable=False, server_default="")
        )
        batch_op.add_column(
            sa.Column("target_label", sa.String(length=160), nullable=False, server_default="")
        )
        batch_op.create_index("ix_acceptance_evidence_target_url_id", ["target_url_id"])


def downgrade() -> None:
    """回滚多目标 URL 与测试 Skill 相关表及验收扩展列。"""
    with op.batch_alter_table("acceptance_evidence") as batch_op:
        batch_op.drop_index("ix_acceptance_evidence_target_url_id")
        batch_op.drop_column("target_label")
        batch_op.drop_column("service_name")
        batch_op.drop_column("service_key")
        batch_op.drop_column("target_url")
        batch_op.drop_column("target_url_id")

    with op.batch_alter_table("acceptance_runs") as batch_op:
        batch_op.drop_column("applied_skills")
        batch_op.drop_column("url_summaries")

    op.drop_table("project_skill_bindings")
    op.drop_table("test_skills")
    op.drop_table("project_target_urls")

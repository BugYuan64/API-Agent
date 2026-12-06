"""Add project_configs, global_memories, and assistant_threads compression fields.

Revision ID: 20261205_0013
Revises: 20261205_0012
Create Date: 2026-12-05
"""

from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from alembic import op

revision: str = "20261205_0013"
down_revision: str | Sequence[str] | None = "20261205_0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """新增项目级持久化配置表、全局唯一记忆表，并为助手线程补充长对话压缩摘要字段。"""
    op.create_table(
        "project_configs",
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("allow_writes", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("test_account_json", sa.JSON(), nullable=True),
        sa.Column("runtime_auth_json", sa.JSON(), nullable=True),
        sa.Column("workbench_selection_json", sa.JSON(), nullable=False, server_default="{}"),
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
        sa.UniqueConstraint("project_id", name="uq_project_configs_project_id"),
    )
    op.create_index("ix_project_configs_project_id", "project_configs", ["project_id"])

    op.create_table(
        "global_memories",
        sa.Column("kind", sa.String(length=24), nullable=False, server_default="preference"),
        sa.Column("memory_key", sa.String(length=160), nullable=True),
        sa.Column("dedupe_key", sa.String(length=255), nullable=False),
        sa.Column("title", sa.String(length=180), nullable=False, server_default=""),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        sa.Column("category", sa.String(length=32), nullable=False, server_default="preference"),
        sa.Column("source_scope", sa.String(length=32), nullable=False, server_default="manual"),
        sa.Column("tags", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="active"),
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
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dedupe_key", name="uq_global_memories_dedupe_key"),
    )
    op.create_index("ix_global_memories_kind", "global_memories", ["kind"])
    op.create_index("ix_global_memories_memory_key", "global_memories", ["memory_key"])
    op.create_index("ix_global_memories_category", "global_memories", ["category"])
    op.create_index("ix_global_memories_source_scope", "global_memories", ["source_scope"])
    op.create_index("ix_global_memories_status", "global_memories", ["status"])
    op.create_index("ix_global_memories_status_category", "global_memories", ["status", "category"])

    with op.batch_alter_table("assistant_threads") as batch_op:
        batch_op.add_column(sa.Column("summary_text", sa.Text(), nullable=False, server_default=""))
        batch_op.add_column(
            sa.Column("compressed_rounds", sa.Integer(), nullable=False, server_default="0")
        )

    # Best-effort backfill of existing active preference rows into global_memories
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "project_memories" in inspector.get_table_names():
        rows = bind.execute(
            sa.text(
                "SELECT memory_key, dedupe_key, title, content, tags, status "
                "FROM project_memories WHERE kind = 'preference' AND status = 'active' "
                "ORDER BY updated_at DESC"
            )
        ).fetchall()
        seen_dedupe: set[str] = set()
        for memory_key, dedupe_key, title, content, tags, status in rows:
            dk = str(dedupe_key or memory_key or content[:80]).strip()
            if not dk or dk in seen_dedupe:
                continue
            seen_dedupe.add(dk)
            bind.execute(
                sa.text(
                    "INSERT INTO global_memories "
                    "(id, kind, memory_key, dedupe_key, title, content, "
                    "category, source_scope, tags, status) "
                    "VALUES (:id, 'preference', :memory_key, :dedupe_key, :title, :content, "
                    "'preference', 'workbench', :tags, :status)"
                ),
                {
                    "id": str(uuid4()),
                    "memory_key": memory_key,
                    "dedupe_key": dk[:255],
                    "title": (title or "")[:180],
                    "content": content or "",
                    "tags": tags if isinstance(tags, str) else "[]",
                    "status": status or "active",
                },
            )


def downgrade() -> None:
    """回滚 project_configs、global_memories 与 assistant_threads 压缩字段。"""
    with op.batch_alter_table("assistant_threads") as batch_op:
        batch_op.drop_column("compressed_rounds")
        batch_op.drop_column("summary_text")

    op.drop_index("ix_global_memories_status_category", table_name="global_memories")
    op.drop_index("ix_global_memories_status", table_name="global_memories")
    op.drop_index("ix_global_memories_source_scope", table_name="global_memories")
    op.drop_index("ix_global_memories_category", table_name="global_memories")
    op.drop_index("ix_global_memories_memory_key", table_name="global_memories")
    op.drop_index("ix_global_memories_kind", table_name="global_memories")
    op.drop_table("global_memories")

    op.drop_index("ix_project_configs_project_id", table_name="project_configs")
    op.drop_table("project_configs")

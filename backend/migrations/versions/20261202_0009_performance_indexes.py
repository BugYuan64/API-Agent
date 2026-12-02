"""Add composite SQLite indexes for hot paginated history and startup recovery queries.

Revision ID: 20261202_0009
Revises: 20261127_0008
Create Date: 2026-12-02
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261202_0009"
down_revision: str | Sequence[str] | None = "20261127_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEXES: tuple[tuple[str, str, list[str]], ...] = (
    ("ix_console_requests_created_id", "console_requests", ["created_at", "id"]),
    ("ix_console_requests_status", "console_requests", ["status"]),
    (
        "ix_console_request_cases_order",
        "console_request_cases",
        ["parent_id", "round_index", "case_index", "created_at", "id"],
    ),
    ("ix_executions_created_id", "executions", ["created_at", "id"]),
    (
        "ix_stream_sessions_parent_created",
        "stream_sessions",
        ["parent_session_id", "created_at", "id"],
    ),
    (
        "ix_stream_sessions_parent_order",
        "stream_sessions",
        ["parent_session_id", "round_index", "case_index", "created_at", "id"],
    ),
    ("ix_model_test_runs_created_id", "model_test_runs", ["created_at", "id"]),
    ("ix_model_test_runs_status", "model_test_runs", ["status"]),
    (
        "ix_assistant_messages_thread_order",
        "assistant_messages",
        ["thread_id", "created_at", "id"],
    ),
)


def upgrade() -> None:
    """为高频分页排序与启动恢复状态过滤补齐复合索引，避免全表扫描和临时 B 树排序。"""
    for index_name, table_name, columns in _INDEXES:
        op.create_index(index_name, table_name, columns)


def downgrade() -> None:
    """按逆序移除本版新增的性能索引，保留既有结构与约束。"""
    for index_name, table_name, _columns in reversed(_INDEXES):
        op.drop_index(index_name, table_name=table_name)

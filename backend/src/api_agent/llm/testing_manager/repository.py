"""模型测试任务异步持久化仓储、落库脱敏清洗与记录序列化。

职责边界：
- 负责 ``model_test_runs`` 表的读写、脱敏清洗与重启中断恢复；
- 写入前与读取时统一脱敏，绝不落库任何明文 ``api_key``。
"""

from __future__ import annotations

import copy
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import defer

from api_agent.infrastructure.database import Database
from api_agent.infrastructure.history import (
    _sanitize_json_payload,
    sanitize_model_test_run,
)
from api_agent.infrastructure.orm import as_utc, new_id, utc_now
from api_agent.infrastructure.privacy import Context
from api_agent.llm.models import ModelTestRunRecord
from api_agent.llm.testing_schemas import ModelProtocol, ResolvedModelProtocol

__all__ = [
    "ModelTestRepository",
    "_UNSET",
    "_iso_utc",
    "_scrub_record",
    "_secret_context",
    "_serialize_run_detail",
    "_serialize_run_list_item",
]

_UNSET: Any = object()


def _iso_utc(value: datetime | None) -> str | None:
    """将数据库时间统一规范化为 UTC ISO-8601 字符串。"""
    normalized = as_utc(value)
    return normalized.isoformat() if normalized is not None else None


def _secret_context(extra_secrets: tuple[str, ...] = ()) -> Context:
    """基于临时明文密钥集合构造用于文本与结构化对象清洗的脱敏上下文。"""
    valid = tuple(
        sorted(
            {s for s in extra_secrets if isinstance(s, str) and len(s) >= 4},
            key=len,
            reverse=True,
        )
    )
    return Context(secrets=valid)


def _scrub_record(record: ModelTestRunRecord, extra_secrets: tuple[str, ...] = ()) -> None:
    """落库前使用临时秘密上下文 + 共享 ``sanitize_model_test_run`` 双重清洗记录。"""
    if extra_secrets:
        ctx = _secret_context(extra_secrets)
        if ctx.redactor.secrets:
            if record.title:
                record.title = ctx.text(record.title)
            if record.base_url:
                record.base_url = ctx.text(record.base_url)
            if record.error_message:
                record.error_message = ctx.text(record.error_message)
            if record.summary_text:
                record.summary_text = ctx.text(record.summary_text)
            if record.discover_meta is not None:
                record.discover_meta = ctx.clean(record.discover_meta)
            if record.models_snapshot is not None:
                record.models_snapshot = ctx.clean(record.models_snapshot)
            if record.rounds_json is not None:
                record.rounds_json = ctx.clean(record.rounds_json)
            if record.sub_cases_json is not None:
                record.sub_cases_json = ctx.clean(record.sub_cases_json)
            if record.summary_json is not None:
                record.summary_json = ctx.clean(record.summary_json)
    sanitize_model_test_run(record)


def _serialize_run_list_item(
    record: ModelTestRunRecord, *, sub_case_count: int | None = None
) -> dict[str, Any]:
    """将 ORM 记录序列化为历史列表页所需的脱敏摘要字典。"""
    if sub_case_count is None:
        sub_cases = record.sub_cases_json if isinstance(record.sub_cases_json, list) else []
        count = len(sub_cases)
    else:
        count = int(sub_case_count)
    return {
        "id": record.id,
        "title": record.title,
        "source": record.source,
        "badge": record.badge,
        "status": record.status,
        "error_message": record.error_message,
        "base_url": record.base_url,
        "protocol": record.protocol,
        "resolved_protocol": record.resolved_protocol,
        "used_saved_key": bool(record.used_saved_key),
        "has_custom_api_key": bool(record.has_custom_api_key),
        "timeout_seconds": float(record.timeout_seconds),
        "concurrency": int(record.concurrency),
        "checks": list(record.checks or []),
        "target_models": list(record.target_models or []),
        "cooldown_ms": int(record.cooldown_ms),
        "total_rounds": int(record.total_rounds),
        "completed_rounds": int(record.completed_rounds),
        "sub_case_count": count,
        "summary": copy.deepcopy(record.summary_json)
        if isinstance(record.summary_json, dict)
        else None,
        "summary_text": record.summary_text,
        "started_at": _iso_utc(record.started_at),
        "finished_at": _iso_utc(record.finished_at),
        "created_at": _iso_utc(record.created_at),
        "updated_at": _iso_utc(record.updated_at),
    }


def _serialize_run_detail(record: ModelTestRunRecord) -> dict[str, Any]:
    """将 ORM 记录序列化为包含模型快照、轮次与子用例的完整脱敏详情字典。"""
    item = _serialize_run_list_item(record)
    item["discover_meta"] = (
        copy.deepcopy(record.discover_meta) if isinstance(record.discover_meta, dict) else None
    )
    item["models_snapshot"] = (
        copy.deepcopy(record.models_snapshot) if isinstance(record.models_snapshot, list) else []
    )
    item["rounds"] = (
        copy.deepcopy(record.rounds_json) if isinstance(record.rounds_json, list) else []
    )
    item["sub_cases"] = (
        copy.deepcopy(record.sub_cases_json) if isinstance(record.sub_cases_json, list) else []
    )
    return item


class ModelTestRepository:
    """``model_test_runs`` 表的异步持久化仓储，统一执行写前/读时脱敏，绝不存储明文密钥。"""

    def __init__(self, database: Database) -> None:
        self.database = database

    async def create_run(
        self,
        *,
        base_url: str,
        protocol: ModelProtocol,
        resolved_protocol: ResolvedModelProtocol | None,
        used_saved_key: bool,
        has_custom_api_key: bool,
        timeout_seconds: float,
        concurrency: int,
        checks: list[str],
        target_models: list[str],
        cooldown_ms: int = 500,
        total_rounds: int = 1,
        title: str | None = None,
        source: str = "manual",
        badge: str | None = None,
        status: str = "running",
        discover_meta: dict[str, Any] | None = None,
        models_snapshot: list[dict[str, Any]] | None = None,
        started_at: datetime | None = None,
        run_id: str | None = None,
        extra_secrets: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        """创建并提交一条新的模型探测历史记录，返回脱敏详情字典。"""
        now = utc_now()
        record = ModelTestRunRecord(
            id=run_id or new_id(),
            title=title[:200] if isinstance(title, str) and title.strip() else None,
            source=source,
            badge=badge[:40] if isinstance(badge, str) and badge.strip() else None,
            status=status,
            base_url=base_url,
            protocol=protocol,
            resolved_protocol=resolved_protocol,
            used_saved_key=bool(used_saved_key),
            has_custom_api_key=bool(has_custom_api_key),
            timeout_seconds=float(timeout_seconds),
            concurrency=int(concurrency),
            checks=list(checks),
            target_models=list(target_models),
            cooldown_ms=int(cooldown_ms),
            total_rounds=int(total_rounds),
            completed_rounds=0,
            discover_meta=copy.deepcopy(discover_meta) if discover_meta is not None else None,
            models_snapshot=copy.deepcopy(models_snapshot) if models_snapshot is not None else [],
            rounds_json=[],
            sub_cases_json=[],
            summary_json=None,
            summary_text=None,
            started_at=started_at or now,
            finished_at=None,
            created_at=now,
            updated_at=now,
        )
        _scrub_record(record, extra_secrets)
        async with self.database.session() as session:
            session.add(record)
            await session.commit()
            return _serialize_run_detail(record)

    async def update_progress(
        self,
        run_id: str,
        *,
        status: Any = _UNSET,
        completed_rounds: Any = _UNSET,
        models_snapshot: Any = _UNSET,
        rounds_json: Any = _UNSET,
        sub_cases_json: Any = _UNSET,
        summary_json: Any = _UNSET,
        summary_text: Any = _UNSET,
        error_message: Any = _UNSET,
        discover_meta: Any = _UNSET,
        extra_secrets: tuple[str, ...] = (),
        pre_scrubbed: bool = False,
    ) -> None:
        """增量更新进行中任务的快照、轮次与子用例列表。

        当后台 worker 已使用完整秘密上下文逐项清洗新载荷时传入 ``pre_scrubbed=True``，
        直接通过 SQL ``UPDATE`` 写入而不再回读/深拷贝/双重正则扫描整个历史记录。
        """
        if pre_scrubbed:
            values: dict[str, Any] = {"updated_at": utc_now()}
            if status is not _UNSET:
                values["status"] = status
            if completed_rounds is not _UNSET:
                values["completed_rounds"] = int(completed_rounds)
            if models_snapshot is not _UNSET:
                values["models_snapshot"] = models_snapshot
            if rounds_json is not _UNSET:
                values["rounds_json"] = rounds_json
            if sub_cases_json is not _UNSET:
                values["sub_cases_json"] = sub_cases_json
            if summary_json is not _UNSET:
                values["summary_json"] = summary_json
            if summary_text is not _UNSET:
                values["summary_text"] = summary_text
            if error_message is not _UNSET:
                values["error_message"] = error_message
            if discover_meta is not _UNSET:
                values["discover_meta"] = discover_meta
            async with self.database.session() as session:
                await session.execute(
                    update(ModelTestRunRecord)
                    .where(ModelTestRunRecord.id == run_id)
                    .values(**values)
                )
                await session.commit()
            return

        async with self.database.session() as session:
            record = await session.get(ModelTestRunRecord, run_id)
            if record is None:
                return
            if status is not _UNSET:
                record.status = status
            if completed_rounds is not _UNSET:
                record.completed_rounds = int(completed_rounds)
            if models_snapshot is not _UNSET:
                record.models_snapshot = copy.deepcopy(models_snapshot)
            if rounds_json is not _UNSET:
                record.rounds_json = copy.deepcopy(rounds_json)
            if sub_cases_json is not _UNSET:
                record.sub_cases_json = copy.deepcopy(sub_cases_json)
            if summary_json is not _UNSET:
                record.summary_json = copy.deepcopy(summary_json)
            if summary_text is not _UNSET:
                record.summary_text = summary_text
            if error_message is not _UNSET:
                record.error_message = error_message
            if discover_meta is not _UNSET:
                record.discover_meta = copy.deepcopy(discover_meta)
            record.updated_at = utc_now()
            _scrub_record(record, extra_secrets)
            await session.commit()

    async def finish_run(
        self,
        run_id: str,
        *,
        status: str,
        completed_rounds: Any = _UNSET,
        models_snapshot: Any = _UNSET,
        rounds_json: Any = _UNSET,
        sub_cases_json: Any = _UNSET,
        summary_json: Any = _UNSET,
        summary_text: Any = _UNSET,
        error_message: Any = _UNSET,
        extra_secrets: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        """写入任务终态与最终汇总快照，提交后返回脱敏详情字典。"""
        async with self.database.session() as session:
            record = await session.get(ModelTestRunRecord, run_id)
            if record is None:
                raise LookupError("model_test_run_not_found")
            record.status = status
            if completed_rounds is not _UNSET:
                record.completed_rounds = int(completed_rounds)
            if models_snapshot is not _UNSET:
                record.models_snapshot = copy.deepcopy(models_snapshot)
            if rounds_json is not _UNSET:
                record.rounds_json = copy.deepcopy(rounds_json)
            if sub_cases_json is not _UNSET:
                record.sub_cases_json = copy.deepcopy(sub_cases_json)
            if summary_json is not _UNSET:
                record.summary_json = copy.deepcopy(summary_json)
            if summary_text is not _UNSET:
                record.summary_text = summary_text
            if error_message is not _UNSET:
                record.error_message = error_message
            now = utc_now()
            record.finished_at = now
            record.updated_at = now
            _scrub_record(record, extra_secrets)
            await session.commit()
            return _serialize_run_detail(record)

    async def run_exists(self, run_id: str) -> bool:
        """轻量判断任务记录是否存在，不加载任何 JSON 大列。"""
        async with self.database.session() as session:
            found = await session.scalar(
                select(ModelTestRunRecord.id).where(ModelTestRunRecord.id == run_id)
            )
            return found is not None

    async def list_runs(self, limit: int = 50, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
        """按创建时间倒序分页返回脱敏后的模型探测历史列表与总数（延迟加载四大 JSON 列）。"""
        bounded_limit = max(1, min(200, int(limit)))
        bounded_offset = max(0, int(offset))
        sub_case_count_expr = func.coalesce(
            func.json_array_length(ModelTestRunRecord.sub_cases_json), 0
        )
        async with self.database.session() as session:
            rows = (
                await session.execute(
                    select(ModelTestRunRecord, sub_case_count_expr)
                    .options(
                        defer(ModelTestRunRecord.discover_meta),
                        defer(ModelTestRunRecord.models_snapshot),
                        defer(ModelTestRunRecord.rounds_json),
                        defer(ModelTestRunRecord.sub_cases_json),
                    )
                    .order_by(ModelTestRunRecord.created_at.desc(), ModelTestRunRecord.id.desc())
                    .limit(bounded_limit)
                    .offset(bounded_offset)
                )
            ).all()
            total = await session.scalar(select(func.count()).select_from(ModelTestRunRecord)) or 0
            items = []
            for row, count in rows:
                sanitize_model_test_run(row, summary_only=True)
                items.append(_serialize_run_list_item(row, sub_case_count=int(count or 0)))
            return items, int(total)

    async def get_run(self, run_id: str) -> dict[str, Any] | None:
        """读取单条模型探测任务的完整脱敏详情，不存在时返回 ``None``。"""
        async with self.database.session() as session:
            record = await session.get(ModelTestRunRecord, run_id)
            if record is None:
                return None
            sanitize_model_test_run(record)
            return _serialize_run_detail(record)

    async def get_sub_case(self, run_id: str, case_id: str) -> dict[str, Any] | None:
        """读取指定任务下单个子用例的只读回放快照（跳过未使用的快照大列）。"""
        async with self.database.session() as session:
            sub_cases = await session.scalar(
                select(ModelTestRunRecord.sub_cases_json).where(ModelTestRunRecord.id == run_id)
            )
            if not isinstance(sub_cases, list):
                return None
            for sub_case in sub_cases:
                if isinstance(sub_case, dict) and sub_case.get("case_id") == case_id:
                    ctx = Context()
                    ctx.learn(sub_case)
                    return _sanitize_json_payload(copy.deepcopy(sub_case), ctx)
            return None

    async def delete_run(self, run_id: str) -> bool:
        """删除单条模型探测历史记录，返回是否命中删除。"""
        async with self.database.session() as session:
            result = await session.execute(
                delete(ModelTestRunRecord).where(ModelTestRunRecord.id == run_id)
            )
            await session.commit()
            return bool(result.rowcount)

    async def clear_terminal_runs(self, *, exclude_ids: set[str] | None = None) -> list[str]:
        """删除全部终态历史记录并返回已删除的任务 ID 列表，不触碰活跃任务。"""
        async with self.database.session() as session:
            query = select(ModelTestRunRecord.id).where(
                ModelTestRunRecord.status.notin_(["queued", "running"])
            )
            if exclude_ids:
                query = query.where(ModelTestRunRecord.id.notin_(list(exclude_ids)))
            ids = list((await session.scalars(query)).all())
            if not ids:
                return []
            await session.execute(delete(ModelTestRunRecord).where(ModelTestRunRecord.id.in_(ids)))
            await session.commit()
            return ids

    async def recover(self) -> int:
        """启动恢复：将上一进程遗留的 ``queued`` / ``running`` 记录标记为 ``interrupted``。"""
        now = utc_now()
        async with self.database.session() as session:
            result = await session.execute(
                update(ModelTestRunRecord)
                .where(ModelTestRunRecord.status.in_(["queued", "running"]))
                .values(
                    status="interrupted",
                    error_message="服务重启导致模型探测任务中断",
                    finished_at=now,
                    updated_at=now,
                )
            )
            await session.commit()
            return int(result.rowcount or 0)

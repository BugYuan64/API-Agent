"""页面级智能助手会话线程异步仓储、载荷脱敏与 5 轮上下文截断模块。

职责：按 (scope, history_id) 持久化助手对话线程与富文本块，写入前强制脱敏敏感字段，
并在每轮发送达到 5 轮阈值时清空旧缓存、仅保留发送前 1 轮上下文。
主要依赖：assistant.models、infrastructure.database、infrastructure.history、infrastructure.privacy。
边界：绝不向数据库写入明文密码、Bearer Token 或 API Key；作用域与 history_id 严格校验。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api_agent.assistant.models import (
    VALID_PAGE_SCOPES,
    AssistantMessageRecord,
    AssistantThreadRecord,
    PageScope,
)
from api_agent.infrastructure.database import Database
from api_agent.infrastructure.history import (
    _BEARER_SECRET,
    _LABELLED_PAIR,
    _PLACEHOLDERS,
    _collect_nested_headers,
    _merge_secrets,
    _sanitize_json_payload,
)
from api_agent.infrastructure.logging import is_sensitive_key
from api_agent.infrastructure.orm import as_utc, utc_now
from api_agent.infrastructure.privacy import Context


def validate_scope(scope: str) -> PageScope:
    """校验页面作用域，保证落库线程严格属于已注册规范页面作用域之一。"""
    if scope not in VALID_PAGE_SCOPES:
        allowed = ", ".join(sorted(VALID_PAGE_SCOPES))
        raise ValueError(f"Unsupported assistant scope {scope!r}; expected one of: {allowed}")
    return scope  # type: ignore[return-value]


_validate_scope = validate_scope


def _validate_history_id(history_id: str) -> str:
    """校验非空历史记录标识并限制列宽边界。"""
    cleaned = str(history_id).strip()
    if not cleaned:
        raise ValueError("history_id must be a non-empty string")
    if len(cleaned) > 64:
        raise ValueError("history_id exceeds maximum length of 64 characters")
    return cleaned


def scrub_assistant_fields(
    content: str,
    blocks: list[Any] | None = None,
    *,
    title: str | None = None,
) -> tuple[str, list[Any], str | None]:
    """在写库和历史扫描边界统一脱敏助手消息正文、结构化块及标题。

    复用 history 共享规则覆盖连字符敏感键（如 ``x-api-key``）。
    """
    raw_content = content if isinstance(content, str) else str(content or "")
    raw_blocks = list(blocks) if isinstance(blocks, (list, tuple)) else []
    raw_title = title if title is None else str(title)

    context = Context()
    context.learn({"content": raw_content, "blocks": raw_blocks, "title": raw_title})
    discovered: set[str] = set()
    _collect_nested_headers(raw_blocks, discovered)
    for text_field in (raw_content, raw_title):
        if text_field and "bearer" in text_field.lower():
            for match in _BEARER_SECRET.finditer(text_field):
                token = match.group(1)
                if len(token) >= 4 and token not in _PLACEHOLDERS:
                    discovered.add(token)
    if raw_content and '"' in raw_content and ":" in raw_content:
        for match in _LABELLED_PAIR.finditer(raw_content):
            key, value = match.group(1), match.group(2)
            if is_sensitive_key(key) and len(value) >= 4 and value not in _PLACEHOLDERS:
                discovered.add(value)
    _merge_secrets(context, discovered)

    cleaned_content = context.text(raw_content) if raw_content else ""
    cleaned_blocks = _sanitize_json_payload(raw_blocks, context)
    cleaned_title = context.text(raw_title) if raw_title else raw_title
    return cleaned_content, cleaned_blocks, cleaned_title


def _serialize_message(record: AssistantMessageRecord) -> dict[str, Any]:
    created_at = as_utc(record.created_at)
    return {
        "id": record.id,
        "role": record.role,
        "content": record.content,
        "blocks": list(record.blocks_json) if isinstance(record.blocks_json, list) else [],
        "run_id": record.run_id,
        "created_at": created_at.isoformat() if created_at is not None else None,
    }


def _serialize_thread(
    thread: AssistantThreadRecord,
    messages: list[AssistantMessageRecord],
) -> dict[str, Any]:
    created_at = as_utc(thread.created_at)
    updated_at = as_utc(thread.updated_at)
    return {
        "id": thread.id,
        "scope": thread.scope,
        "history_id": thread.history_id,
        "title": thread.title,
        "summary_text": thread.summary_text or "",
        "compressed_rounds": int(thread.compressed_rounds or 0),
        "created_at": created_at.isoformat() if created_at is not None else None,
        "updated_at": updated_at.isoformat() if updated_at is not None else None,
        "messages": [_serialize_message(msg) for msg in messages],
    }


COMPRESS_TRIGGER_ROUNDS = (
    5  # 发送新消息后，上下文对话 >= 5 轮即立即清空旧对话缓存（用户发出 + AI 回复 = 1 轮）
)
COMPRESS_KEEP_PRIOR_ROUNDS = 1  # 清空旧缓存后仅保留发送新消息的前 1 轮对话


def split_conversation_rounds(messages: list[Any]) -> list[list[Any]]:
    """将按时间升序排列的对话消息分组为逻辑轮次（相邻 user+assistant 计为 1 轮）。"""
    rounds: list[list[Any]] = []
    idx = 0
    total = len(messages)
    while idx < total:
        cur = messages[idx]
        cur_role = cur.get("role") if isinstance(cur, dict) else getattr(cur, "role", None)
        if cur_role == "user" and idx + 1 < total:
            nxt = messages[idx + 1]
            nxt_role = nxt.get("role") if isinstance(nxt, dict) else getattr(nxt, "role", None)
            if nxt_role == "assistant":
                rounds.append([cur, nxt])
                idx += 2
                continue
        rounds.append([cur])
        idx += 1
    return rounds


def count_conversation_rounds(messages: list[Any]) -> int:
    """统计对话消息列表包含的对话轮数。"""
    return len(split_conversation_rounds(messages))


class AssistantThreadRepository:
    """页面隔离 AI 助手对话线程的异步持久化仓储。"""

    def __init__(self, database: Database):
        self.database = database

    async def _fetch_thread_row(
        self, session: AsyncSession, scope: str, history_id: str
    ) -> AssistantThreadRecord | None:
        return await session.scalar(
            select(AssistantThreadRecord).where(
                AssistantThreadRecord.scope == scope,
                AssistantThreadRecord.history_id == history_id,
            )
        )

    async def _fetch_messages(
        self, session: AsyncSession, thread_id: str
    ) -> list[AssistantMessageRecord]:
        return list(
            (
                await session.scalars(
                    select(AssistantMessageRecord)
                    .where(AssistantMessageRecord.thread_id == thread_id)
                    .order_by(
                        AssistantMessageRecord.created_at.asc(),
                        AssistantMessageRecord.id.asc(),
                    )
                )
            ).all()
        )

    async def _ensure_thread_row(
        self,
        session: AsyncSession,
        scope: str,
        history_id: str,
        title: str | None = None,
    ) -> tuple[AssistantThreadRecord, bool]:
        """获取或创建线程行，并发唯一键冲突时回滚并重读；返回 ``(row, dirty)``。"""
        clean_title: str | None = None
        if title is not None:
            _, _, scrubbed = scrub_assistant_fields("", None, title=title)
            clean_title = scrubbed[:200] if scrubbed else None

        existing = await self._fetch_thread_row(session, scope, history_id)
        if existing is not None:
            if clean_title and not existing.title:
                existing.title = clean_title
                existing.updated_at = utc_now()
                return existing, True
            return existing, False

        thread = AssistantThreadRecord(
            scope=scope,
            history_id=history_id,
            title=clean_title,
        )
        session.add(thread)
        try:
            await session.flush()
            return thread, True
        except IntegrityError:
            await session.rollback()
            existing = await self._fetch_thread_row(session, scope, history_id)
            if existing is None:
                raise
            if clean_title and not existing.title:
                existing.title = clean_title
                existing.updated_at = utc_now()
                return existing, True
            return existing, False

    async def get_or_create_thread(
        self,
        scope: str,
        history_id: str,
        title: str | None = None,
    ) -> dict[str, Any]:
        """按 ``(scope, history_id)`` 获取已有线程或新建空线程，返回含消息列表的字典。"""
        valid_scope = _validate_scope(scope)
        valid_history_id = _validate_history_id(history_id)
        async with self.database.session() as session:
            thread, dirty = await self._ensure_thread_row(
                session, valid_scope, valid_history_id, title=title
            )
            if dirty:
                await session.commit()
            messages = await self._fetch_messages(session, thread.id)
            return _serialize_thread(thread, messages)

    async def get_thread(self, scope: str, history_id: str) -> dict[str, Any] | None:
        """读取指定历史记录绑定的助手线程及按时间升序排列的消息，不存在时返回 ``None``。"""
        valid_scope = _validate_scope(scope)
        valid_history_id = _validate_history_id(history_id)
        async with self.database.session() as session:
            thread = await self._fetch_thread_row(session, valid_scope, valid_history_id)
            if thread is None:
                return None
            messages = await self._fetch_messages(session, thread.id)
            return _serialize_thread(thread, messages)

    async def append_message(
        self,
        scope: str,
        history_id: str,
        role: str,
        content: str,
        *,
        blocks: list[Any] | None = None,
        run_id: str | None = None,
        title: str | None = None,
    ) -> dict[str, Any]:
        """向线程追加一条脱敏后的消息；若线程尚不存在则自动创建。"""
        valid_scope = _validate_scope(scope)
        valid_history_id = _validate_history_id(history_id)
        clean_role = str(role or "").strip()[:20]
        if not clean_role:
            raise ValueError("role must be a non-empty string")
        clean_content, clean_blocks, clean_title = scrub_assistant_fields(
            content, blocks, title=title
        )
        clean_run_id = str(run_id).strip()[:64] if run_id is not None else None
        if clean_run_id == "":
            clean_run_id = None

        async with self.database.session() as session:
            thread, _ = await self._ensure_thread_row(
                session, valid_scope, valid_history_id, title=clean_title
            )
            message = AssistantMessageRecord(
                thread_id=thread.id,
                role=clean_role,
                content=clean_content,
                blocks_json=clean_blocks,
                run_id=clean_run_id,
            )
            thread.updated_at = utc_now()
            session.add(message)
            await session.commit()
            return {
                **_serialize_message(message),
                "thread_id": thread.id,
            }

    async def _prune_thread_rounds(
        self,
        scope: str,
        history_id: str,
        *,
        trigger_rounds: int,
        keep_prior_rounds: int,
        include_pending_round: bool,
    ) -> dict[str, Any]:
        """共享轮次清理实现：达到轮数阈值时删除更早轮次并仅保留最近 ``keep_prior_rounds`` 轮。"""
        valid_scope = validate_scope(scope)
        valid_history_id = _validate_history_id(history_id)
        keep_n = max(1, int(keep_prior_rounds))
        trigger_n = max(keep_n + 1, int(trigger_rounds))
        async with self.database.session() as session:
            thread = await self._fetch_thread_row(session, valid_scope, valid_history_id)
            if thread is None:
                return {
                    "compressed": False,
                    "archived_rounds": 0,
                    "kept_rounds": 0,
                    "total_compressed_rounds": 0,
                    "kept_messages": [],
                    "summary_text": "",
                }
            messages = await self._fetch_messages(session, thread.id)
            rounds = split_conversation_rounds(messages)
            effective_rounds = len(rounds) + (1 if include_pending_round else 0)
            if effective_rounds < trigger_n or len(rounds) <= keep_n:
                return {
                    "compressed": False,
                    "archived_rounds": 0,
                    "kept_rounds": len(rounds),
                    "total_compressed_rounds": int(thread.compressed_rounds or 0),
                    "kept_messages": [_serialize_message(m) for m in messages],
                    "summary_text": thread.summary_text or "",
                }

            older_rounds = rounds[:-keep_n]
            kept_rounds = rounds[-keep_n:]
            older_msgs = [m for grp in older_rounds for m in grp]
            kept_msgs = [m for grp in kept_rounds for m in grp]
            keep_ids = {m.id for m in kept_msgs}
            older_ids = [m.id for m in older_msgs if m.id not in keep_ids]

            archived_rounds = len(older_rounds)
            thread.summary_text = ""
            thread.compressed_rounds = int(thread.compressed_rounds or 0) + archived_rounds
            thread.updated_at = utc_now()

            if older_ids:
                await session.execute(
                    delete(AssistantMessageRecord).where(AssistantMessageRecord.id.in_(older_ids))
                )
            await session.commit()
            return {
                "compressed": True,
                "archived_rounds": archived_rounds,
                "kept_rounds": len(kept_rounds),
                "total_compressed_rounds": int(thread.compressed_rounds),
                "kept_messages": [_serialize_message(m) for m in kept_msgs],
                "summary_text": "",
            }

    async def prune_before_new_message(
        self,
        scope: str,
        history_id: str,
        *,
        trigger_rounds: int = COMPRESS_TRIGGER_ROUNDS,
        keep_prior_rounds: int = COMPRESS_KEEP_PRIOR_ROUNDS,
    ) -> dict[str, Any]:
        """发送新消息后按轮数判断：上下文 >= 5 轮时清空旧缓存，仅保留前一轮对话。"""
        res = await self._prune_thread_rounds(
            scope,
            history_id,
            trigger_rounds=trigger_rounds,
            keep_prior_rounds=keep_prior_rounds,
            include_pending_round=True,
        )
        res.pop("summary_text", None)
        return res

    async def compress_if_needed(
        self,
        scope: str,
        history_id: str,
        *,
        trigger_rounds: int = COMPRESS_TRIGGER_ROUNDS,
        keep_prior_rounds: int = COMPRESS_KEEP_PRIOR_ROUNDS,
    ) -> dict[str, Any]:
        """兼容封装：按纯对话轮数策略清理旧对话缓存（不再按字符长度提前截断）。"""
        res = await self._prune_thread_rounds(
            scope,
            history_id,
            trigger_rounds=trigger_rounds,
            keep_prior_rounds=keep_prior_rounds,
            include_pending_round=False,
        )
        res.pop("kept_messages", None)
        return res

    async def replace_or_migrate_messages(
        self,
        scope: str,
        history_id: str,
        messages: list[dict[str, Any]],
        *,
        title: str | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """当线程为空时将旧版 localStorage 消息脱敏迁移入库；已有消息默认不覆盖。

        设置 ``force=True`` 可显式替换该线程的全部消息。
        """
        valid_scope = _validate_scope(scope)
        valid_history_id = _validate_history_id(history_id)
        async with self.database.session() as session:
            thread, dirty = await self._ensure_thread_row(
                session, valid_scope, valid_history_id, title=title
            )
            existing_count = (
                await session.scalar(
                    select(func.count())
                    .select_from(AssistantMessageRecord)
                    .where(AssistantMessageRecord.thread_id == thread.id)
                )
                or 0
            )
            if existing_count > 0 and not force:
                if dirty:
                    await session.commit()
                existing_messages = await self._fetch_messages(session, thread.id)
                return _serialize_thread(thread, existing_messages)

            if force and existing_count > 0:
                await session.execute(
                    delete(AssistantMessageRecord).where(
                        AssistantMessageRecord.thread_id == thread.id
                    )
                )
                dirty = True

            from datetime import timedelta

            base_time = utc_now()
            for idx, item in enumerate(messages or []):
                if not isinstance(item, dict):
                    continue
                item_role = str(item.get("role") or "assistant").strip()[:20] or "assistant"
                raw_content = item.get("content", "")
                raw_blocks = item.get("blocks")
                if raw_blocks is None:
                    raw_blocks = item.get("blocks_json")
                clean_content, clean_blocks, _ = scrub_assistant_fields(
                    raw_content if isinstance(raw_content, str) else str(raw_content or ""),
                    raw_blocks if isinstance(raw_blocks, list) else [],
                )
                raw_run_id = item.get("run_id")
                clean_run_id = str(raw_run_id).strip()[:64] if raw_run_id is not None else None
                if clean_run_id == "":
                    clean_run_id = None
                session.add(
                    AssistantMessageRecord(
                        thread_id=thread.id,
                        role=item_role,
                        content=clean_content,
                        blocks_json=clean_blocks,
                        run_id=clean_run_id,
                        created_at=base_time + timedelta(microseconds=idx),
                    )
                )
                dirty = True

            if dirty:
                thread.updated_at = utc_now()
                await session.commit()
            stored_messages = await self._fetch_messages(session, thread.id)
            return _serialize_thread(thread, stored_messages)

    async def delete_thread(self, scope: str, history_id: str) -> bool:
        """删除单条历史记录绑定的助手线程（级联删除其全部消息），返回是否命中删除。"""
        valid_scope = _validate_scope(scope)
        valid_history_id = _validate_history_id(history_id)
        async with self.database.session() as session:
            result = await session.execute(
                delete(AssistantThreadRecord).where(
                    AssistantThreadRecord.scope == valid_scope,
                    AssistantThreadRecord.history_id == valid_history_id,
                )
            )
            await session.commit()
            return bool(result.rowcount)

    async def delete_threads(self, scope: str, history_ids: list[str] | tuple[str, ...]) -> int:
        """批量删除同作用域下多条历史记录绑定的助手线程，避免 N+1 提交。"""
        valid_scope = _validate_scope(scope)
        clean_ids = list(
            dict.fromkeys(
                _validate_history_id(item)
                for item in (history_ids or ())
                if str(item or "").strip()
            )
        )
        if not clean_ids:
            return 0
        async with self.database.session() as session:
            result = await session.execute(
                delete(AssistantThreadRecord).where(
                    AssistantThreadRecord.scope == valid_scope,
                    AssistantThreadRecord.history_id.in_(clean_ids),
                )
            )
            await session.commit()
            return int(result.rowcount or 0)

    async def clear_scope(self, scope: str) -> int:
        """清空某个页面作用域下的全部助手线程及消息，返回删除的线程数量。"""
        valid_scope = _validate_scope(scope)
        async with self.database.session() as session:
            result = await session.execute(
                delete(AssistantThreadRecord).where(AssistantThreadRecord.scope == valid_scope)
            )
            await session.commit()
            return int(result.rowcount or 0)

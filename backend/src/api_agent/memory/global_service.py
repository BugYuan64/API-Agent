"""Global unique Agent long-term memory service and all-page tool definitions.

设计边界：
- 记忆全局唯一（跨接口测试、长连接测试、大模型测试、项目工作台全部同步生效），无项目级隔离；
- 项目专属配置（允许写入、测试账号、JWT 凭据、勾选缓存）归属 ``project_configs``，绝不写入全局记忆；
- 支持 Agent 在对话中识别「我想要你…」「我喜欢…」「以后都…」等表达并自动调用 ``save_user_memory``，
  同时支持用户在系统设置页查看、新建、编辑、启停与删除。
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api_agent.infrastructure.api import ApiError, conflict, not_found
from api_agent.infrastructure.database import Database
from api_agent.infrastructure.orm import new_id, utc_now
from api_agent.llm.schemas import FunctionDefinition, ToolDefinition
from api_agent.memory.models import GlobalMemory
from api_agent.memory.schemas import (
    GlobalMemoryCreate,
    GlobalMemoryListResponse,
    GlobalMemoryResponse,
    GlobalMemoryUpdate,
)
from api_agent.memory.service import infer_preference_key_and_task, scrub_memory_payload

GLOBAL_MEMORY_TOOL_DEFINITIONS: tuple[ToolDefinition, ...] = (
    ToolDefinition(
        function=FunctionDefinition(
            name="save_user_memory",
            description=(
                "将用户表达的长期个人偏好、交互风格或通用测试要求写入「全局唯一记忆」"
                "（全系统所有测试页面同步生效）。当用户说出「我想要你…」「我喜欢…」「以后你都…」"
                "「记住…」「每次输出都…」等持久偏好时主动调用；同类偏好按语义键自动更新去重。"
                "严禁将账号密码、Token、API Key 或项目级允许写入开关写入全局记忆。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "title": {
                        "type": "string",
                        "description": "简洁记忆标题（不超过 60 字），例如「报告失败项置顶」。",
                    },
                    "content": {
                        "type": "string",
                        "description": "具体偏好或长期指令内容（自动脱敏）。",
                    },
                    "memory_key": {
                        "type": "string",
                        "description": (
                            "可选语义唯一键（小写字母/数字/点/下划线，如 style.concise、"
                            "report.failed_first），同类偏好传相同键可原地更新去重。"
                        ),
                    },
                    "category": {
                        "type": "string",
                        "enum": ["preference", "style", "testing", "report", "general"],
                        "description": "记忆分类（默认 preference）。",
                    },
                    "tags": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "可选标签列表（最多 8 个）。",
                    },
                },
                "required": ["content"],
            },
        )
    ),
    ToolDefinition(
        function=FunctionDefinition(
            name="delete_user_memory",
            description=(
                "当用户明确要求「忘掉/删除某条记忆或偏好」时，按 ID 或关键词移除对应全局记忆。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "memory_id": {"type": "string", "description": "要删除的记忆 ID（可选）。"},
                    "keyword": {
                        "type": "string",
                        "description": "按标题或内容关键词匹配删除（memory_id 缺失时使用）。",
                    },
                },
                "required": [],
            },
        )
    ),
)

_AUTO_MEMORY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:我想要你|我希望你|我喜欢你?|以后你都|以后都|以后请|记住[：:，,]?|请记住)"),
    re.compile(r"(?:每次(?:测试|回答|回复|总结|输出)都|习惯上|偏好[：:是])"),
)

_SENSITIVE_MEMORY_GUARD = re.compile(
    r"(?:password|passwd|密码|secret|api[_-]?key|bearer\s+[A-Za-z0-9._-]{8,}|eyJ[A-Za-z0-9_-]+\.)",
    re.IGNORECASE,
)


def looks_like_user_memory_preference(text: str) -> bool:
    """判断用户发言是否包含显式长期偏好表达（供无远程模型兜底路径与提示参考）。"""
    cleaned = (text or "").strip()
    if len(cleaned) < 4 or len(cleaned) > 600:
        return False
    if _SENSITIVE_MEMORY_GUARD.search(cleaned):
        return False
    return any(p.search(cleaned) for p in _AUTO_MEMORY_PATTERNS)


def _derive_global_dedupe_key(
    *,
    memory_key: str | None,
    title: str,
    content: str,
) -> tuple[str | None, str]:
    inferred_key, _task = infer_preference_key_and_task(
        title=title,
        content=content,
        explicit_key=memory_key,
        explicit_task_type="general",
    )
    if inferred_key:
        return inferred_key, f"pref:{inferred_key}"
    norm = re.sub(r"\s+", " ", content.strip().lower())
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:24]
    return None, f"custom:{digest}"


def _serialize_global_memory(
    row: GlobalMemory, *, deduplicated: bool = False
) -> GlobalMemoryResponse:
    return GlobalMemoryResponse(
        id=row.id,
        kind=row.kind,
        memory_key=row.memory_key,
        dedupe_key=row.dedupe_key,
        title=row.title,
        content=row.content,
        category=row.category,
        source_scope=row.source_scope,
        tags=list(row.tags) if isinstance(row.tags, list) else [],
        status=row.status,  # type: ignore[arg-type]
        created_at=row.created_at,
        updated_at=row.updated_at,
        deduplicated=deduplicated,
    )


class GlobalMemoryService:
    """全局唯一 Agent 长期记忆的事务 CRUD 与去重服务。"""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def list_memories(
        self,
        *,
        status: str | None = None,
        category: str | None = None,
        q: str | None = None,
        include_archived: bool = True,
    ) -> GlobalMemoryListResponse:
        """按状态、分类与关键字筛选返回全局唯一记忆列表及启用计数。"""
        stmt = select(GlobalMemory).order_by(
            GlobalMemory.updated_at.desc(), GlobalMemory.created_at.desc()
        )
        if status:
            stmt = stmt.where(GlobalMemory.status == status)
        elif not include_archived:
            stmt = stmt.where(GlobalMemory.status == "active")
        if category:
            stmt = stmt.where(GlobalMemory.category == category)
        rows = list((await self.session.scalars(stmt)).all())
        if q and q.strip():
            needle = q.strip().lower()
            rows = [
                r
                for r in rows
                if needle in (r.title or "").lower()
                or needle in (r.content or "").lower()
                or needle in (r.memory_key or "").lower()
                or any(needle in str(t).lower() for t in (r.tags or []))
            ]
        active_count = sum(1 for r in rows if r.status == "active")
        return GlobalMemoryListResponse(
            total=len(rows),
            active_count=active_count,
            items=[_serialize_global_memory(r) for r in rows],
        )

    async def save_memory(
        self,
        payload: GlobalMemoryCreate,
        *,
        source_scope: str | None = None,
    ) -> GlobalMemoryResponse:
        """脱敏并保存全局记忆；命中同 dedupe_key 时原位更新去重并返回 deduplicated=True。"""
        clean_title, clean_content, clean_tags, _, _, _ = scrub_memory_payload(
            title=payload.title or "",
            content=payload.content,
            tags=list(payload.tags or []),
        )
        clean_content = clean_content.strip()
        if not clean_content:
            raise ApiError(422, "empty_memory_content", "记忆内容不能为空")
        clean_title = (clean_title.strip() or clean_content[:48])[:180]
        resolved_key, dedupe_key = _derive_global_dedupe_key(
            memory_key=payload.memory_key,
            title=clean_title,
            content=clean_content,
        )
        scope_val = (source_scope or payload.source_scope or "manual")[:32]
        now = utc_now()

        existing = await self.session.scalar(
            select(GlobalMemory).where(GlobalMemory.dedupe_key == dedupe_key)
        )
        if existing is not None:
            existing.title = clean_title
            existing.content = clean_content
            existing.memory_key = resolved_key
            existing.category = payload.category or existing.category
            existing.source_scope = scope_val
            if clean_tags:
                existing.tags = list(dict.fromkeys([*existing.tags, *clean_tags]))[:12]
            existing.status = "active"
            existing.updated_at = now
            await self.session.commit()
            await self.session.refresh(existing)
            return _serialize_global_memory(existing, deduplicated=True)

        row = GlobalMemory(
            id=new_id(),
            kind="preference",
            memory_key=resolved_key,
            dedupe_key=dedupe_key,
            title=clean_title,
            content=clean_content,
            category=payload.category or "preference",
            source_scope=scope_val,
            tags=clean_tags[:12],
            status="active",
            created_at=now,
            updated_at=now,
        )
        self.session.add(row)
        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            existing = await self.session.scalar(
                select(GlobalMemory).where(GlobalMemory.dedupe_key == dedupe_key)
            )
            if existing is None:
                raise
            existing.title = clean_title
            existing.content = clean_content
            existing.status = "active"
            existing.updated_at = now
            await self.session.commit()
            await self.session.refresh(existing)
            return _serialize_global_memory(existing, deduplicated=True)

        await self.session.refresh(row)
        return _serialize_global_memory(row, deduplicated=False)

    async def update_memory(
        self, memory_id: str, payload: GlobalMemoryUpdate
    ) -> GlobalMemoryResponse:
        """更新指定全局记忆的内容、键名、分类、标签或状态；dedupe_key 冲突时返回 409。"""
        row = await self.session.get(GlobalMemory, memory_id)
        if row is None:
            raise not_found("Memory")

        next_title = payload.title if payload.title is not None else row.title
        next_content = payload.content if payload.content is not None else row.content
        next_tags = payload.tags if payload.tags is not None else list(row.tags or [])
        clean_title, clean_content, clean_tags, _, _, _ = scrub_memory_payload(
            title=next_title,
            content=next_content,
            tags=next_tags,
        )
        clean_content = clean_content.strip()
        if not clean_content:
            raise ApiError(422, "empty_memory_content", "记忆内容不能为空")

        row.title = (clean_title.strip() or clean_content[:48])[:180]
        row.content = clean_content
        if payload.tags is not None:
            row.tags = clean_tags[:12]
        if payload.memory_key is not None:
            resolved_key, dedupe_key = _derive_global_dedupe_key(
                memory_key=payload.memory_key or None,
                title=row.title,
                content=row.content,
            )
            conflict_row = await self.session.scalar(
                select(GlobalMemory).where(
                    GlobalMemory.dedupe_key == dedupe_key, GlobalMemory.id != row.id
                )
            )
            if conflict_row is not None:
                raise conflict(
                    "global_memory_key_conflict",
                    "目标记忆键与已有全局记忆冲突，请直接编辑现有条目或更换键名",
                )
            row.memory_key = resolved_key
            row.dedupe_key = dedupe_key
        if payload.category is not None:
            row.category = payload.category
        if payload.status is not None:
            row.status = payload.status
        row.updated_at = utc_now()
        await self.session.commit()
        await self.session.refresh(row)
        return _serialize_global_memory(row)

    async def delete_memory(self, memory_id: str) -> None:
        """按主键永久删除单条全局记忆，不存在时抛出 404。"""
        row = await self.session.get(GlobalMemory, memory_id)
        if row is None:
            raise not_found("Memory")
        await self.session.delete(row)
        await self.session.commit()

    async def delete_by_keyword(self, keyword: str) -> int:
        """按关键字批量删除匹配的全局记忆并返回实际删除条数。"""
        needle = (keyword or "").strip().lower()
        if not needle:
            return 0
        rows = list((await self.session.scalars(select(GlobalMemory))).all())
        matched = [
            r
            for r in rows
            if needle in (r.title or "").lower()
            or needle in (r.content or "").lower()
            or needle in (r.memory_key or "").lower()
        ]
        for row in matched:
            await self.session.delete(row)
        if matched:
            await self.session.commit()
        return len(matched)


class GlobalMemoryManager:
    """全页面共享的全局记忆检索器与工具执行器。"""

    def __init__(self, database: Database):
        self.database = database

    async def build_prompt_block(
        self,
        *,
        session_factory: Any = None,
        max_items: int = 16,
    ) -> tuple[str, bool]:
        """读取全部活跃全局记忆并拼装为系统提示块，同时返回是否包含 failed_first 偏好。"""
        cm = session_factory() if session_factory is not None else self.database.session()
        async with cm as session:
            rows = list(
                (
                    await session.scalars(
                        select(GlobalMemory)
                        .where(GlobalMemory.status == "active")
                        .order_by(GlobalMemory.updated_at.desc())
                        .limit(max_items)
                    )
                ).all()
            )
        if not rows:
            return "", False

        failed_first = any(
            (r.memory_key or "") == "report.failed_first"
            or "失败项" in (r.content or "")
            or "先列失败" in (r.content or "")
            for r in rows
        )
        lines = ["以下是用户的全局长期偏好记忆（全测试页面共享，请在不违背安全边界前提下遵循）："]
        for idx, row in enumerate(rows, start=1):
            key_hint = f" [{row.memory_key}]" if row.memory_key else ""
            lines.append(f"{idx}. **{row.title}**{key_hint}：{row.content}")
        return "\n".join(lines), failed_first

    async def save_from_tool(
        self,
        args: dict[str, Any],
        *,
        source_scope: str,
        session_factory: Any = None,
    ) -> dict[str, Any]:
        """供助手工具安全写入全局记忆：拦截敏感凭据并归一化分类与标签长度边界。"""
        content = str(args.get("content") or "").strip()
        if not content:
            return {"ok": False, "error": "empty_memory_content", "message": "记忆内容不能为空"}
        if _SENSITIVE_MEMORY_GUARD.search(content):
            return {
                "ok": False,
                "error": "secret_not_allowed_in_memory",
                "message": "敏感凭据（账号密码/Token/API Key）属于项目级配置，不可写入全局记忆。",
            }
        raw_category = str(args.get("category") or "preference").strip().lower()
        safe_category = (
            raw_category
            if raw_category in {"preference", "style", "testing", "report", "general"}
            else "preference"
        )
        raw_tags = args.get("tags")
        safe_tags = (
            [str(t).strip()[:32] for t in raw_tags if str(t).strip()][:12]
            if isinstance(raw_tags, list)
            else []
        )
        payload = GlobalMemoryCreate(
            title=str(args.get("title") or "").strip()[:180],
            content=content[:1200],
            memory_key=str(args.get("memory_key") or "").strip() or None,
            category=safe_category,  # type: ignore[arg-type]
            source_scope=source_scope,
            tags=safe_tags,
        )
        cm = session_factory() if session_factory is not None else self.database.session()
        async with cm as session:
            saved = await GlobalMemoryService(session).save_memory(
                payload, source_scope=source_scope
            )
        return {
            "ok": True,
            "saved": True,
            "deduplicated": saved.deduplicated,
            "memory": saved.model_dump(mode="json"),
            "message": (f"已{'更新' if saved.deduplicated else '记入'}全局记忆：{saved.title}"),
        }

    async def delete_from_tool(
        self,
        args: dict[str, Any],
        *,
        session_factory: Any = None,
    ) -> dict[str, Any]:
        """供助手工具按 memory_id 或 keyword 删除全局记忆。"""
        memory_id = str(args.get("memory_id") or "").strip()
        keyword = str(args.get("keyword") or "").strip()
        cm = session_factory() if session_factory is not None else self.database.session()
        async with cm as session:
            svc = GlobalMemoryService(session)
            if memory_id:
                try:
                    await svc.delete_memory(memory_id)
                    return {"ok": True, "deleted": 1, "message": "已删除指定全局记忆"}
                except ApiError as exc:
                    return {"ok": False, "error": exc.code, "message": exc.message}
            if keyword:
                count = await svc.delete_by_keyword(keyword)
                return {
                    "ok": True,
                    "deleted": count,
                    "message": (
                        f"已删除 {count} 条匹配「{keyword}」的全局记忆"
                        if count
                        else f"未找到匹配「{keyword}」的全局记忆"
                    ),
                }
        return {"ok": False, "error": "missing_selector", "message": "请提供记忆 ID 或关键词"}

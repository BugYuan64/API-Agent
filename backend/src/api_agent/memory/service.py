"""Project-level long-term memory persistence, redaction, ownership checks, and turn retrieval.

模块职责：
- 写入侧：提供「测试偏好」按稳定语义键幂等更新与「历史验收发现」基于已落库结构化结果
  的归属校验、脱敏清洗与证据去重保存；
- 读取侧：在 ``AssistantRunManager`` 发起模型调用前，独立解析工作台当前项目、环境、目标节点、
  接口与目录版本，按「先适用范围、再相关性」筛选 3~5 条记忆并在独立长度预算内组装提示词与
  可点击原运行证据引用块（``memory_ref``）。

设计边界：
- 严格本地实例项目隔离：所有读写均按校验后的 ``project_id`` 过滤；
- 偏好与历史发现绝不越权覆盖执行器 ``allow_writes``、正式断言或工具权限；
- 记忆检索异常由调用方优雅降级，绝不阻断助手正常对话。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api_agent.acceptance.models import AcceptanceEvidence, AcceptanceRun
from api_agent.infrastructure.api import ApiError, conflict, not_found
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
from api_agent.memory.models import MemoryTaskType, ProjectMemory
from api_agent.memory.schemas import (
    ProjectMemoryFindingCreate,
    ProjectMemoryListResponse,
    ProjectMemoryPreferenceCreate,
    ProjectMemoryResponse,
    ProjectMemoryUpdate,
)
from api_agent.projects.catalog_models import ProjectCatalogVersion, ProjectTargetUrl
from api_agent.projects.models import Environment, Project

DEFAULT_MAX_MEMORIES = 5
MAX_MEMORY_PROMPT_CHARS = 2_400
MAX_SINGLE_MEMORY_PROMPT_CHARS = 360

_ASCII_TOKEN_RE = re.compile(r"[a-z0-9_./:-]{2,}", re.IGNORECASE)
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_MULTI_URL_ENV_PLACEHOLDER_RE = re.compile(r"^\d+\s*个目标\s*URL$")
_SENSITIVE_QUERY_KEY_RE = re.compile(
    r"^(?:(?:[a-z0-9]+[-_])?(?:api[-_]?key|token|secret|password|passwd|credential)"
    r"|key|auth|sig|signature|x[-_]api[-_]key|x[-_]auth[-_]token|x[-_]goog[-_]api[-_]key)$",
    re.IGNORECASE,
)

# 常见偏好自然语言 → 稳定语义键及默认任务类型映射，便于未手填语义键时仍可去重覆盖。
_PREFERENCE_INTENT_RULES: tuple[tuple[tuple[str, ...], str, MemoryTaskType], ...] = (
    (
        ("先列失败", "失败优先", "失败用例放前", "先看失败", "failed_first", "failed first"),
        "report.failed_first",
        "report",
    ),
    (
        ("结论先行", "先给结论", "先说结论", "conclusion_first"),
        "report.conclusion_first",
        "report",
    ),
    (
        ("表格", "markdown 表", "用表展示", "table_format"),
        "report.table_format",
        "report",
    ),
    (
        ("跨节点", "节点差异", "多节点对比", "node_comparison"),
        "report.node_comparison",
        "report",
    ),
    (
        ("分页", "末页", "翻页", "pagination"),
        "case.pagination_boundary",
        "case_design",
    ),
    (
        ("边界", "空值", "缺参", "越界", "非法类型"),
        "case.boundary_focus",
        "case_design",
    ),
    (
        ("简洁", "简短", "精简", "不要太长", "concise"),
        "response.concise",
        "general",
    ),
)

_TASK_TYPE_KEYWORDS: tuple[tuple[MemoryTaskType, tuple[str, ...]], ...] = (
    (
        "report",
        (
            "总结",
            "报告",
            "汇总",
            "概括",
            "验收结论",
            "风险总结",
            "汇报",
            "对比多节点",
            "summary",
            "report",
            "verdict",
        ),
    ),
    (
        "case_design",
        (
            "设计",
            "用例",
            "回归",
            "边界",
            "场景",
            "补测",
            "覆盖",
            "生成用例",
            "test case",
            "regression",
        ),
    ),
    (
        "debugging",
        (
            "解释",
            "排查",
            "为什么",
            "报错",
            "失败原因",
            "定位",
            "根因",
            "异常",
            "超时",
            "差异",
            "debug",
            "why",
            "fail",
        ),
    ),
    (
        "execution",
        (
            "开始测试",
            "执行测试",
            "跑一遍",
            "批量测试",
            "帮我测",
            "测一下",
            "测参数",
            "run test",
        ),
    ),
)

_TASK_TYPE_LABELS: dict[str, str] = {
    "general": "通用",
    "report": "验收总结",
    "case_design": "用例设计",
    "execution": "测试执行",
    "debugging": "排障分析",
}


def tokenize_mixed(text: str) -> set[str]:
    """中英文混合轻量分词：英文/路径词 + 中文双字切片与短词，用于关键词相关性打分。"""
    lowered = (text or "").lower()
    tokens: set[str] = set(_ASCII_TOKEN_RE.findall(lowered))
    for run in _CJK_RUN_RE.findall(lowered):
        if len(run) == 1:
            tokens.add(run)
        else:
            for idx in range(len(run) - 1):
                tokens.add(run[idx : idx + 2])
            if len(run) <= 4:
                tokens.add(run)
    return tokens


def redact_url(url: str | None) -> str:
    """剥离 URL 中的 userinfo 与敏感查询参数，防止凭据落入项目记忆表。"""
    raw = (url or "").strip()
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw[:500]
    if not parts.scheme or not parts.netloc:
        return raw[:500]

    netloc = parts.netloc
    if "@" in netloc:
        _, host_part = netloc.rsplit("@", 1)
        netloc = f"[redacted]@{host_part}"

    query = parts.query
    if query:
        pairs = parse_qsl(query, keep_blank_values=True)
        safe_pairs = [
            (k, "[redacted]" if _SENSITIVE_QUERY_KEY_RE.fullmatch(k) else v) for k, v in pairs
        ]
        query = urlencode(safe_pairs, doseq=True)
    return urlunsplit((parts.scheme, netloc, parts.path, query, parts.fragment))[:500]


def scrub_memory_payload(
    *,
    title: str = "",
    content: str = "",
    tags: list[str] | None = None,
    scope_json: dict[str, Any] | None = None,
    source_json: dict[str, Any] | None = None,
    target_url: str = "",
) -> tuple[str, str, list[str], dict[str, Any], dict[str, Any], str]:
    """在写入与启动扫描边界统一脱敏记忆文本、标签、范围和来源快照。"""
    raw_title = str(title or "")
    raw_content = str(content or "")
    raw_tags = [str(item or "") for item in (tags or ())]
    raw_scope = dict(scope_json) if isinstance(scope_json, dict) else {}
    raw_source = dict(source_json) if isinstance(source_json, dict) else {}
    safe_url = redact_url(target_url)

    context = Context()
    context.learn(
        {
            "title": raw_title,
            "content": raw_content,
            "tags": raw_tags,
            "scope": raw_scope,
            "source": raw_source,
            "target_url": safe_url,
        }
    )
    discovered: set[str] = set()
    _collect_nested_headers(raw_scope, discovered)
    _collect_nested_headers(raw_source, discovered)
    for text_field in (raw_title, raw_content, *raw_tags):
        if text_field and "bearer" in text_field.lower():
            for match in _BEARER_SECRET.finditer(text_field):
                token = match.group(1)
                if len(token) >= 4 and token not in _PLACEHOLDERS:
                    discovered.add(token)
        if text_field and '"' in text_field and ":" in text_field:
            for match in _LABELLED_PAIR.finditer(text_field):
                key, value = match.group(1), match.group(2)
                if is_sensitive_key(key) and len(value) >= 4 and value not in _PLACEHOLDERS:
                    discovered.add(value)
    _merge_secrets(context, discovered)

    clean_title = context.text(raw_title).strip()[:180] if raw_title else ""
    clean_content = context.text(raw_content).strip()[:1200] if raw_content else ""
    clean_tags = [cleaned[:48] for item in raw_tags if (cleaned := context.text(item).strip())][:12]
    clean_scope = _sanitize_json_payload(raw_scope, context)
    clean_source = _sanitize_json_payload(raw_source, context)
    if isinstance(clean_source, dict) and isinstance(clean_source.get("target_url"), str):
        clean_source["target_url"] = redact_url(clean_source["target_url"])
    safe_url = context.text(safe_url)[:500] if safe_url else ""
    return (
        clean_title,
        clean_content,
        clean_tags,
        clean_scope if isinstance(clean_scope, dict) else {},
        clean_source if isinstance(clean_source, dict) else {},
        safe_url,
    )


def infer_task_types(
    question: str, current_test: dict[str, Any] | None = None
) -> tuple[MemoryTaskType, set[MemoryTaskType]]:
    """根据本轮提问与工作台上下文推断主任务类型及命中的全部任务类型集合。"""
    text = (question or "").strip().lower()
    matched: list[MemoryTaskType] = []
    if text:
        for task_type, keywords in _TASK_TYPE_KEYWORDS:
            if any(kw in text for kw in keywords):
                matched.append(task_type)
    if matched:
        return matched[0], set(matched)
    if isinstance(current_test, dict):
        if current_test.get("endpoint") and current_test.get("assertions"):
            return "debugging", {"debugging"}
        if current_test.get("result_highlights"):
            return "report", {"report"}
    return "general", {"general"}


def infer_task_type(question: str, current_test: dict[str, Any] | None = None) -> MemoryTaskType:
    """根据本轮提问与工作台上下文推断主任务类型，用于按任务筛选项目偏好。"""
    primary, _ = infer_task_types(question, current_test)
    return primary


def infer_preference_key_and_task(
    *,
    explicit_key: str | None,
    explicit_task_type: MemoryTaskType,
    title: str,
    content: str,
) -> tuple[str, MemoryTaskType]:
    """为项目偏好解析稳定的语义键与任务类型，确保同一偏好更新时幂等覆盖。"""
    combined = f"{title} {content}".strip().lower()
    if explicit_key:
        task_type = explicit_task_type
        if task_type == "general":
            if explicit_key.startswith("report."):
                task_type = "report"
            elif explicit_key.startswith("case."):
                task_type = "case_design"
            elif explicit_key.startswith("debug."):
                task_type = "debugging"
            elif explicit_key.startswith("exec."):
                task_type = "execution"
        return explicit_key, task_type

    for keywords, preset_key, preset_task in _PREFERENCE_INTENT_RULES:
        if any(kw in combined for kw in keywords):
            resolved_task = preset_task if explicit_task_type == "general" else explicit_task_type
            return preset_key, resolved_task

    normalized = re.sub(r"\s+", " ", combined).strip()
    digest = hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:10]
    return f"{explicit_task_type}.pref_{digest}", explicit_task_type


def _serialize_memory(
    record: ProjectMemory, *, deduplicated: bool = False
) -> ProjectMemoryResponse:
    return ProjectMemoryResponse.model_validate(record).model_copy(
        update={"deduplicated": deduplicated}
    )


def _format_observed_date(value: datetime | None) -> str:
    dt = as_utc(value)
    if dt is None:
        return "未知日期"
    return dt.strftime("%Y-%m-%d")


def _clip(text: str, max_chars: int) -> str:
    cleaned = (text or "").strip()
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max(1, max_chars - 1)].rstrip() + "…"


@dataclass
class ResolvedWorkbenchContext:
    """后端独立解析并校验归属后的工作台上下文，用于范围匹配与项目隔离。"""

    project_id: str
    task_type: MemoryTaskType = "general"
    matched_task_types: set[MemoryTaskType] = field(default_factory=lambda: {"general"})
    run_id: str | None = None
    environment_id: str | None = None
    environment_name: str = ""
    target_url_id: str | None = None
    target_label: str = ""
    target_url: str = ""
    selected_target_url_ids: set[str] = field(default_factory=set)
    pinned_endpoint_key: str = ""
    mentioned_endpoint_keys: set[str] = field(default_factory=set)
    selected_endpoint_keys: set[str] = field(default_factory=set)
    current_catalog_version: int | None = None


@dataclass
class RetrievedMemoryHit:
    """命中的单条项目记忆及本轮适用范围评估结论。"""

    memory: ProjectMemoryResponse
    score: float
    prompt_tag: str
    # exact | different_environment | outdated_catalog | different_target | stale_scope
    scope_match: str
    scope_note: str = ""
    is_historical_observation: bool = False

    def to_memory_ref_block(self) -> dict[str, Any] | None:
        """为带来源运行的历史发现生成可点击回看原运行证据的结构化块。"""
        mem = self.memory
        if mem.kind != "finding" or not mem.source_run_id:
            return None
        src = mem.source_json if isinstance(mem.source_json, dict) else {}
        label = mem.title or mem.endpoint_key or "历史验收发现"
        return {
            "type": "memory_ref",
            "memory_id": mem.id,
            "prompt_tag": self.prompt_tag,
            "kind": mem.kind,
            "label": _clip(label, 90),
            "project_id": mem.project_id,
            "run_id": mem.source_run_id,
            "run_name": str(src.get("run_name") or ""),
            "evidence_id": mem.source_evidence_id,
            "target_url_id": mem.target_url_id,
            "target_label": mem.target_label,
            "target_url": mem.target_url,
            "endpoint_key": mem.endpoint_key,
            "case_id": str(src.get("case_id") or "") or None,
            "case_name": str(src.get("case_name") or ""),
            "round_index": src.get("round_index"),
            "environment_name": mem.environment_name,
            "catalog_version": mem.catalog_version,
            "observed_at": mem.observed_at.isoformat() if mem.observed_at else None,
            "scope_match": self.scope_match,
            "scope_note": self.scope_note,
            "is_historical_observation": self.is_historical_observation,
        }


@dataclass
class RetrievedMemoryBundle:
    """单轮对话检索结果：包含受预算约束的提示词文本与可溯源命中清单。"""

    project_id: str | None = None
    task_type: MemoryTaskType = "general"
    hits: list[RetrievedMemoryHit] = field(default_factory=list)
    prompt_block: str = ""
    truncated: bool = False

    @property
    def has_failed_first_preference(self) -> bool:
        return any(
            h.memory.kind == "preference" and h.memory.memory_key == "report.failed_first"
            for h in self.hits
        )

    def finding_ref_blocks(self) -> list[dict[str, Any]]:
        blocks: list[dict[str, Any]] = []
        for hit in self.hits:
            block = hit.to_memory_ref_block()
            if block is not None:
                blocks.append(block)
        return blocks

    def subagent_hints(self, max_chars: int = 900) -> str:
        """提炼给用例生成子 Agent 的精简项目记忆提示（不覆盖安全权限）。"""
        if not self.hits:
            return ""
        lines: list[str] = []
        used = 0
        for hit in self.hits:
            mem = hit.memory
            if mem.kind == "preference":
                line = f"- [偏好 {mem.memory_key or mem.task_type}] {_clip(mem.content, 160)}"
            else:
                scope_bits = [
                    b
                    for b in (
                        mem.environment_name,
                        mem.target_label,
                        mem.endpoint_key,
                        f"v{mem.catalog_version}" if mem.catalog_version is not None else "",
                        _format_observed_date(mem.observed_at),
                    )
                    if b
                ]
                prefix = "历史观察" if hit.is_historical_observation else "历史发现"
                line = f"- [{prefix} · {' / '.join(scope_bits)}] {_clip(mem.content, 180)}"
            if used + len(line) + 1 > max_chars and lines:
                break
            lines.append(line)
            used += len(line) + 1
        return "\n".join(lines)


class ProjectMemoryService:
    """项目工作台长期记忆服务（偏好幂等保存、验收发现溯源收藏、CRUD 与每轮检索排序）。"""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def _require_project(self, project_id: str) -> Project:
        project = await self.session.get(Project, project_id)
        if project is None:
            raise not_found("Project")
        return project

    async def _validate_optional_environment(
        self, project_id: str, environment_id: str | None
    ) -> Environment | None:
        if not environment_id:
            return None
        env = await self.session.get(Environment, environment_id)
        if env is None:
            raise not_found("Environment")
        if env.project_id != project_id:
            raise ApiError(403, "ownership_mismatch", "指定的运行环境不属于当前项目")
        return env

    async def _validate_optional_target(
        self, project_id: str, target_url_id: str | None
    ) -> ProjectTargetUrl | None:
        if not target_url_id:
            return None
        target = await self.session.get(ProjectTargetUrl, target_url_id)
        if target is None:
            raise not_found("ProjectTargetUrl")
        if target.project_id != project_id:
            raise ApiError(403, "ownership_mismatch", "指定的目标节点不属于当前项目")
        return target

    async def list_memories(
        self,
        project_id: str,
        *,
        kind: str | None = None,
        status: str | None = None,
        endpoint_key: str | None = None,
        q: str | None = None,
        include_archived: bool = False,
    ) -> ProjectMemoryListResponse:
        """列出项目记忆（严格按 project_id 隔离，默认返回全部活跃记录，支持筛选与搜索）。"""
        await self._require_project(project_id)
        stmt = (
            select(ProjectMemory)
            .where(ProjectMemory.project_id == project_id)
            .order_by(ProjectMemory.updated_at.desc(), ProjectMemory.id.desc())
        )
        if kind in {"preference", "finding"}:
            stmt = stmt.where(ProjectMemory.kind == kind)
        if status in {"active", "archived"}:
            stmt = stmt.where(ProjectMemory.status == status)
        elif not include_archived:
            stmt = stmt.where(ProjectMemory.status == "active")
        if endpoint_key and endpoint_key.strip():
            stmt = stmt.where(ProjectMemory.endpoint_key == endpoint_key.strip())

        rows = list((await self.session.scalars(stmt)).all())
        if q and q.strip():
            needle = q.strip().lower()
            rows = [
                r
                for r in rows
                if needle in (r.title or "").lower()
                or needle in (r.content or "").lower()
                or needle in (r.memory_key or "").lower()
                or needle in (r.endpoint_key or "").lower()
                or needle in (r.target_label or "").lower()
                or needle in (r.environment_name or "").lower()
                or any(needle in str(t).lower() for t in (r.tags or []))
            ]

        all_active = (
            await self.session.scalars(
                select(ProjectMemory.id).where(
                    ProjectMemory.project_id == project_id,
                    ProjectMemory.status == "active",
                )
            )
        ).all()
        items = [_serialize_memory(r) for r in rows]
        return ProjectMemoryListResponse(
            project_id=project_id,
            total=len(items),
            active_count=len(all_active),
            items=items,
        )

    async def get_memory(self, project_id: str, memory_id: str) -> ProjectMemoryResponse:
        """读取单条项目记忆并校验归属当前项目。"""
        await self._require_project(project_id)
        row = await self.session.get(ProjectMemory, memory_id)
        if row is None or row.project_id != project_id:
            raise not_found("ProjectMemory")
        return _serialize_memory(row)

    async def save_preference(
        self,
        project_id: str,
        payload: ProjectMemoryPreferenceCreate,
    ) -> ProjectMemoryResponse:
        """保存或按稳定语义键幂等更新一条项目测试偏好（校验归属、脱敏、去重）。"""
        await self._require_project(project_id)
        env = await self._validate_optional_environment(project_id, payload.environment_id)
        target = await self._validate_optional_target(project_id, payload.target_url_id)
        if payload.source_run_id:
            run = await self.session.get(AcceptanceRun, payload.source_run_id)
            if run is None:
                raise not_found("AcceptanceRun")
            if run.project_id != project_id:
                raise ApiError(403, "ownership_mismatch", "来源验收运行不属于当前项目")

        source_json: dict[str, Any] = {}
        if payload.source_excerpt:
            source_json["excerpt"] = payload.source_excerpt
        if payload.source_thread_id:
            source_json["thread_id"] = payload.source_thread_id
        if payload.source_message_id:
            source_json["message_id"] = payload.source_message_id

        clean_title, clean_content, clean_tags, clean_scope, clean_source, clean_url = (
            scrub_memory_payload(
                title=payload.title,
                content=payload.content,
                tags=payload.tags,
                scope_json={"task_type": payload.task_type},
                source_json=source_json,
                target_url=target.base_url if target and target.base_url else "",
            )
        )
        if not clean_content:
            raise ApiError(422, "empty_memory_content", "偏好内容不能为空")

        memory_key, task_type = infer_preference_key_and_task(
            explicit_key=payload.memory_key,
            explicit_task_type=payload.task_type,
            title=clean_title,
            content=clean_content,
        )
        if not clean_title:
            clean_title = _clip(clean_content, 48)
        dedupe_key = f"pref:{memory_key}"
        env_name = env.name if env else payload.environment_name.strip()[:80]
        target_label = target.label if target else ""
        endpoint_key = payload.endpoint_key.strip()[:320]
        clean_scope["task_type"] = task_type

        existing = await self.session.scalar(
            select(ProjectMemory).where(
                ProjectMemory.project_id == project_id,
                ProjectMemory.kind == "preference",
                ProjectMemory.dedupe_key == dedupe_key,
            )
        )
        now = utc_now()
        if existing is not None:
            existing.memory_key = memory_key
            existing.title = clean_title
            existing.content = clean_content
            existing.task_type = task_type
            existing.environment_id = env.id if env else None
            existing.environment_name = env_name
            existing.target_url_id = target.id if target else None
            existing.target_label = target_label
            existing.target_url = clean_url
            existing.endpoint_key = endpoint_key
            existing.scope_json = clean_scope
            existing.source_type = payload.source_type
            existing.source_run_id = payload.source_run_id
            existing.source_thread_id = payload.source_thread_id
            existing.source_message_id = payload.source_message_id
            existing.source_json = clean_source
            existing.tags = clean_tags
            existing.status = "active"
            existing.updated_at = now
            await self.session.commit()
            await self.session.refresh(existing)
            return _serialize_memory(existing, deduplicated=True)

        row = ProjectMemory(
            project_id=project_id,
            kind="preference",
            memory_key=memory_key,
            dedupe_key=dedupe_key,
            title=clean_title,
            content=clean_content,
            task_type=task_type,
            environment_id=env.id if env else None,
            environment_name=env_name,
            target_url_id=target.id if target else None,
            target_label=target_label,
            target_url=clean_url,
            endpoint_key=endpoint_key,
            catalog_version=None,
            scope_json=clean_scope,
            source_type=payload.source_type,
            source_run_id=payload.source_run_id,
            source_evidence_id=None,
            source_thread_id=payload.source_thread_id,
            source_message_id=payload.source_message_id,
            source_json=clean_source,
            tags=clean_tags,
            status="active",
            observed_at=None,
            updated_at=now,
        )
        self.session.add(row)
        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            raced = await self.session.scalar(
                select(ProjectMemory).where(
                    ProjectMemory.project_id == project_id,
                    ProjectMemory.kind == "preference",
                    ProjectMemory.dedupe_key == dedupe_key,
                )
            )
            if raced is None:
                raise
            raced.title = clean_title
            raced.content = clean_content
            raced.task_type = task_type
            raced.status = "active"
            raced.updated_at = utc_now()
            await self.session.commit()
            await self.session.refresh(raced)
            return _serialize_memory(raced, deduplicated=True)

        await self.session.refresh(row)
        return _serialize_memory(row, deduplicated=False)

    async def save_finding(
        self,
        project_id: str,
        payload: ProjectMemoryFindingCreate,
    ) -> ProjectMemoryResponse:
        """从已完成的持久化验收结果读取证据，校验归属、脱敏并按证据引用去重保存历史发现。"""
        await self._require_project(project_id)
        run = await self.session.get(AcceptanceRun, payload.run_id)
        if run is None:
            raise not_found("AcceptanceRun")
        if run.project_id != project_id:
            raise ApiError(403, "ownership_mismatch", "指定的验收运行不属于当前项目")
        if run.status in {"queued", "running"}:
            raise ApiError(409, "run_not_completed", "仅支持收藏已完成的验收运行发现")

        # 若传入 target_url_id，先校验其归属（避免绑定到其他项目的目标节点）
        target_row: ProjectTargetUrl | None = None
        if payload.target_url_id:
            target_row = await self.session.get(ProjectTargetUrl, payload.target_url_id)
            if target_row is not None and target_row.project_id != project_id:
                raise ApiError(403, "ownership_mismatch", "指定的目标节点不属于当前项目")

        # 1. 从 acceptance_evidence 回查服务端已落库的结构化证据
        primary_ev: AcceptanceEvidence | None = None
        if payload.evidence_id:
            primary_ev = await self.session.get(AcceptanceEvidence, payload.evidence_id)
            if primary_ev is None:
                raise not_found("AcceptanceEvidence")
            if primary_ev.run_id != run.id:
                raise ApiError(403, "ownership_mismatch", "指定的验收证据不属于该验收运行")
            if payload.target_url_id and primary_ev.target_url_id != payload.target_url_id:
                raise ApiError(400, "evidence_target_mismatch", "证据与目标节点不匹配")
        else:
            ev_stmt = select(AcceptanceEvidence).where(AcceptanceEvidence.run_id == run.id)
            if payload.target_url_id:
                ev_stmt = ev_stmt.where(AcceptanceEvidence.target_url_id == payload.target_url_id)
            if payload.endpoint_key:
                ev_stmt = ev_stmt.where(AcceptanceEvidence.target_key == payload.endpoint_key)
            if payload.case_id:
                ev_stmt = ev_stmt.where(AcceptanceEvidence.case_id == payload.case_id)
            if payload.round_index is not None:
                ev_stmt = ev_stmt.where(AcceptanceEvidence.round_index == payload.round_index)
            candidates = list((await self.session.scalars(ev_stmt)).all())
            if candidates:
                # 确定性选择最核心的异常/失败断言作为 canonical 证据，保障重复收藏稳定去重。
                candidates.sort(
                    key=lambda ev: (
                        0 if ev.passed is False else (1 if ev.passed is None else 2),
                        -ev.round_index,
                        ev.assertion_index if ev.assertion_index is not None else 9999,
                        ev.id,
                    )
                )
                primary_ev = candidates[0]

        # 2. 结合 run.url_summaries 补充节点/用例上下文（兼容跳过用例等无 evidence 行场景）
        matched_url_sum, matched_ep_sum, matched_case_sum, matched_round = self._find_summary_match(
            run.url_summaries or [],
            target_url_id=payload.target_url_id
            or (primary_ev.target_url_id if primary_ev else None),
            endpoint_key=payload.endpoint_key or (primary_ev.target_key if primary_ev else None),
            case_id=payload.case_id or (primary_ev.case_id if primary_ev else None),
            round_index=payload.round_index
            if payload.round_index is not None
            else (primary_ev.round_index if primary_ev else None),
        )

        if primary_ev is None and matched_ep_sum is None and matched_url_sum is None:
            raise ApiError(
                404,
                "finding_evidence_not_found",
                "未在该次已完成的验收运行中找到对应的已落库结果证据",
            )

        # 若目标 ID 未在 project_target_urls 中（历史已删），仍需确认它确实属于该次运行
        resolved_target_id = (
            (primary_ev.target_url_id if primary_ev else None)
            or (str(matched_url_sum.get("target_url_id") or "") if matched_url_sum else None)
            or payload.target_url_id
        )
        if resolved_target_id == "":
            resolved_target_id = None
        if resolved_target_id and target_row is None:
            checked_target = await self.session.get(ProjectTargetUrl, resolved_target_id)
            if checked_target is not None:
                if checked_target.project_id != project_id:
                    raise ApiError(403, "ownership_mismatch", "目标节点不属于当前项目")
                target_row = checked_target
            else:
                # 仅允许保留已删除的历史目标引用，但不绑定外键以避免 SQLite FK 违例
                resolved_target_id = None

        resolved_env_id = run.environment_id
        env_name = ""
        if resolved_env_id:
            env_row = await self.session.get(Environment, resolved_env_id)
            if env_row is not None and env_row.project_id == project_id:
                env_name = env_row.name
            else:
                resolved_env_id = None
        if not resolved_env_id and payload.environment_id:
            env_row = await self._validate_optional_environment(project_id, payload.environment_id)
            if env_row is not None:
                resolved_env_id = env_row.id
                env_name = env_row.name
        if not env_name:
            raw_run_env = (run.environment_name or "").strip()
            if raw_run_env and not _MULTI_URL_ENV_PLACEHOLDER_RE.fullmatch(raw_run_env):
                env_name = raw_run_env

        service_name = (
            (primary_ev.service_name if primary_ev else "")
            or (str(matched_url_sum.get("service_name") or "") if matched_url_sum else "")
            or (target_row.service_name if target_row else "")
        )
        target_label = (
            (primary_ev.target_label if primary_ev else "")
            or (str(matched_url_sum.get("label") or "") if matched_url_sum else "")
            or (target_row.label if target_row else "")
        )
        raw_target_url = (
            (primary_ev.target_url if primary_ev else "")
            or (str(matched_url_sum.get("base_url") or "") if matched_url_sum else "")
            or (target_row.base_url or "" if target_row else "")
        )
        resolved_endpoint = (
            (primary_ev.target_key if primary_ev else "")
            or (str(matched_ep_sum.get("endpoint_key") or "") if matched_ep_sum else "")
            or (payload.endpoint_key or "")
        ).strip()[:320]
        resolved_case_id = (
            (primary_ev.case_id if primary_ev else "")
            or (str(matched_case_sum.get("case_id") or "") if matched_case_sum else "")
            or (payload.case_id or "")
        )
        resolved_case_name = (primary_ev.case_name if primary_ev else "") or (
            str(matched_case_sum.get("case_name") or "") if matched_case_sum else ""
        )
        resolved_round = (
            primary_ev.round_index
            if primary_ev is not None
            else (
                matched_round.get("round_index")
                if isinstance(matched_round, dict)
                else payload.round_index
            )
        )
        http_status = (
            primary_ev.http_status
            if primary_ev is not None
            else (
                matched_round.get("http_status")
                if isinstance(matched_round, dict)
                else (matched_case_sum.get("http_status") if matched_case_sum else None)
            )
        )
        error_kind = (
            primary_ev.error_kind
            if primary_ev is not None
            else (
                matched_round.get("error_kind")
                if isinstance(matched_round, dict)
                else (matched_case_sum.get("error_kind") if matched_case_sum else None)
            )
        )
        category = (
            primary_ev.category
            if primary_ev is not None
            else (
                str(matched_case_sum.get("category") or "functional")
                if matched_case_sum
                else "functional"
            )
        )
        observed_at = (
            as_utc(primary_ev.created_at)
            if primary_ev is not None and primary_ev.created_at is not None
            else (as_utc(run.ended_at) or as_utc(run.created_at) or utc_now())
        )

        # 生成服务端结构化简短描述与默认标题
        auto_title, auto_content = self._build_finding_summary(
            run=run,
            env_name=env_name,
            target_label=target_label,
            endpoint_key=resolved_endpoint,
            case_name=resolved_case_name,
            round_index=resolved_round,
            http_status=http_status,
            error_kind=error_kind,
            primary_ev=primary_ev,
            matched_case_sum=matched_case_sum,
            matched_ep_sum=matched_ep_sum,
        )
        final_title = payload.title or auto_title
        final_content = payload.content or auto_content

        # 构建不可变来源快照，确保回复和记忆面板都能准确回看原运行证据
        source_json: dict[str, Any] = {
            "run_id": run.id,
            "run_name": run.name,
            "run_status": run.status,
            "run_verdict": run.verdict,
            "evidence_id": primary_ev.id if primary_ev else None,
            "evidence_key": primary_ev.evidence_key if primary_ev else None,
            "service_name": service_name,
            "target_url_id": resolved_target_id or payload.target_url_id,
            "target_label": target_label,
            "target_url": raw_target_url,
            "endpoint_key": resolved_endpoint,
            "case_id": resolved_case_id or None,
            "case_name": resolved_case_name,
            "case_version": primary_ev.case_version if primary_ev else None,
            "category": category,
            "round_index": resolved_round,
            "http_status": http_status,
            "latency_ms": primary_ev.latency_ms if primary_ev else None,
            "error_kind": error_kind,
            "passed": primary_ev.passed if primary_ev else None,
            "assertion_kind": primary_ev.kind if primary_ev else None,
            "pointer": primary_ev.pointer if primary_ev else "",
            "expected": primary_ev.expected if primary_ev else None,
            "actual": primary_ev.actual if primary_ev else None,
            "message": primary_ev.message if primary_ev else "",
            "environment_id": resolved_env_id,
            "environment_name": env_name,
            "catalog_version": run.catalog_version,
            "observed_at": observed_at.isoformat(),
        }
        scope_json: dict[str, Any] = {
            "environment_id": resolved_env_id,
            "environment_name": env_name,
            "target_url_id": resolved_target_id or payload.target_url_id,
            "target_label": target_label,
            "service_name": service_name,
            "endpoint_key": resolved_endpoint,
            "catalog_version": run.catalog_version,
            "category": category,
        }

        clean_title, clean_content, clean_tags, clean_scope, clean_source, clean_url = (
            scrub_memory_payload(
                title=final_title,
                content=final_content,
                tags=payload.tags or [category],
                scope_json=scope_json,
                source_json=source_json,
                target_url=raw_target_url,
            )
        )
        if not clean_content:
            raise ApiError(422, "empty_memory_content", "验收发现描述不能为空")

        # 历史发现严格按证据引用去重
        if primary_ev is not None:
            dedupe_key = f"finding:run:{run.id}:ev:{primary_ev.id}"
        else:
            raw_sig = (
                f"{run.id}|{resolved_target_id or payload.target_url_id or ''}|"
                f"{resolved_endpoint}|{resolved_case_id}|{resolved_round}"
            )
            dedupe_key = f"finding:ref:{hashlib.sha1(raw_sig.encode('utf-8')).hexdigest()[:24]}"

        task_type: MemoryTaskType = payload.task_type or "case_design"
        existing = await self.session.scalar(
            select(ProjectMemory).where(
                ProjectMemory.project_id == project_id,
                ProjectMemory.kind == "finding",
                ProjectMemory.dedupe_key == dedupe_key,
            )
        )
        now = utc_now()
        if existing is not None:
            existing.title = clean_title
            existing.content = clean_content
            existing.task_type = task_type
            existing.environment_id = resolved_env_id
            existing.environment_name = env_name
            existing.target_url_id = resolved_target_id
            existing.target_label = target_label
            existing.target_url = clean_url
            existing.endpoint_key = resolved_endpoint
            existing.catalog_version = run.catalog_version
            existing.scope_json = clean_scope
            existing.source_type = "acceptance_finding"
            existing.source_run_id = run.id
            existing.source_evidence_id = primary_ev.id if primary_ev else None
            existing.source_json = clean_source
            existing.tags = clean_tags
            existing.status = "active"
            existing.observed_at = observed_at
            existing.updated_at = now
            await self.session.commit()
            await self.session.refresh(existing)
            return _serialize_memory(existing, deduplicated=True)

        row = ProjectMemory(
            project_id=project_id,
            kind="finding",
            memory_key=None,
            dedupe_key=dedupe_key,
            title=clean_title,
            content=clean_content,
            task_type=task_type,
            environment_id=resolved_env_id,
            environment_name=env_name,
            target_url_id=resolved_target_id,
            target_label=target_label,
            target_url=clean_url,
            endpoint_key=resolved_endpoint,
            catalog_version=run.catalog_version,
            scope_json=clean_scope,
            source_type="acceptance_finding",
            source_run_id=run.id,
            source_evidence_id=primary_ev.id if primary_ev else None,
            source_thread_id=None,
            source_message_id=None,
            source_json=clean_source,
            tags=clean_tags,
            status="active",
            observed_at=observed_at,
            updated_at=now,
        )
        self.session.add(row)
        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            raced = await self.session.scalar(
                select(ProjectMemory).where(
                    ProjectMemory.project_id == project_id,
                    ProjectMemory.kind == "finding",
                    ProjectMemory.dedupe_key == dedupe_key,
                )
            )
            if raced is None:
                raise
            raced.title = clean_title
            raced.content = clean_content
            raced.status = "active"
            raced.updated_at = utc_now()
            await self.session.commit()
            await self.session.refresh(raced)
            return _serialize_memory(raced, deduplicated=True)

        await self.session.refresh(row)
        return _serialize_memory(row, deduplicated=False)

    async def update_memory(
        self,
        project_id: str,
        memory_id: str,
        payload: ProjectMemoryUpdate,
    ) -> ProjectMemoryResponse:
        """编辑已有记忆内容、语义键、适用范围或启停状态；变更后立即生效于下一轮读取。"""
        await self._require_project(project_id)
        row = await self.session.get(ProjectMemory, memory_id)
        if row is None or row.project_id != project_id:
            raise not_found("ProjectMemory")

        next_title = payload.title if payload.title is not None else row.title
        next_content = payload.content if payload.content is not None else row.content
        next_tags = payload.tags if payload.tags is not None else list(row.tags or [])
        next_env_id = row.environment_id
        next_env_name = row.environment_name

        if payload.environment_id is not None:
            env = await self._validate_optional_environment(project_id, payload.environment_id)
            next_env_id = env.id if env else None
            next_env_name = env.name if env else ""
        elif payload.environment_name is not None:
            next_env_name = payload.environment_name.strip()[:80]

        next_endpoint = (
            payload.endpoint_key.strip()[:320]
            if payload.endpoint_key is not None
            else row.endpoint_key
        )
        next_task_type = payload.task_type or row.task_type
        next_status = payload.status or row.status

        if payload.memory_key is not None and row.kind == "preference":
            next_dedupe = f"pref:{payload.memory_key}"
            if next_dedupe != row.dedupe_key:
                clash = await self.session.scalar(
                    select(ProjectMemory.id).where(
                        ProjectMemory.project_id == project_id,
                        ProjectMemory.kind == "preference",
                        ProjectMemory.dedupe_key == next_dedupe,
                        ProjectMemory.id != row.id,
                    )
                )
                if clash is not None:
                    raise conflict(
                        "memory_key_exists",
                        f"语义键 {payload.memory_key} 已存在另一条项目偏好",
                    )
                row.memory_key = payload.memory_key
                row.dedupe_key = next_dedupe

        clean_title, clean_content, clean_tags, clean_scope, clean_source, clean_url = (
            scrub_memory_payload(
                title=next_title,
                content=next_content,
                tags=next_tags,
                scope_json={**(row.scope_json or {}), "task_type": next_task_type},
                source_json=row.source_json or {},
                target_url=row.target_url,
            )
        )
        if not clean_content:
            raise ApiError(422, "empty_memory_content", "记忆内容不能为空")

        row.title = clean_title or _clip(clean_content, 48)
        row.content = clean_content
        row.task_type = next_task_type
        row.environment_id = next_env_id
        row.environment_name = next_env_name
        row.endpoint_key = next_endpoint
        row.scope_json = clean_scope
        row.source_json = clean_source
        row.target_url = clean_url
        row.tags = clean_tags
        row.status = next_status
        row.updated_at = utc_now()

        await self.session.commit()
        await self.session.refresh(row)
        return _serialize_memory(row)

    async def delete_memory(self, project_id: str, memory_id: str) -> None:
        """永久删除指定项目的单条记忆（校验归属，删除后下一轮对话不再读取）。"""
        await self._require_project(project_id)
        row = await self.session.get(ProjectMemory, memory_id)
        if row is None or row.project_id != project_id:
            raise not_found("ProjectMemory")
        await self.session.delete(row)
        await self.session.commit()

    @staticmethod
    def _find_summary_match(
        url_summaries: list[dict[str, Any]],
        *,
        target_url_id: str | None,
        endpoint_key: str | None,
        case_id: str | None,
        round_index: int | None,
    ) -> tuple[
        dict[str, Any] | None,
        dict[str, Any] | None,
        dict[str, Any] | None,
        dict[str, Any] | None,
    ]:
        for u in url_summaries:
            if not isinstance(u, dict):
                continue
            if target_url_id and u.get("target_url_id") != target_url_id:
                continue
            eps = u.get("endpoints") if isinstance(u.get("endpoints"), list) else []
            if not endpoint_key and not case_id:
                return u, eps[0] if eps else None, None, None
            for ep in eps:
                if not isinstance(ep, dict):
                    continue
                if endpoint_key and ep.get("endpoint_key") != endpoint_key:
                    continue
                cases = ep.get("cases") if isinstance(ep.get("cases"), list) else []
                if case_id:
                    for c in cases:
                        if not isinstance(c, dict) or c.get("case_id") != case_id:
                            continue
                        rounds = c.get("rounds") if isinstance(c.get("rounds"), list) else []
                        chosen_round = None
                        if round_index is not None:
                            chosen_round = next(
                                (
                                    rd
                                    for rd in rounds
                                    if isinstance(rd, dict) and rd.get("round_index") == round_index
                                ),
                                None,
                            )
                        if chosen_round is None and rounds:
                            chosen_round = rounds[-1]
                        return u, ep, c, chosen_round
                else:
                    # 优先取该接口下的失败用例
                    chosen_case = next(
                        (c for c in cases if isinstance(c, dict) and c.get("status") == "failed"),
                        cases[0] if cases else None,
                    )
                    chosen_round = None
                    if isinstance(chosen_case, dict):
                        rounds = (
                            chosen_case.get("rounds")
                            if isinstance(chosen_case.get("rounds"), list)
                            else []
                        )
                        if round_index is not None:
                            chosen_round = next(
                                (
                                    rd
                                    for rd in rounds
                                    if isinstance(rd, dict) and rd.get("round_index") == round_index
                                ),
                                None,
                            )
                        if chosen_round is None and rounds:
                            chosen_round = rounds[-1]
                    return u, ep, chosen_case, chosen_round
        return None, None, None, None

    @staticmethod
    def _build_finding_summary(
        *,
        run: AcceptanceRun,
        env_name: str,
        target_label: str,
        endpoint_key: str,
        case_name: str,
        round_index: int | None,
        http_status: int | None,
        error_kind: str | None,
        primary_ev: AcceptanceEvidence | None,
        matched_case_sum: dict[str, Any] | None,
        matched_ep_sum: dict[str, Any] | None,
    ) -> tuple[str, str]:
        title_parts = [p for p in (endpoint_key, case_name) if p]
        title = " · ".join(title_parts) if title_parts else (run.name or "验收发现")

        loc_parts = [
            p
            for p in (
                env_name,
                target_label,
                endpoint_key,
                f"目录 v{run.catalog_version}" if run.catalog_version else "",
            )
            if p
        ]
        status_label = "观测"
        if primary_ev is not None:
            status_label = (
                "通过"
                if primary_ev.passed is True
                else ("失败" if primary_ev.passed is False else "待确认")
            )
        elif isinstance(matched_case_sum, dict) and matched_case_sum.get("status"):
            status_label = {
                "passed": "通过",
                "failed": "失败",
                "skipped": "跳过",
                "insufficient_evidence": "待确认",
            }.get(str(matched_case_sum.get("status")), str(matched_case_sum.get("status")))
        elif isinstance(matched_ep_sum, dict) and matched_ep_sum.get("status"):
            status_label = str(matched_ep_sum.get("status"))

        detail_bits: list[str] = []
        if case_name:
            detail_bits.append(f"用例「{case_name}」")
        if round_index is not None:
            detail_bits.append(f"Round {round_index}")
        detail_bits.append(f"状态 {status_label}")
        if http_status is not None:
            detail_bits.append(f"HTTP {http_status}")
        if error_kind:
            detail_bits.append(f"错误 {error_kind}")

        assertion_note = ""
        if primary_ev is not None:
            ptr = f" {primary_ev.pointer}" if primary_ev.pointer else ""
            if primary_ev.message:
                assertion_note = f"：{primary_ev.kind}{ptr} — {primary_ev.message}"
            elif primary_ev.expected is not None or primary_ev.actual is not None:
                assertion_note = (
                    f"：{primary_ev.kind}{ptr}"
                    f"（期望 {primary_ev.expected} / 实际 {primary_ev.actual}）"
                )

        prefix = " · ".join(loc_parts)
        summary = (
            f"{prefix}：{'，'.join(detail_bits)}{assertion_note}"
            if prefix
            else (f"{'，'.join(detail_bits)}{assertion_note}")
        )
        return _clip(title, 180), _clip(summary, 600)

    # ---------- Read Path: Project Resolution + Scope-First Retrieval ----------

    async def resolve_workbench_context(
        self,
        *,
        question: str,
        history_id: str | None,
        current_test: dict[str, Any] | None,
    ) -> ResolvedWorkbenchContext | None:
        """独立解析工作台当前项目、环境、目标节点、接口与目录版本，并严格校验归属。"""
        ctx_map = current_test if isinstance(current_test, dict) else {}
        claimed_pid = str(ctx_map.get("project_id") or "").strip()
        claimed_run_id = str(ctx_map.get("run_id") or "").strip()
        clean_history_id = str(history_id or "").strip()

        run_from_history: AcceptanceRun | None = None
        proj_from_history: Project | None = None
        if clean_history_id and clean_history_id != "empty-project":
            run_from_history = await self.session.get(AcceptanceRun, clean_history_id)
            if run_from_history is None:
                proj_from_history = await self.session.get(Project, clean_history_id)

        verified_project: Project | None = None
        if claimed_pid:
            verified_project = await self.session.get(Project, claimed_pid)
        if verified_project is None and run_from_history is not None:
            verified_project = await self.session.get(Project, run_from_history.project_id)
        if verified_project is None and proj_from_history is not None:
            verified_project = proj_from_history
        if verified_project is None and claimed_run_id:
            run_from_ctx = await self.session.get(AcceptanceRun, claimed_run_id)
            if run_from_ctx is not None:
                verified_project = await self.session.get(Project, run_from_ctx.project_id)

        if verified_project is None:
            return None

        project_id = verified_project.id

        # 校验运行归属：跨项目 run_id 一律忽略，杜绝串项目污染
        resolved_run: AcceptanceRun | None = None
        for candidate_run_id in (claimed_run_id, clean_history_id):
            if not candidate_run_id:
                continue
            cand = (
                run_from_history
                if run_from_history is not None and run_from_history.id == candidate_run_id
                else await self.session.get(AcceptanceRun, candidate_run_id)
            )
            if cand is not None and cand.project_id == project_id:
                resolved_run = cand
                break

        # 校验环境归属
        env_id: str | None = None
        env_name = ""
        claimed_env_id = str(ctx_map.get("environment_id") or "").strip()
        if claimed_env_id:
            env_row = await self.session.get(Environment, claimed_env_id)
            if env_row is not None and env_row.project_id == project_id:
                env_id = env_row.id
                env_name = env_row.name
        if not env_name:
            claimed_env_name = str(ctx_map.get("environment_name") or "").strip()
            if claimed_env_name:
                env_name = claimed_env_name[:80]
        if not env_id and not env_name and resolved_run is not None:
            env_id = resolved_run.environment_id
            env_name = (resolved_run.environment_name or "").strip()

        # 校验目标节点归属
        project_targets = list(
            (
                await self.session.scalars(
                    select(ProjectTargetUrl).where(ProjectTargetUrl.project_id == project_id)
                )
            ).all()
        )
        targets_by_id = {t.id: t for t in project_targets}

        target_url_id: str | None = None
        target_label = ""
        target_url = ""
        claimed_target_id = str(ctx_map.get("target_url_id") or "").strip()
        if claimed_target_id and claimed_target_id in targets_by_id:
            t_row = targets_by_id[claimed_target_id]
            target_url_id = t_row.id
            target_label = t_row.label
            target_url = redact_url(t_row.base_url)

        selected_target_ids: set[str] = set()
        raw_selected_targets = ctx_map.get("selected_target_url_ids")
        if isinstance(raw_selected_targets, list):
            for tid in raw_selected_targets:
                s = str(tid or "").strip()
                if s in targets_by_id:
                    selected_target_ids.add(s)
        if target_url_id:
            selected_target_ids.add(target_url_id)

        # 解析当前生效目录版本（优先页面选中且属于本项目的版本，其次最新目录版本，再回落到运行版本）
        latest_catalog = await self.session.scalar(
            select(ProjectCatalogVersion)
            .where(ProjectCatalogVersion.project_id == project_id)
            .order_by(ProjectCatalogVersion.version.desc())
            .limit(1)
        )
        active_catalog = latest_catalog
        raw_cat_ver = ctx_map.get("catalog_version")
        if isinstance(raw_cat_ver, int) and raw_cat_ver >= 1:
            matched_cat = await self.session.scalar(
                select(ProjectCatalogVersion).where(
                    ProjectCatalogVersion.project_id == project_id,
                    ProjectCatalogVersion.version == raw_cat_ver,
                )
            )
            if matched_cat is not None:
                active_catalog = matched_cat
        current_catalog_version = (
            active_catalog.version
            if active_catalog is not None
            else (resolved_run.catalog_version if resolved_run is not None else None)
        )

        # 解析当前接口与问题中提到的接口（支持新会话未锁定节点时通过自然语言定位接口）
        pinned_endpoint_key = str(
            ctx_map.get("endpoint_key") or ctx_map.get("endpoint") or ""
        ).strip()
        selected_endpoints: set[str] = set()
        raw_sel_eps = ctx_map.get("selected_endpoint_keys")
        if isinstance(raw_sel_eps, list):
            for ek in raw_sel_eps:
                val = str(ek or "").strip()
                if val:
                    selected_endpoints.add(val)

        mentioned_endpoints: set[str] = set()
        q_lower = (question or "").lower()
        q_tokens = tokenize_mixed(question)
        if active_catalog is not None and isinstance(active_catalog.endpoints, list) and q_lower:
            for ep in active_catalog.endpoints:
                if not isinstance(ep, dict):
                    continue
                ek = str(ep.get("key") or "").strip()
                path = str(ep.get("path") or "").strip().lower()
                summary = str(ep.get("summary") or "").strip().lower()
                if not ek:
                    continue
                if ek.lower() in q_lower or (len(path) >= 4 and path in q_lower):
                    mentioned_endpoints.add(ek)
                    continue
                if summary and len(summary) >= 2 and summary in q_lower:
                    mentioned_endpoints.add(ek)
                    continue
                ep_tokens = tokenize_mixed(f"{summary} {path}")
                if ep_tokens and len(q_tokens & ep_tokens) >= 2:
                    mentioned_endpoints.add(ek)

        primary_task, matched_tasks = infer_task_types(question, ctx_map)
        return ResolvedWorkbenchContext(
            project_id=project_id,
            task_type=primary_task,
            matched_task_types=matched_tasks,
            run_id=resolved_run.id if resolved_run else None,
            environment_id=env_id,
            environment_name=env_name,
            target_url_id=target_url_id,
            target_label=target_label,
            target_url=target_url,
            selected_target_url_ids=selected_target_ids,
            pinned_endpoint_key=pinned_endpoint_key,
            mentioned_endpoint_keys=mentioned_endpoints,
            selected_endpoint_keys=selected_endpoints,
            current_catalog_version=current_catalog_version,
        )

    @staticmethod
    def _evaluate_finding_scope(
        mem: ProjectMemory,
        ctx: ResolvedWorkbenchContext,
    ) -> tuple[str, str, bool, float]:
        """评估历史发现与当前工作台范围的匹配度。

        返回 ``(scope_match, scope_note, is_historical, bonus)``。
        """
        mismatches: list[tuple[str, str]] = []
        bonus = 0.0

        # 1. 环境匹配
        if mem.environment_id or mem.environment_name:
            if ctx.environment_id or ctx.environment_name:
                env_same = bool(
                    (
                        ctx.environment_id
                        and mem.environment_id
                        and ctx.environment_id == mem.environment_id
                    )
                    or (
                        ctx.environment_name
                        and mem.environment_name
                        and ctx.environment_name.lower() == mem.environment_name.lower()
                    )
                )
                if env_same:
                    bonus += 1.6
                else:
                    old_env = mem.environment_name or "未知环境"
                    cur_env = ctx.environment_name or "未指定"
                    mismatches.append(
                        (
                            "different_environment",
                            f"环境不同（原记录：{old_env}，当前：{cur_env}）",
                        )
                    )
                    bonus -= 0.5

        # 2. 目录版本匹配
        if mem.catalog_version is not None and ctx.current_catalog_version is not None:
            if mem.catalog_version == ctx.current_catalog_version:
                bonus += 1.0
            else:
                mismatches.append(
                    (
                        "outdated_catalog",
                        f"接口目录版本已变更（原记录：v{mem.catalog_version}，当前：v{ctx.current_catalog_version}）",
                    )
                )
                bonus -= 0.35

        # 3. 目标节点匹配
        if mem.target_url_id or mem.target_url:
            target_same = bool(
                (mem.target_url_id and mem.target_url_id in ctx.selected_target_url_ids)
                or (ctx.target_url and mem.target_url and ctx.target_url == mem.target_url)
            )
            if target_same:
                bonus += 2.0
            elif ctx.target_url_id or ctx.selected_target_url_ids:
                mismatches.append(
                    (
                        "different_target",
                        f"目标节点不同（原记录：{mem.target_label or mem.target_url or '旧节点'}）",
                    )
                )
                bonus -= 0.25

        # 4. 接口匹配（精确锁定 / 问题提及 / 当前勾选）
        if mem.endpoint_key:
            if mem.endpoint_key == ctx.pinned_endpoint_key:
                bonus += 4.2
            elif mem.endpoint_key in ctx.mentioned_endpoint_keys:
                bonus += 3.8
            elif mem.endpoint_key in ctx.selected_endpoint_keys:
                bonus += 1.5

        if not mismatches:
            return "exact", "", False, bonus
        primary_code = mismatches[0][0] if len(mismatches) == 1 else "stale_scope"
        note = "；".join(msg for _, msg in mismatches)
        return primary_code, note, True, bonus

    @staticmethod
    def _lexical_relevance(query_tokens: set[str], query_lower: str, mem: ProjectMemory) -> float:
        if not query_tokens:
            return 0.0
        title_tokens = tokenize_mixed(f"{mem.title} {mem.endpoint_key} {mem.memory_key or ''}")
        body_tokens = tokenize_mixed(
            f"{mem.content} {mem.environment_name} {mem.target_label} {' '.join(mem.tags or [])}"
        )
        title_hits = len(query_tokens & title_tokens)
        body_hits = len(query_tokens & body_tokens)
        exact_ep_bonus = (
            1.8 if mem.endpoint_key and mem.endpoint_key.lower() in query_lower else 0.0
        )
        raw = title_hits * 2.2 + body_hits * 1.1 + exact_ep_bonus
        denom = max(len(query_tokens) * 1.8, 1.0)
        return round(min(raw / denom, 1.0), 4)

    async def retrieve_for_turn(
        self,
        *,
        question: str,
        history_id: str | None = None,
        current_test: dict[str, Any] | None = None,
        max_items: int = DEFAULT_MAX_MEMORIES,
        max_chars: int = MAX_MEMORY_PROMPT_CHARS,
    ) -> RetrievedMemoryBundle:
        """每轮模型调用前检索当前项目最相关的 3~5 条有效记忆，返回带长度上限的提示词与溯源块。"""
        ctx = await self.resolve_workbench_context(
            question=question,
            history_id=history_id,
            current_test=current_test,
        )
        if ctx is None:
            return RetrievedMemoryBundle()

        active_rows = list(
            (
                await self.session.scalars(
                    select(ProjectMemory)
                    .where(
                        ProjectMemory.project_id == ctx.project_id,
                        ProjectMemory.status == "active",
                    )
                    .order_by(ProjectMemory.updated_at.desc(), ProjectMemory.id.desc())
                )
            ).all()
        )
        if not active_rows:
            return RetrievedMemoryBundle(project_id=ctx.project_id, task_type=ctx.task_type)

        bounded_max = max(1, min(int(max_items), 5))
        query_lower = (question or "").strip().lower()
        query_tokens = tokenize_mixed(question)

        pref_candidates: list[tuple[float, ProjectMemory]] = []
        finding_candidates: list[tuple[float, ProjectMemory, str, str, bool]] = []

        for idx, row in enumerate(active_rows):
            recency_tie = max(0.0, 0.2 - idx * 0.005)
            lex = self._lexical_relevance(query_tokens, query_lower, row)

            if row.kind == "preference":
                # 偏好先按范围与任务类型筛选
                if (
                    row.environment_id
                    and ctx.environment_id
                    and row.environment_id != ctx.environment_id
                ):
                    continue
                if (
                    row.target_url_id
                    and ctx.selected_target_url_ids
                    and row.target_url_id not in ctx.selected_target_url_ids
                ):
                    continue
                if (
                    row.endpoint_key
                    and ctx.pinned_endpoint_key
                    and row.endpoint_key != ctx.pinned_endpoint_key
                    and row.endpoint_key not in ctx.mentioned_endpoint_keys
                    and row.endpoint_key not in ctx.selected_endpoint_keys
                ):
                    continue

                if row.task_type == ctx.task_type:
                    score = 3.5 + lex * 2.0 + recency_tie
                elif row.task_type in ctx.matched_task_types:
                    score = 3.0 + lex * 2.0 + recency_tie
                elif row.task_type == "general":
                    score = 2.0 + lex * 2.0 + recency_tie
                elif lex >= 0.25:
                    score = 1.2 + lex * 2.5 + recency_tie
                else:
                    continue

                if row.endpoint_key and (
                    row.endpoint_key == ctx.pinned_endpoint_key
                    or row.endpoint_key in ctx.mentioned_endpoint_keys
                ):
                    score += 1.5
                pref_candidates.append((score, row))
                continue

            if row.kind == "finding":
                scope_match, scope_note, is_historical, scope_bonus = self._evaluate_finding_scope(
                    row, ctx
                )
                exact_ep_hit = bool(
                    row.endpoint_key
                    and (
                        row.endpoint_key == ctx.pinned_endpoint_key
                        or row.endpoint_key in ctx.mentioned_endpoint_keys
                    )
                )
                selected_ep_hit = bool(
                    row.endpoint_key and row.endpoint_key in ctx.selected_endpoint_keys
                )
                # 相关性门禁：避免无关问答强行塞入不相关的历史发现
                relevant = (
                    exact_ep_hit
                    or lex >= 0.14
                    or (
                        selected_ep_hit
                        and bool(
                            ctx.matched_task_types
                            & {"report", "case_design", "debugging", "execution"}
                        )
                    )
                    or (
                        scope_match == "exact"
                        and (row.target_url_id in ctx.selected_target_url_ids)
                        and bool(ctx.matched_task_types & {"report", "case_design", "debugging"})
                    )
                )
                if not relevant:
                    continue
                total_score = scope_bonus + lex * 5.0 + recency_tie
                finding_candidates.append(
                    (total_score, row, scope_match, scope_note, is_historical)
                )

        pref_candidates.sort(key=lambda item: item[0], reverse=True)
        finding_candidates.sort(key=lambda item: item[0], reverse=True)

        # 平衡配额：默认至多 2 条偏好 + 3 条历史发现（总数 <= bounded_max），不足时互补
        pref_quota = min(2, bounded_max)
        finding_quota = bounded_max - pref_quota
        chosen_prefs = pref_candidates[:pref_quota]
        chosen_findings = finding_candidates[:finding_quota]

        remaining = bounded_max - (len(chosen_prefs) + len(chosen_findings))
        if remaining > 0:
            end_idx = len(chosen_findings) + remaining
            extra_findings = finding_candidates[len(chosen_findings) : end_idx]
            chosen_findings.extend(extra_findings)
            remaining -= len(extra_findings)
        if remaining > 0:
            extra_prefs = pref_candidates[len(chosen_prefs) : len(chosen_prefs) + remaining]
            chosen_prefs.extend(extra_prefs)

        selected_hits: list[RetrievedMemoryHit] = []
        for idx, (score, row) in enumerate(chosen_prefs, start=1):
            selected_hits.append(
                RetrievedMemoryHit(
                    memory=_serialize_memory(row),
                    score=round(score, 4),
                    prompt_tag=f"P{idx}",
                    scope_match="exact",
                    scope_note="",
                    is_historical_observation=False,
                )
            )
        for idx, (score, row, scope_match, scope_note, is_historical) in enumerate(
            chosen_findings, start=1
        ):
            selected_hits.append(
                RetrievedMemoryHit(
                    memory=_serialize_memory(row),
                    score=round(score, 4),
                    prompt_tag=f"M{idx}",
                    scope_match=scope_match,
                    scope_note=scope_note,
                    is_historical_observation=is_historical,
                )
            )

        prompt_block, kept_hits, truncated = self._format_prompt_block(
            selected_hits, max_chars=max(400, int(max_chars))
        )
        return RetrievedMemoryBundle(
            project_id=ctx.project_id,
            task_type=ctx.task_type,
            hits=kept_hits,
            prompt_block=prompt_block,
            truncated=truncated,
        )

    @staticmethod
    def _format_prompt_block(
        hits: list[RetrievedMemoryHit],
        *,
        max_chars: int,
    ) -> tuple[str, list[RetrievedMemoryHit], bool]:
        """在独立字符上限内格式化项目记忆提示词块，清楚区分偏好、历史发现与版本/环境范围。"""
        if not hits:
            return "", [], False

        header = "以下是当前项目的长期记忆（来自本项目的已确认记录，仅作上下文参考）："
        footer = (
            "项目记忆使用约束（必须遵守）：\n"
            "1. 项目偏好仅用于指导回答结构、测试关注点与用例设计倾向，"
            "绝不覆盖执行器的写操作权限（allow_writes）、正式断言或工具安全边界；\n"
            "2. 历史发现仅代表过去某次运行在特定环境、目标节点与目录版本下的观测结果，"
            "本轮测试结论必须严格以本轮真实执行证据为准；\n"
            "3. 当历史发现标注为「历史观察」或环境/目录版本与当前不同时，"
            "回复中须明确标明其观测日期、环境与目录版本，并提示需经本次执行确认结果；\n"
            "4. 引用历史发现时请在句中标出编号（如 [M1]），"
            "系统会自动在回复下方附上可点击的原运行证据入口。"
        )
        base_overhead = len(header) + len(footer) + 64
        budget = max(220, max_chars - base_overhead)

        pref_lines: list[str] = []
        finding_lines: list[str] = []
        kept: list[RetrievedMemoryHit] = []
        used = 0
        truncated = False

        for hit in hits:
            mem = hit.memory
            if mem.kind == "preference":
                task_lbl = _TASK_TYPE_LABELS.get(mem.task_type, mem.task_type)
                key_part = f"{mem.memory_key} · " if mem.memory_key else ""
                line = (
                    f"- [{hit.prompt_tag}] ({key_part}适用：{task_lbl}) "
                    f"{_clip(mem.content, MAX_SINGLE_MEMORY_PROMPT_CHARS)}"
                )
            else:
                date_str = _format_observed_date(mem.observed_at or mem.created_at)
                scope_bits = [
                    b
                    for b in (
                        mem.environment_name or "未指定环境",
                        mem.target_label or mem.target_url,
                        mem.endpoint_key,
                        f"目录 v{mem.catalog_version}" if mem.catalog_version is not None else "",
                        f"观测于 {date_str}",
                    )
                    if b
                ]
                hist_tag = (
                    f"[历史观察 · {hit.scope_note}] "
                    if hit.is_historical_observation and hit.scope_note
                    else ("[历史观察] " if hit.is_historical_observation else "")
                )
                src = mem.source_json if isinstance(mem.source_json, dict) else {}
                run_ref = str(mem.source_run_id or src.get("run_id") or "")
                ev_ref = str(mem.source_evidence_id or src.get("evidence_id") or "")
                ev_part = f" / 证据 {ev_ref[:12]}" if ev_ref else ""
                ref_tail = f"（来源运行 {run_ref[:12]}{ev_part}）" if run_ref else ""
                line = (
                    f"- [{hit.prompt_tag}] {hist_tag}{' · '.join(scope_bits)}\n"
                    f"  {_clip(mem.content, MAX_SINGLE_MEMORY_PROMPT_CHARS)}{ref_tail}"
                )

            cost = len(line) + 2
            if used + cost > budget:
                if not kept:
                    # 至少保留优先级最高的 1 条（截断至剩余预算内）
                    line = _clip(line, max(80, budget - 4))
                    cost = len(line) + 2
                    truncated = True
                else:
                    truncated = True
                    continue

            used += cost
            kept.append(hit)
            if mem.kind == "preference":
                pref_lines.append(line)
            else:
                finding_lines.append(line)

        sections = [header]
        if pref_lines:
            sections.append("【项目测试偏好（用户已确认）】\n" + "\n".join(pref_lines))
        if finding_lines:
            sections.append("【历史验收发现（带来源与适用范围）】\n" + "\n".join(finding_lines))
        sections.append(footer)

        full_text = "\n\n".join(sections)
        if len(full_text) > max_chars:
            full_text = _clip(full_text, max_chars)
            truncated = True
        return full_text, kept, truncated


class ProjectMemoryManager:
    """面向后台异步任务（如 AssistantRunManager）的短生命周期会话包装器。"""

    def __init__(self, database: Database):
        self.database = database

    async def retrieve_for_turn(
        self,
        *,
        question: str,
        history_id: str | None = None,
        current_test: dict[str, Any] | None = None,
        max_items: int = DEFAULT_MAX_MEMORIES,
        max_chars: int = MAX_MEMORY_PROMPT_CHARS,
        session_factory=None,
    ) -> RetrievedMemoryBundle:
        session_cm = session_factory() if session_factory is not None else self.database.session()
        async with session_cm as session:
            return await ProjectMemoryService(session).retrieve_for_turn(
                question=question,
                history_id=history_id,
                current_test=current_test,
                max_items=max_items,
                max_chars=max_chars,
            )


__all__ = [
    "DEFAULT_MAX_MEMORIES",
    "MAX_MEMORY_PROMPT_CHARS",
    "ProjectMemoryManager",
    "ProjectMemoryService",
    "ResolvedWorkbenchContext",
    "RetrievedMemoryBundle",
    "RetrievedMemoryHit",
    "infer_preference_key_and_task",
    "infer_task_type",
    "redact_url",
    "scrub_memory_payload",
    "tokenize_mixed",
]

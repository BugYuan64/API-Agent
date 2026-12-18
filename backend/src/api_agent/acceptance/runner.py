"""Background multi-round acceptance orchestrator with SQLite persistence and live NDJSON events."""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import re
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import anyio
from sqlalchemy import select, update

from api_agent.acceptance.evaluators import (
    build_coverage_and_verdict,
    compile_case_to_request,
    detect_internal_error_leak,
    detect_sensitive_field_leak,
    evaluate_compatibility_diff,
    execute_case_batch,
    execute_websocket_case,
    is_mutating_method,
    run_auth_matrix_checks,
    run_dependency_fault_checks,
    run_idempotency_concurrency,
    run_performance_load,
    run_readonly_sqlite_validator,
)
from api_agent.acceptance.generators import (
    COMPATIBILITY_HEADERS,
    _is_sse_endpoint,
    build_deterministic_drafts,
    select_balanced_drafts,
)
from api_agent.acceptance.models import (
    AcceptanceEvidence,
    AcceptanceRound,
    AcceptanceRun,
    ProjectCase,
    ProjectCaseVersion,
    ProjectScenario,
    ProjectTestProfile,
)
from api_agent.acceptance.multi_agent import extract_result_highlights
from api_agent.acceptance.schemas import (
    AcceptanceRerunRequest,
    AcceptanceRunCreate,
    AcceptanceRunDetail,
    AcceptanceRunSummary,
    TestCategory,
)
from api_agent.acceptance.skills import TestSkillService, build_xiaot_prompt_bundle
from api_agent.agent.service import AgentService
from api_agent.execution.schemas import RequestCase
from api_agent.execution.service import ExecutionService
from api_agent.infrastructure.api import ApiError, not_found
from api_agent.infrastructure.config import Settings
from api_agent.infrastructure.database import Database
from api_agent.infrastructure.live import EventNotifier
from api_agent.infrastructure.orm import new_id, utc_now
from api_agent.infrastructure.privacy import Context
from api_agent.projects.catalog_models import ProjectCatalogVersion, ProjectTargetUrl
from api_agent.projects.catalog_schemas import CatalogEndpoint
from api_agent.projects.catalog_service import ProjectCatalogService
from api_agent.projects.models import Project
from api_agent.projects.service import ProjectService

logger = logging.getLogger("api_agent")

_MAX_TERMINAL_LIVE_CACHE = 16


def _parse_max_model_calls(budget_cfg: dict[str, Any], default: int = 6) -> int:
    """解析模型调用预算，显式保留 0（关闭模型调用）而不会被回退覆盖。"""
    raw = budget_cfg.get("max_model_calls")
    if raw is None:
        return default
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return default


def _split_target_base_url(base_url: str) -> tuple[str, str]:
    """将完整基址拆分为 (origin, base_path_prefix)，便于兼容带路径前缀的服务节点地址。"""
    parsed = urlsplit(base_url.strip())
    origin = f"{parsed.scheme}://{parsed.netloc}"
    base_path = parsed.path.rstrip("/")
    return origin, base_path


def _match_endpoints_for_service(
    catalog_endpoints: list[CatalogEndpoint], service_key: str
) -> list[CatalogEndpoint]:
    """匹配属于指定服务的目录接口；单服务默认目录下回落到全部接口。"""
    if not catalog_endpoints:
        return []
    exact = [ep for ep in catalog_endpoints if (ep.service_key or "default") == service_key]
    if exact:
        return exact
    distinct = {ep.service_key or "default" for ep in catalog_endpoints}
    if len(distinct) == 1 and "default" in distinct:
        return list(catalog_endpoints)
    return []


def _format_transport_error_hint(error_kind: str, base_url: str, raw_path: str) -> str:
    """将底层传输错误码转换为可读中文定位提示，便于快速排查未启动服务或端口不通。"""
    target = f"{base_url}{raw_path}"
    if error_kind == "request_failed":
        return f"无法连接目标服务 {base_url}（端口未监听、服务未启动或连接被拒绝；请求 {target}）"
    if error_kind == "timeout":
        return f"请求目标服务超时（{target}），请检查目标服务响应耗时或网络连通性"
    if error_kind == "target_rejected":
        return f"目标地址未通过安全策略校验（{target}），请在目标 URL 或系统设置中核对允许地址"
    if error_kind == "write_not_allowed":
        return f"当前运行未开启写操作权限，已跳过写接口请求（{target}）"
    if error_kind == "invalid_url":
        return f"目标 URL 格式无效（{target}），请重新绑定完整基址"
    return f"请求 {target} 发生传输异常：{error_kind}"


@dataclass
class _LiveRunState:
    notifier: EventNotifier = field(default_factory=EventNotifier)
    frames: list[dict[str, Any]] = field(default_factory=list)
    done: bool = False
    on_frame: Callable[[dict[str, Any]], Any] | None = None


class AcceptanceRunManager:
    """统一管理自动化验收任务的冻结创建、多轮后台执行、实时推送、取消与重启恢复。

    边界：
    - 服务重启时 ``recover()`` 将遗留的 ``queued``/``running`` 任务统一标记为 ``interrupted``，
      绝不自动重发在途写请求；
    - 验收结论（通过/不通过/证据不足）完全由后端依据冻结断言与阈值确定性计算，
      Agent 仅参与补充诊断、单因素补测候选与报告解读。
    """

    def __init__(self, database: Database, settings: Settings, streams: Any = None):
        self.database = database
        self.settings = settings
        self.streams = streams
        self._owns_streams = False
        self.active: dict[str, asyncio.Task[Any]] = {}
        self.live: dict[str, _LiveRunState] = {}
        self._terminal_live: OrderedDict[str, _LiveRunState] = OrderedDict()
        self._reserved: int = 0

    def _get_streams(self) -> Any:
        """获取长连接会话管理器；单测未注入时按需创建内部实例。"""
        if self.streams is None:
            from api_agent.streams.service import StreamManager

            self.streams = StreamManager(self.database, self.settings)
            self._owns_streams = True
        return self.streams

    def _retire_live_state(self, run_id: str) -> None:
        """将已终态运行的实时缓冲迁入有界 LRU，防止内存随历史运行数线性增长。"""
        state = self.live.pop(run_id, None)
        if state is None:
            return
        state.done = True
        state.notifier.notify()
        self._terminal_live[run_id] = state
        self._terminal_live.move_to_end(run_id)
        while len(self._terminal_live) > _MAX_TERMINAL_LIVE_CACHE:
            self._terminal_live.popitem(last=False)

    async def recover(self) -> int:
        """应用启动时确保内置默认系统 Skill 就绪，并将上次进程中断的在途任务标为 interrupted。"""
        now = utc_now()
        async with self.database.session() as session:
            await TestSkillService(session).ensure_default_system_skill()
            result = await session.execute(
                update(AcceptanceRun)
                .where(AcceptanceRun.status.in_(["queued", "running"]))
                .values(
                    status="interrupted",
                    stop_reason="service_restarted",
                    ended_at=now,
                )
            )
            await session.commit()
            return int(result.rowcount or 0)

    async def shutdown(self) -> None:
        """应用退出前取消全部后台验收任务并等待落盘收尾。"""
        tasks = list(self.active.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self._owns_streams and self.streams is not None:
            await self.streams.shutdown()

    def _emit(self, run_id: str, frame: dict[str, Any], *, done: bool = False) -> None:
        state = self.live.get(run_id)
        if state is None:
            return
        state.frames.append(frame)
        if done:
            state.done = True
        state.notifier.notify()
        if state.on_frame is not None:
            try:
                state.on_frame(frame)
            except Exception:  # noqa: BLE001 - 外部实时监听异常绝不中断测试执行
                pass

    async def start(
        self,
        project_id: str,
        payload: AcceptanceRunCreate,
        *,
        agent: AgentService | None = None,
        on_live_frame: Callable[[dict[str, Any]], Any] | None = None,
    ) -> AcceptanceRunSummary:
        """冻结项目、多目标 URL/环境、目录版本、生效 Skill 与规则，落盘后后台执行。"""
        if len(self.active) + self._reserved >= 4:
            raise ApiError(
                429, "acceptance_capacity_exceeded", "当前并行验收任务已达上限，请稍后再试"
            )
        self._reserved += 1
        try:
            return await self._start_reserved(
                project_id, payload, agent=agent, on_live_frame=on_live_frame
            )
        finally:
            self._reserved = max(0, self._reserved - 1)

    async def _start_reserved(
        self,
        project_id: str,
        payload: AcceptanceRunCreate,
        *,
        agent: AgentService | None = None,
        on_live_frame: Callable[[dict[str, Any]], Any] | None = None,
    ) -> AcceptanceRunSummary:
        async with self.database.session() as session:
            project = await ProjectService(session).get_project(project_id)
            catalog = await ProjectCatalogService(session).get_catalog(
                project_id, payload.catalog_version
            )
            applied_skills = await TestSkillService(session).resolve_active_skills_snapshot(
                project_id, payload.skill_ids
            )
            xiaot_prompt_bundle = build_xiaot_prompt_bundle(applied_skills)

            multi_url_mode = bool(payload.target_url_ids)
            env = None
            frozen_targets: list[dict[str, Any]] = []

            if multi_url_mode:
                if payload.environment_id:
                    env = await ProjectService(session).get_environment(payload.environment_id)
                    if env.project_id != project_id:
                        raise not_found("Environment")
                req_ids = list(dict.fromkeys(payload.target_url_ids))
                target_rows = list(
                    (
                        await session.scalars(
                            select(ProjectTargetUrl).where(
                                ProjectTargetUrl.project_id == project_id,
                                ProjectTargetUrl.id.in_(req_ids),
                            )
                        )
                    ).all()
                )
                row_by_id = {row.id: row for row in target_rows}
                ordered_rows = [row_by_id[tid] for tid in req_ids if tid in row_by_id]
                bound_rows = [r for r in ordered_rows if (r.base_url or "").strip()]
                if not bound_rows:
                    raise ApiError(
                        400,
                        "target_url_required",
                        "请至少勾选一个已绑定运行基址的目标 URL 再启动项目测试",
                    )

                # Fallback auth_ref inheritance: if a target URL has no explicit auth_ref,
                # inherit from a project Environment matching its exact origin.
                env_auth_by_origin: dict[str, dict[str, Any]] = {}
                if any(r.auth_ref is None for r in bound_rows):
                    env_items, _env_total = await ProjectService(session).list_environments(
                        project_id, limit=50, offset=0
                    )
                    for env_item in env_items:
                        if env_item.config and env_item.config.auth_ref is not None:
                            env_auth_by_origin[env_item.config.origin.rstrip("/")] = (
                                env_item.config.auth_ref.model_dump(mode="json")
                            )

                for t_row in bound_rows:
                    matched_eps = _match_endpoints_for_service(catalog.endpoints, t_row.service_key)
                    if t_row.id in payload.selected_endpoints_by_url:
                        url_ep_filter = set(payload.selected_endpoints_by_url[t_row.id])
                        matched_eps = [ep for ep in matched_eps if ep.key in url_ep_filter]
                    elif payload.endpoint_keys:
                        ep_filter = set(payload.endpoint_keys)
                        matched_eps = [ep for ep in matched_eps if ep.key in ep_filter]
                    base_url_clean = str(t_row.base_url or "").strip()
                    t_origin, _ = _split_target_base_url(base_url_clean)
                    effective_t_auth = t_row.auth_ref or env_auth_by_origin.get(t_origin)
                    frozen_targets.append(
                        {
                            "id": t_row.id,
                            "service_key": t_row.service_key,
                            "service_name": t_row.service_name,
                            "label": t_row.label,
                            "base_url": base_url_clean,
                            "auth_ref": effective_t_auth,
                            "endpoint_keys": [ep.key for ep in matched_eps],
                        }
                    )
            else:
                if not payload.environment_id:
                    raise ApiError(
                        400,
                        "target_url_required",
                        "请至少勾选一个目标 URL 或选择运行环境",
                    )
                env = await ProjectService(session).get_environment(payload.environment_id)
                if env.project_id != project_id:
                    raise not_found("Environment")

            # Resolve selected approved cases (explicit IDs or matching endpoints & categories).
            if multi_url_mode:
                selected_ep_keys_union: list[str] = []
                for ft in frozen_targets:
                    for ek in ft["endpoint_keys"]:
                        if ek not in selected_ep_keys_union:
                            selected_ep_keys_union.append(ek)
            else:
                selected_ep_keys_union = list(payload.endpoint_keys)

            # Auto-generate deterministic cases for multi-URL endpoints lacking approved cases
            if multi_url_mode and payload.auto_generate_cases and selected_ep_keys_union:
                existing_cases = list(
                    (
                        await session.scalars(
                            select(ProjectCase).where(
                                ProjectCase.project_id == project_id,
                                ProjectCase.approval_status == "approved",
                                ProjectCase.endpoint_key.in_(selected_ep_keys_union),
                            )
                        )
                    ).all()
                )
                covered_eps = {c.endpoint_key for c in existing_cases}
                ep_lookup = {ep.key: ep for ep in catalog.endpoints}
                gen_cats = [
                    c
                    for c in payload.categories
                    if c in {"functional", "validation", "exception", "auth"}
                ] or ["functional"]
                now_gen = utc_now()
                created_any = False
                for ek in selected_ep_keys_union:
                    if ek in covered_eps:
                        continue
                    ep_obj = ep_lookup.get(ek)
                    if ep_obj is None:
                        continue
                    drafts = select_balanced_drafts(
                        build_deterministic_drafts(ep_obj, gen_cats), max_total=6
                    )
                    for draft in drafts:
                        case_id = new_id()
                        case_row = ProjectCase(
                            id=case_id,
                            project_id=project_id,
                            catalog_version_id=catalog.id,
                            endpoint_key=ep_obj.key,
                            name=str(draft["name"])[:160],
                            description=str(draft.get("description") or ""),
                            category=str(draft["category"]),
                            approval_status="approved",
                            basis=str(draft.get("basis") or "contract"),
                            rationale=str(draft.get("rationale") or ""),
                            version=1,
                            needs_review=False,
                            review_reason="",
                            request_spec=draft["request_spec"],
                            tags=list(draft.get("tags") or []),
                            created_at=now_gen,
                            updated_at=now_gen,
                        )
                        ver_row = ProjectCaseVersion(
                            id=new_id(),
                            case_id=case_id,
                            version=1,
                            name=case_row.name,
                            category=case_row.category,
                            approval_status="approved",
                            basis=case_row.basis,
                            rationale=case_row.rationale,
                            request_spec=case_row.request_spec,
                            created_at=now_gen,
                        )
                        session.add_all([case_row, ver_row])
                        created_any = True
                if created_any:
                    await session.flush()

            case_stmt = select(ProjectCase).where(
                ProjectCase.project_id == project_id,
                ProjectCase.approval_status == "approved",
            )
            if payload.case_ids:
                case_stmt = case_stmt.where(ProjectCase.id.in_(payload.case_ids))
            else:
                if selected_ep_keys_union:
                    case_stmt = case_stmt.where(
                        ProjectCase.endpoint_key.in_(selected_ep_keys_union)
                    )
                case_stmt = case_stmt.where(ProjectCase.category.in_(payload.categories))
            cases = list((await session.scalars(case_stmt)).all())

            # Resolve selected scenarios
            sc_stmt = select(ProjectScenario).where(ProjectScenario.project_id == project_id)
            if payload.scenario_ids:
                sc_stmt = sc_stmt.where(ProjectScenario.id.in_(payload.scenario_ids))
            elif "workflow" in payload.categories and not payload.case_ids and not multi_url_mode:
                pass
            else:
                sc_stmt = sc_stmt.where(ProjectScenario.id == "__none__")
            scenarios = list((await session.scalars(sc_stmt)).all())

            # Load project test profile for this environment (or project default)
            profile = None
            if env is not None:
                profile = await session.scalar(
                    select(ProjectTestProfile).where(
                        ProjectTestProfile.project_id == project_id,
                        ProjectTestProfile.environment_id == env.id,
                    )
                )
            if profile is None:
                profile = await session.scalar(
                    select(ProjectTestProfile).where(
                        ProjectTestProfile.project_id == project_id,
                        ProjectTestProfile.environment_id.is_(None),
                    )
                )

            # Determine baseline catalog version for compatibility checks
            baseline_ver = payload.baseline_catalog_version
            if baseline_ver is None and catalog.version > 1:
                baseline_ver = catalog.version - 1

            # Build target index (endpoints + scenarios)
            ep_map = {ep.key: ep for ep in catalog.endpoints}
            target_ep_keys = list(
                dict.fromkeys(
                    [
                        *selected_ep_keys_union,
                        *(c.endpoint_key for c in cases),
                    ]
                )
            )
            if not target_ep_keys and not scenarios:
                target_ep_keys = [ep.key for ep in catalog.endpoints[:10]]

            targets: list[dict[str, str]] = []
            for key in target_ep_keys:
                ep = ep_map.get(key)
                targets.append(
                    {
                        "target_type": "endpoint",
                        "target_key": key,
                        "label": f"{key} · {ep.summary}" if ep and ep.summary else key,
                    }
                )
            for sc in scenarios:
                targets.append(
                    {
                        "target_type": "scenario",
                        "target_key": f"scenario:{sc.id}",
                        "label": f"{sc.name} (v{sc.version})",
                    }
                )

            initial_url_summaries: list[dict[str, Any]] = []
            if multi_url_mode:
                for ft in frozen_targets:
                    initial_url_summaries.append(
                        {
                            "target_url_id": ft["id"],
                            "service_key": ft["service_key"],
                            "service_name": ft["service_name"],
                            "label": ft["label"],
                            "base_url": ft["base_url"],
                            "status": "queued",
                            "verdict": "pending",
                            "passed": 0,
                            "failed": 0,
                            "skipped": 0,
                            "insufficient_evidence": 0,
                            "total_cases": 0,
                            "endpoint_count": len(ft["endpoint_keys"]),
                            "endpoints": [],
                        }
                    )

            # Freeze exact snapshots (scrub freeform/subagent fields; keep executable specs intact)
            scrub_ctx = Context(
                os.environ.get(name, "")
                for name in self.settings.target_auth_env_vars
                if os.environ.get(name)
            )
            frozen_config = {
                "project_name": project.name,
                "multi_url_mode": multi_url_mode,
                "frozen_targets": frozen_targets,
                "selected_endpoints_by_url": dict(payload.selected_endpoints_by_url),
                "applied_skills": scrub_ctx.clean(applied_skills),
                "xiaot_prompt_chars": len(xiaot_prompt_bundle),
                "user_instruction": scrub_ctx.text(payload.user_instruction.strip()),
                "subagent_report": (
                    scrub_ctx.clean(payload.subagent_report)
                    if payload.subagent_report is not None
                    else None
                ),
                "catalog_version": catalog.version,
                "catalog_version_id": catalog.id,
                "baseline_catalog_version": baseline_ver,
                "environment": env.model_dump(mode="json") if env is not None else None,
                "targets": targets,
                "cases": [
                    {
                        "id": c.id,
                        "version": c.version,
                        "endpoint_key": c.endpoint_key,
                        "name": c.name,
                        "category": c.category,
                        "basis": c.basis,
                        "request_spec": c.request_spec,
                    }
                    for c in cases
                ],
                "scenarios": [
                    {
                        "id": sc.id,
                        "version": sc.version,
                        "name": sc.name,
                        "categories": sc.categories,
                        "variables": sc.variables,
                        "steps": sc.steps,
                    }
                    for sc in scenarios
                ],
                "pass_criteria": payload.pass_criteria.model_dump(mode="json"),
                "budget": payload.budget.model_dump(mode="json"),
                "allow_writes": payload.allow_writes,
                "profile": {
                    "auth_matrix": profile.auth_matrix if profile else [],
                    "db_validators": profile.db_validators if profile else [],
                    "fault_stubs": profile.fault_stubs if profile else [],
                    "perf_config": (
                        payload.perf_override.model_dump(mode="json")
                        if payload.perf_override
                        else (profile.perf_config if profile else {})
                    ),
                    "security_rules": profile.security_rules if profile else {},
                },
                "security_findings": scrub_ctx.clean(
                    [f.model_dump(mode="json") for f in catalog.security_findings]
                ),
            }

            if multi_url_mode:
                env_label = env.name if env is not None else f"{len(frozen_targets)} 个目标 URL"
                default_run_name = (
                    f"{project.name} · v{catalog.version} · {len(frozen_targets)} 个目标 URL 测试"
                )
            else:
                env_label = env.name if env is not None else "默认环境"
                default_run_name = f"{project.name} · v{catalog.version} · {env_label} 自动验收"

            run_name = (payload.name.strip() or default_run_name)[:180]
            now = utc_now()
            skill_names = "、".join(s["name"] for s in applied_skills) or "默认策略"
            run = AcceptanceRun(
                id=new_id(),
                project_id=project_id,
                name=run_name,
                catalog_version_id=catalog.id,
                catalog_version=catalog.version,
                baseline_catalog_version=baseline_ver,
                environment_id=env.id if env is not None else None,
                environment_name=env_label[:80],
                environment_version=env.current_version if env is not None else 1,
                engine=payload.engine,
                status="queued",
                verdict="pending",
                categories=list(dict.fromkeys(payload.categories)),
                required_categories=list(
                    dict.fromkeys(c for c in payload.required_categories if c in payload.categories)
                ),
                frozen_config=frozen_config,
                coverage_matrix=[],
                missing_evidence=[],
                summary_metrics={},
                url_summaries=initial_url_summaries,
                applied_skills=applied_skills,
                budget_usage={
                    "rounds_executed": 0,
                    "max_rounds": payload.budget.max_rounds,
                    "target_requests_used": 0,
                    "max_target_requests": payload.budget.max_target_requests,
                    "model_calls_used": 0,
                    "max_model_calls": payload.budget.max_model_calls,
                },
                events=[
                    {
                        "seq": 1,
                        "timestamp": now.isoformat(),
                        "stage": "freeze",
                        "message": (
                            f"已冻结目录 v{catalog.version}、{env_label}、"
                            f"生效 Skill（{skill_names}）与 {len(cases)} 条用例。"
                        ),
                    }
                ],
                created_at=now,
            )
            session.add(run)
            await session.commit()
            await session.refresh(run)
            summary = AcceptanceRunSummary.model_validate(run).model_copy(
                update={"project_name": project.name}
            )
            run_id = run.id

        self.live[run_id] = _LiveRunState(on_frame=on_live_frame)
        task = asyncio.create_task(self._execute_run(run_id, agent))
        self.active[run_id] = task
        task.add_done_callback(lambda _t, rid=run_id: self.active.pop(rid, None))
        return summary

    async def rerun(
        self,
        run_id: str,
        payload: AcceptanceRerunRequest,
        *,
        agent: AgentService | None = None,
    ) -> AcceptanceRunSummary:
        """沿用原任务的范围、类别与通过条件，在相同或最新版本目录上发起新验收任务。"""
        async with self.database.session() as session:
            source = await session.get(AcceptanceRun, run_id)
            if source is None:
                raise not_found("AcceptanceRun")
            frozen = source.frozen_config or {}
            target_ep_keys = [
                t["target_key"]
                for t in (frozen.get("targets") or [])
                if t.get("target_type") == "endpoint"
            ]
            scenario_ids = [sc["id"] for sc in (frozen.get("scenarios") or [])]
            frozen_targets = list(frozen.get("frozen_targets") or [])
            target_url_ids = (
                list(payload.target_url_ids)
                if payload.target_url_ids is not None
                else [str(t["id"]) for t in frozen_targets if t.get("id")]
            )
            env_id = payload.environment_id or source.environment_id
            if not target_url_ids and not env_id:
                raise ApiError(
                    400, "environment_required", "原任务未关联有效目标 URL 或环境，请重新选择"
                )
            raw_rerun_name = payload.name or f"{source.name}（复跑）"
            create_payload = AcceptanceRunCreate(
                name=raw_rerun_name[:180],
                catalog_version=payload.catalog_version,
                baseline_catalog_version=source.catalog_version,
                environment_id=None if target_url_ids else env_id,
                target_url_ids=target_url_ids,
                selected_endpoints_by_url=dict(frozen.get("selected_endpoints_by_url") or {}),
                skill_ids=[str(s["id"]) for s in (source.applied_skills or []) if s.get("id")]
                or None,
                endpoint_keys=target_ep_keys[:100],
                scenario_ids=scenario_ids,
                categories=list(source.categories or ["functional"]),
                required_categories=list(source.required_categories or []),
                engine=source.engine if source.engine in {"native", "postman"} else "native",
                pass_criteria=frozen.get("pass_criteria") or {},
                budget=frozen.get("budget") or {},
                allow_writes=bool(frozen.get("allow_writes", False)),
            )
            project_id = source.project_id
        return await self.start(project_id, create_payload, agent=agent)

    def _resolve_env_auth_headers(
        self, auth_ref: dict[str, Any] | None
    ) -> tuple[dict[str, str], str | None]:
        """仅供专项执行器在内存中读取许可的环境变量凭据，绝不写入数据库或日志。"""
        if not auth_ref:
            return {}, None
        env_var = auth_ref.get("env_var")
        if not env_var or env_var not in self.settings.target_auth_env_vars:
            return {}, f"环境鉴权引用 {env_var} 未在 TARGET_AUTH_ENV_VARS 中授权"
        val = os.environ.get(str(env_var), "")
        if not val:
            return {}, f"环境鉴权变量 {env_var} 未在进程环境中设置"
        kind = auth_ref.get("kind", "bearer")
        if kind == "bearer":
            return {"Authorization": f"Bearer {val}"}, None
        header_name = auth_ref.get("header_name") or "Authorization"
        return {str(header_name): val}, None

    async def _append_event(self, run_id: str, stage: str, message: str) -> None:
        now_iso = utc_now().isoformat()
        safe_message = Context().text(message)
        async with self.database.session() as session:
            run = await session.get(AcceptanceRun, run_id)
            if run is None:
                return
            events = list(run.events or [])
            event = {
                "seq": len(events) + 1,
                "timestamp": now_iso,
                "stage": stage,
                "message": safe_message,
            }
            events.append(event)
            run.events = events
            await session.commit()
        self._emit(run_id, {"type": "event", "event": event})

    async def _save_round_and_evidence(
        self,
        run_id: str,
        round_index: int,
        kind: str,
        trigger_reason: str,
        target_expectation: str,
        status: str,
        plan_snapshot: dict[str, Any],
        executions: list[dict[str, Any]],
        evidence_items: list[dict[str, Any]],
        duration_ms: float,
        *,
        diagnosis: dict[str, Any] | None = None,
        adaptation: dict[str, Any] | None = None,
        ctx: Context,
    ) -> list[dict[str, Any]]:
        """将单轮快照与逐条脱敏证据原子持久化到 SQLite，并返回落盘证据列表。"""
        ctx.learn(plan_snapshot)
        ctx.learn(executions)
        ctx.learn(evidence_items)
        safe_trigger_reason = ctx.text(trigger_reason)
        persisted_evidence: list[dict[str, Any]] = []
        now = utc_now()
        async with self.database.session() as session:
            rnd = AcceptanceRound(
                id=new_id(),
                run_id=run_id,
                round_index=round_index,
                kind=kind,
                trigger_reason=safe_trigger_reason,
                target_expectation=ctx.text(target_expectation),
                status=status,
                plan_snapshot=ctx.clean(plan_snapshot),
                executions=ctx.clean(executions),
                diagnosis=ctx.clean(diagnosis) if diagnosis else None,
                adaptation=ctx.clean(adaptation) if adaptation else None,
                duration_ms=round(duration_ms, 2),
                created_at=now,
            )
            session.add(rnd)
            for idx, item in enumerate(evidence_items):
                c_id = item.get("case_id", "c")
                a_i = item.get("assertion_index", idx)
                ev_key = str(item.get("evidence_key") or f"r{round_index}:{c_id}:a{a_i}")
                row = AcceptanceEvidence(
                    id=new_id(),
                    run_id=run_id,
                    round_index=round_index,
                    evidence_key=ev_key[:160],
                    target_url_id=item.get("target_url_id"),
                    target_url=ctx.text(str(item.get("target_url") or ""))[:500],
                    service_key=str(item.get("service_key") or "")[:120],
                    service_name=ctx.text(str(item.get("service_name") or ""))[:160],
                    target_label=ctx.text(str(item.get("target_label") or ""))[:160],
                    target_type=str(item.get("target_type") or "endpoint"),
                    target_key=str(item.get("target_key") or "*")[:320],
                    category=str(item.get("category") or "functional")[:32],
                    case_id=str(item.get("case_id") or "")[:100],
                    case_version=int(item.get("case_version") or 1),
                    case_name=ctx.text(str(item.get("case_name") or ""))[:180],
                    assertion_index=item.get("assertion_index"),
                    kind=str(item.get("kind") or "status")[:48],
                    pointer=str(item.get("pointer") or "")[:250],
                    expected=ctx.clean(item.get("expected")),
                    actual=ctx.clean(item.get("actual")),
                    actual_present=bool(item.get("actual_present", False)),
                    actual_type=item.get("actual_type"),
                    passed=item.get("passed"),
                    http_status=item.get("http_status"),
                    latency_ms=item.get("latency_ms"),
                    error_kind=item.get("error_kind"),
                    message=ctx.text(str(item.get("message") or "")),
                    created_at=now,
                )
                session.add(row)
                persisted_evidence.append(
                    {
                        "id": row.id,
                        "round_index": round_index,
                        "evidence_key": row.evidence_key,
                        "target_url_id": row.target_url_id,
                        "target_url": row.target_url,
                        "service_key": row.service_key,
                        "service_name": row.service_name,
                        "target_label": row.target_label,
                        "target_type": row.target_type,
                        "target_key": row.target_key,
                        "category": row.category,
                        "case_id": row.case_id,
                        "case_version": row.case_version,
                        "case_name": row.case_name,
                        "assertion_index": row.assertion_index,
                        "kind": row.kind,
                        "pointer": row.pointer,
                        "expected": row.expected,
                        "actual": row.actual,
                        "actual_present": row.actual_present,
                        "actual_type": row.actual_type,
                        "passed": row.passed,
                        "http_status": row.http_status,
                        "latency_ms": row.latency_ms,
                        "error_kind": row.error_kind,
                        "message": row.message,
                    }
                )
            await session.commit()

        self._emit(
            run_id,
            {
                "type": "round",
                "round_index": round_index,
                "kind": kind,
                "status": status,
                "trigger_reason": safe_trigger_reason,
                "evidence_count": len(persisted_evidence),
                "failed_count": sum(1 for e in persisted_evidence if e["passed"] is False),
            },
        )
        return persisted_evidence

    async def _execute_run(self, run_id: str, agent: AgentService | None) -> None:
        """后台执行完整的多轮验收流水线，并在结束/取消/超时时落盘权威裁定报告。"""
        started_mono = time.monotonic()
        secret_values = [
            os.environ.get(name, "")
            for name in self.settings.target_auth_env_vars
            if os.environ.get(name)
        ]
        if agent and getattr(agent, "client", None) and getattr(agent.client, "api_key", None):
            secret_values.append(agent.client.api_key)
        ctx = Context(v for v in secret_values if v)
        execution_service = ExecutionService(self.settings)

        try:
            await self._execute_run_body(
                run_id=run_id,
                agent=agent,
                started_mono=started_mono,
                ctx=ctx,
                execution_service=execution_service,
            )
        finally:
            self._retire_live_state(run_id)

    async def _execute_run_body(
        self,
        *,
        run_id: str,
        agent: AgentService | None,
        started_mono: float,
        ctx: Context,
        execution_service: ExecutionService,
    ) -> None:
        async with self.database.session() as session:
            run = await session.get(AcceptanceRun, run_id)
            if run is None:
                return
            run.status = "running"
            run.started_at = utc_now()
            await session.commit()
            frozen = dict(run.frozen_config or {})
            categories: list[TestCategory] = list(run.categories or [])
            required_categories: list[TestCategory] = list(run.required_categories or [])
            engine = run.engine
            catalog_version_id = run.catalog_version_id
            catalog_version = run.catalog_version
            baseline_catalog_version = run.baseline_catalog_version
            project_id = run.project_id

        self._emit(run_id, {"type": "status", "status": "running"})

        if frozen.get("multi_url_mode"):
            await self._execute_multi_url_run(
                run_id=run_id,
                project_id=project_id,
                catalog_version_id=catalog_version_id,
                frozen=frozen,
                categories=categories,
                required_categories=required_categories,
                engine=engine,
                execution_service=execution_service,
                agent=agent,
                started_mono=started_mono,
                ctx=ctx,
            )
            return

        env_cfg = (frozen.get("environment") or {}).get("config") or {}
        origin = str(env_cfg.get("origin") or "")
        allowed_methods = list(env_cfg.get("allowed_methods") or ["GET", "POST", "PUT", "DELETE"])
        path_templates = list(env_cfg.get("path_templates") or ["/"])
        auth_ref = env_cfg.get("auth_ref")
        cases: list[dict[str, Any]] = list(frozen.get("cases") or [])
        scenarios: list[dict[str, Any]] = list(frozen.get("scenarios") or [])
        targets: list[dict[str, str]] = list(frozen.get("targets") or [])
        profile: dict[str, Any] = dict(frozen.get("profile") or {})
        pass_criteria: dict[str, Any] = dict(frozen.get("pass_criteria") or {})
        budget_cfg: dict[str, Any] = dict(frozen.get("budget") or {})
        allow_writes = bool(frozen.get("allow_writes", False))

        max_rounds = int(budget_cfg.get("max_rounds") or 3)
        max_target_requests = int(budget_cfg.get("max_target_requests") or 60)
        wall_time = float(budget_cfg.get("wall_time_seconds") or 180.0)
        enable_agent_followups = bool(budget_cfg.get("enable_agent_followups", True))
        allow_mutating_followups = bool(budget_cfg.get("allow_mutating_followups", False))

        all_evidence: list[dict[str, Any]] = []
        missing_evidence: list[dict[str, Any]] = []
        perf_report: dict[str, Any] | None = None
        compat_report: dict[str, Any] | None = None
        security_report: dict[str, Any] | None = None
        commentary: dict[str, Any] | None = None
        stop_reason = "completed"
        final_status = "completed"
        requests_used = 0
        model_calls_used = 0
        next_round_idx = 0

        # Load catalog endpoints for evaluator reference
        catalog_endpoints: list[CatalogEndpoint] = []
        baseline_endpoints: list[CatalogEndpoint] = []
        async with self.database.session() as session:
            if catalog_version_id:
                row = await session.get(ProjectCatalogVersion, catalog_version_id)
                if row:
                    catalog_endpoints = [
                        CatalogEndpoint.model_validate(ep) for ep in (row.endpoints or [])
                    ]
            if baseline_catalog_version:
                b_row = await session.scalar(
                    select(ProjectCatalogVersion).where(
                        ProjectCatalogVersion.project_id == project_id,
                        ProjectCatalogVersion.version == baseline_catalog_version,
                    )
                )
                if b_row:
                    baseline_endpoints = [
                        CatalogEndpoint.model_validate(ep) for ep in (b_row.endpoints or [])
                    ]
        ep_by_key = {ep.key: ep for ep in catalog_endpoints}
        auth_headers, auth_missing_msg = self._resolve_env_auth_headers(auth_ref)
        if auth_missing_msg and auth_ref:
            missing_evidence.append(
                {
                    "category": "functional",
                    "target_key": "*",
                    "reason": auth_missing_msg,
                }
            )

        try:
            async with asyncio.timeout(wall_time):
                # ===== Round 0: Execute frozen approved standard HTTP cases & scenarios =====
                r0_start = time.monotonic()
                await self._append_event(
                    run_id,
                    "round_0",
                    (
                        f"第 0 轮：执行冻结计划（{len(cases)} 条已批准用例，"
                        f"{len(scenarios)} 个业务场景）。"
                    ),
                )
                r0_evidence: list[dict[str, Any]] = []
                r0_executions: list[dict[str, Any]] = []
                standard_cats = {"functional", "validation", "exception", "auth", "security"}
                standard_cases = [c for c in cases if c.get("category") in standard_cats]

                for case in standard_cases:
                    if requests_used >= max_target_requests:
                        stop_reason = "target_budget_exhausted"
                        break
                    spec = case["request_spec"]
                    method = str(spec.get("method") or "GET").upper()
                    is_ws_case = (
                        method == "WEBSOCKET"
                        or str(spec.get("protocol") or "").lower() == "websocket"
                    )
                    if is_mutating_method(method) and not allow_writes:
                        missing_evidence.append(
                            {
                                "category": case["category"],
                                "target_key": case["endpoint_key"],
                                "reason": (
                                    f"用例「{case['name']}」为写操作（{method}），"
                                    "本次验收未开启允许写入。"
                                ),
                            }
                        )
                        continue
                    effective_auth = None if spec.get("auth_mode") == "none" else auth_ref
                    if is_ws_case:
                        req_case = None
                        res = await execute_websocket_case(
                            streams=self._get_streams(),
                            settings=self.settings,
                            origin=origin,
                            spec=spec,
                            auth_ref=effective_auth,
                            category=str(case.get("category") or "functional"),
                        )
                    else:
                        req_case = compile_case_to_request(f"c-{case['id'][:12]}", spec)
                        res = await execute_case_batch(
                            execution_service=execution_service,
                            origin=origin,
                            allowed_methods=allowed_methods,
                            path_templates=path_templates,
                            auth_ref=effective_auth,
                            variables={},
                            requests=[req_case],
                            engine=engine,
                            timeout_ms=20_000,
                        )
                    requests_used += 1
                    ex_list = res.get("executions") or []
                    for ex in ex_list:
                        r0_executions.append(
                            {
                                "case_id": case["id"],
                                "case_version": case["version"],
                                "case_name": case["name"],
                                "endpoint_key": case["endpoint_key"],
                                "category": case["category"],
                                "status": ex.get("status"),
                                "http_status": ex.get("http_status"),
                                "response_time_ms": ex.get("response_time_ms"),
                                "error_kind": ex.get("error_kind"),
                                "assertions": ex.get("assertions") or [],
                            }
                        )
                        assertions_spec = req_case.assertions if req_case is not None else []
                        for a_res in ex.get("assertions") or []:
                            a_idx = int(a_res.get("index", 0))
                            expected_val = (
                                assertions_spec[a_idx].expected
                                if 0 <= a_idx < len(assertions_spec)
                                else a_res.get("expected")
                            )
                            r0_evidence.append(
                                {
                                    "evidence_key": f"r0:{case['id'][:12]}:a{a_idx}",
                                    "target_type": "endpoint",
                                    "target_key": case["endpoint_key"],
                                    "category": case["category"],
                                    "case_id": case["id"],
                                    "case_version": case["version"],
                                    "case_name": case["name"],
                                    "assertion_index": a_idx,
                                    "kind": a_res.get("kind", "status"),
                                    "pointer": a_res.get("pointer", ""),
                                    "expected": expected_val,
                                    "actual": a_res.get("actual"),
                                    "actual_present": bool(a_res.get("actual_present", False)),
                                    "actual_type": a_res.get("actual_type"),
                                    "passed": a_res.get("passed"),
                                    "http_status": ex.get("http_status"),
                                    "latency_ms": ex.get("response_time_ms"),
                                    "error_kind": ex.get("error_kind"),
                                    "message": a_res.get("message") or "",
                                }
                            )

                        # Extra deterministic exception / security body checks
                        raw_body = (ex.get("response") or {}).get("body")
                        if pass_criteria.get("forbid_stacktrace_leak", True) and (
                            spec.get("check_no_stacktrace")
                            or case["category"] in {"exception", "validation", "security"}
                        ):
                            leaks = detect_internal_error_leak(raw_body)
                            r0_evidence.append(
                                {
                                    "evidence_key": f"r0:{case['id'][:12]}:leak",
                                    "target_type": "endpoint",
                                    "target_key": case["endpoint_key"],
                                    "category": case["category"],
                                    "case_id": case["id"],
                                    "case_version": case["version"],
                                    "case_name": f"{case['name']} · 堆栈/内部错误泄露检测",
                                    "assertion_index": 900,
                                    "kind": "no_stacktrace_leak",
                                    "expected": "无堆栈或 SQL 内部错误泄露",
                                    "actual": leaks,
                                    "actual_present": True,
                                    "actual_type": "array",
                                    "passed": len(leaks) == 0,
                                    "http_status": ex.get("http_status"),
                                    "message": (
                                        "未检测到内部堆栈或 SQL 错误泄露"
                                        if not leaks
                                        else f"响应体泄露内部错误特征：{', '.join(leaks)}"
                                    ),
                                }
                            )
                        if case["category"] == "security":
                            forbidden = list(
                                (profile.get("security_rules") or {}).get(
                                    "forbidden_response_fields"
                                )
                                or ["password", "passwordHash", "secret", "privateKey"]
                            )
                            sec_leaks = detect_sensitive_field_leak(raw_body, forbidden)
                            r0_evidence.append(
                                {
                                    "evidence_key": f"r0:{case['id'][:12]}:redact",
                                    "target_type": "endpoint",
                                    "target_key": case["endpoint_key"],
                                    "category": "security",
                                    "case_id": case["id"],
                                    "case_version": case["version"],
                                    "case_name": f"{case['name']} · 敏感字段脱敏回归",
                                    "assertion_index": 901,
                                    "kind": "sensitive_field_redaction",
                                    "expected": "敏感字段未明文返回",
                                    "actual": sec_leaks,
                                    "actual_present": True,
                                    "actual_type": "array",
                                    "passed": len(sec_leaks) == 0,
                                    "http_status": ex.get("http_status"),
                                    "message": (
                                        "响应体未检测到明文敏感字段"
                                        if not sec_leaks
                                        else f"响应体明文返回敏感字段：{', '.join(sec_leaks)}"
                                    ),
                                }
                            )

                # Execute scenarios in Round 0 (workflow category)
                for sc in scenarios:
                    steps = list(sc.get("steps") or [])
                    if not steps or requests_used + len(steps) > max_target_requests:
                        continue
                    mutating_step_methods = [
                        str((step.get("request_spec") or {}).get("method") or "GET").upper()
                        for step in steps
                        if is_mutating_method((step.get("request_spec") or {}).get("method"))
                    ]
                    if mutating_step_methods and not allow_writes:
                        missing_evidence.append(
                            {
                                "category": "workflow",
                                "target_key": f"scenario:{sc['id']}",
                                "reason": (
                                    f"业务场景「{sc['name']}」包含写操作"
                                    f"（{', '.join(dict.fromkeys(mutating_step_methods))}），"
                                    "本次验收未开启允许写入，已跳过。"
                                ),
                            }
                        )
                        continue
                    req_steps: list[RequestCase] = []
                    for s_idx, step in enumerate(steps):
                        sid = str(step.get("step_id") or f"step-{s_idx + 1}")
                        req_steps.append(compile_case_to_request(sid, step["request_spec"]))
                    sc_res = await execute_case_batch(
                        execution_service=execution_service,
                        origin=origin,
                        allowed_methods=allowed_methods,
                        path_templates=path_templates,
                        auth_ref=auth_ref,
                        variables=dict(sc.get("variables") or {}),
                        requests=req_steps,
                        engine=engine,
                        timeout_ms=45_000,
                    )
                    requests_used += len(req_steps)
                    failed_steps: set[str] = set()
                    for s_idx, ex in enumerate(sc_res.get("executions") or []):
                        step_meta = steps[s_idx] if s_idx < len(steps) else {}
                        sid = str(ex.get("id") or f"step-{s_idx + 1}")
                        step_name = str(step_meta.get("name") or sid)
                        if ex.get("status") != "passed":
                            failed_steps.add(sid)
                        r0_executions.append(
                            {
                                "scenario_id": sc["id"],
                                "scenario_version": sc["version"],
                                "step_id": sid,
                                "case_name": f"{sc['name']} / {step_name}",
                                "endpoint_key": step_meta.get("endpoint_key", ""),
                                "category": "workflow",
                                "status": ex.get("status"),
                                "http_status": ex.get("http_status"),
                                "response_time_ms": ex.get("response_time_ms"),
                                "extracted": ex.get("extracted") or [],
                                "error_kind": ex.get("error_kind"),
                                "assertions": ex.get("assertions") or [],
                            }
                        )
                        if ex.get("status") == "skipped":
                            r0_evidence.append(
                                {
                                    "evidence_key": f"r0:sc-{sc['id'][:8]}:{sid}:skip",
                                    "target_type": "scenario",
                                    "target_key": f"scenario:{sc['id']}",
                                    "category": "workflow",
                                    "case_id": f"{sc['id']}:{sid}",
                                    "case_version": sc["version"],
                                    "case_name": f"{sc['name']} → {step_name}",
                                    "assertion_index": 0,
                                    "kind": "workflow_dependency",
                                    "expected": "前置步骤通过并传递变量",
                                    "actual": ex.get("error_kind") or "dependency_failed",
                                    "actual_present": True,
                                    "passed": False,
                                    "error_kind": ex.get("error_kind"),
                                    "message": (
                                        f"受前置步骤失败影响，步骤「{step_name}」未执行"
                                        f"（{ex.get('error_kind')}）"
                                    ),
                                }
                            )
                            continue
                        step_assertions = (
                            req_steps[s_idx].assertions if s_idx < len(req_steps) else []
                        )
                        for a_res in ex.get("assertions") or []:
                            a_idx = int(a_res.get("index", 0))
                            exp_val = (
                                step_assertions[a_idx].expected
                                if 0 <= a_idx < len(step_assertions)
                                else None
                            )
                            r0_evidence.append(
                                {
                                    "evidence_key": f"r0:sc-{sc['id'][:8]}:{sid}:a{a_idx}",
                                    "target_type": "scenario",
                                    "target_key": f"scenario:{sc['id']}",
                                    "category": "workflow",
                                    "case_id": f"{sc['id']}:{sid}",
                                    "case_version": sc["version"],
                                    "case_name": f"{sc['name']} → {step_name}",
                                    "assertion_index": a_idx,
                                    "kind": a_res.get("kind", "status"),
                                    "pointer": a_res.get("pointer", ""),
                                    "expected": exp_val,
                                    "actual": a_res.get("actual"),
                                    "actual_present": bool(a_res.get("actual_present", False)),
                                    "actual_type": a_res.get("actual_type"),
                                    "passed": a_res.get("passed"),
                                    "http_status": ex.get("http_status"),
                                    "latency_ms": ex.get("response_time_ms"),
                                    "error_kind": ex.get("error_kind"),
                                    "message": a_res.get("message") or "",
                                }
                            )

                # Functional read-only DB validators if configured
                if "functional" in categories and profile.get("db_validators"):
                    for v_idx, validator in enumerate(profile["db_validators"]):
                        if validator.get("kind") == "sqlite_readonly":
                            v_res = await asyncio.to_thread(
                                run_readonly_sqlite_validator,
                                validator,
                                allowed_sqlite_dirs=self.settings.acceptance_allowed_sqlite_dirs,
                                forbidden_dirs=[
                                    self.settings.database_path.parent,
                                    self.settings.artifact_dir,
                                ],
                            )
                            r0_evidence.append(
                                {
                                    "evidence_key": f"r0:dbv-{v_idx}",
                                    "target_type": "endpoint",
                                    "target_key": str(validator.get("endpoint_key") or "*"),
                                    "category": "functional",
                                    "case_id": f"db-validator-{v_idx}",
                                    "case_version": 1,
                                    "case_name": f"只读数据库验证 · {v_res['name']}",
                                    "assertion_index": 0,
                                    "kind": "db_readonly_validator",
                                    "expected": v_res.get("expected"),
                                    "actual": v_res.get("actual"),
                                    "actual_present": bool(v_res.get("actual_present", False)),
                                    "passed": v_res.get("passed"),
                                    "error_kind": v_res.get("error_kind"),
                                    "message": v_res.get("message", ""),
                                }
                            )

                if "workflow" in categories and not scenarios:
                    missing_evidence.append(
                        {
                            "category": "workflow",
                            "target_key": "*",
                            "reason": "未选择或创建多步骤业务场景，无法产出业务流程验收证据。",
                        }
                    )

                persisted_r0 = await self._save_round_and_evidence(
                    run_id,
                    next_round_idx,
                    "initial_frozen",
                    "执行冻结的首轮已批准用例与业务场景计划",
                    f"覆盖类别：{', '.join(categories)}",
                    "completed",
                    {
                        "cases_count": len(standard_cases),
                        "scenarios_count": len(scenarios),
                        "origin": origin,
                    },
                    r0_executions,
                    r0_evidence,
                    (time.monotonic() - r0_start) * 1000,
                    ctx=ctx,
                )
                all_evidence.extend(persisted_r0)
                next_round_idx += 1

                # ===== Specialist Category Evaluators =====
                target_ep_keys = {
                    t["target_key"] for t in targets if t.get("target_type") == "endpoint"
                }

                # 1. Auth Matrix
                if "auth" in categories:
                    t0 = time.monotonic()
                    auth_ev: list[dict[str, Any]] = []
                    auth_endpoints = [
                        ep_by_key[k]
                        for k in target_ep_keys
                        if k in ep_by_key and ep_by_key[k].auth_required
                    ][:5]
                    if not auth_endpoints and target_ep_keys:
                        first_k = next(iter(target_ep_keys))
                        if first_k in ep_by_key:
                            auth_endpoints = [ep_by_key[first_k]]
                    if profile.get("auth_matrix") and auth_endpoints:
                        for ep in auth_endpoints:
                            ev_list, miss_list = await run_auth_matrix_checks(
                                origin=origin,
                                endpoint=ep,
                                auth_matrix=profile["auth_matrix"],
                                allowed_env_vars=self.settings.target_auth_env_vars,
                                allowed_origins=self.settings.target_allowed_origins,
                                allow_writes=allow_writes,
                                max_bytes=self.settings.response_max_bytes,
                                trust_env=self.settings.trust_system_proxy,
                            )
                            auth_ev.extend(ev_list)
                            missing_evidence.extend(miss_list)
                            requests_used += len(ev_list)
                    elif not any(e["category"] == "auth" for e in all_evidence):
                        missing_evidence.append(
                            {
                                "category": "auth",
                                "target_key": next(iter(target_ep_keys), "*"),
                                "reason": (
                                    "未配置测试环境鉴权矩阵（auth_matrix）且无已批准鉴权用例，"
                                    "缺少多角色/过期会话证据。"
                                ),
                            }
                        )
                    if auth_ev:
                        persisted = await self._save_round_and_evidence(
                            run_id,
                            next_round_idx,
                            "auth_matrix",
                            "执行鉴权与权限矩阵对照检查（未登录、过期会话、多角色）",
                            "验证各身份返回状态码与预期授权矩阵一致",
                            "completed",
                            {"roles": len(profile.get("auth_matrix") or [])},
                            [],
                            auth_ev,
                            (time.monotonic() - t0) * 1000,
                            ctx=ctx,
                        )
                        all_evidence.extend(persisted)
                        next_round_idx += 1

                # 2. Security Static + Runtime Regression
                if "security" in categories:
                    t0 = time.monotonic()
                    sec_findings = list(frozen.get("security_findings") or [])
                    sec_ev: list[dict[str, Any]] = []
                    for f_idx, finding in enumerate(sec_findings):
                        f_status = finding.get("status", "warning")
                        sec_ev.append(
                            {
                                "evidence_key": f"r{next_round_idx}:sec-static-{f_idx}",
                                "target_type": "endpoint",
                                "target_key": "*",
                                "category": "security",
                                "case_id": str(finding.get("rule_id") or f"sec-{f_idx}"),
                                "case_version": 1,
                                "case_name": (
                                    f"源码防护回归 · {finding.get('rule_name', '安全规则')}"
                                ),
                                "assertion_index": f_idx,
                                "kind": "security_static_rule",
                                "expected": "verified",
                                "actual": f_status,
                                "actual_present": True,
                                "passed": True
                                if f_status == "verified"
                                else (False if f_status == "failed" else None),
                                "message": str(finding.get("detail") or ""),
                            }
                        )
                    security_report = {
                        "rules": sec_findings,
                        "verified_count": sum(
                            1 for r in sec_findings if r.get("status") == "verified"
                        ),
                        "failed_count": sum(1 for r in sec_findings if r.get("status") == "failed"),
                        "warning_count": sum(
                            1 for r in sec_findings if r.get("status") == "warning"
                        ),
                    }
                    if not sec_findings and not any(
                        e["category"] == "security" for e in all_evidence
                    ):
                        missing_evidence.append(
                            {
                                "category": "security",
                                "target_key": "*",
                                "reason": (
                                    "当前目录来自 OpenAPI 且无源码安全扫描记录或"
                                    "已批准安全回归用例。"
                                ),
                            }
                        )
                    if sec_ev:
                        persisted = await self._save_round_and_evidence(
                            run_id,
                            next_round_idx,
                            "security_static",
                            "汇总源码参数绑定、输出编码与限流防护回归规则",
                            "核对已验证防护规则无高危失败项",
                            "completed",
                            {"rules_checked": len(sec_findings)},
                            [],
                            sec_ev,
                            (time.monotonic() - t0) * 1000,
                            ctx=ctx,
                        )
                        all_evidence.extend(persisted)
                        next_round_idx += 1

                # 3. Idempotency & Concurrency
                if "idempotency" in categories:
                    t0 = time.monotonic()
                    idem_cases = [c for c in cases if c.get("category") == "idempotency"]
                    if not idem_cases:
                        missing_evidence.append(
                            {
                                "category": "idempotency",
                                "target_key": next(iter(target_ep_keys), "*"),
                                "reason": (
                                    "未配置已批准的幂等与并发用例"
                                    "（需提供隔离测试载荷及可选回读校验）。"
                                ),
                            }
                        )
                    elif not allow_writes:
                        missing_evidence.append(
                            {
                                "category": "idempotency",
                                "target_key": idem_cases[0]["endpoint_key"],
                                "reason": (
                                    "本次验收未勾选允许写操作，已跳过幂等与并发写入竞争测试。"
                                ),
                            }
                        )
                    else:
                        idem_ev: list[dict[str, Any]] = []
                        for ic in idem_cases:
                            ev_list = await run_idempotency_concurrency(
                                origin=origin,
                                case=ic,
                                auth_headers=auth_headers,
                                allowed_origins=self.settings.target_allowed_origins,
                                max_bytes=self.settings.response_max_bytes,
                                trust_env=self.settings.trust_system_proxy,
                            )
                            idem_ev.extend(ev_list)
                            requests_used += int(ic["request_spec"].get("concurrency") or 3)
                        persisted = await self._save_round_and_evidence(
                            run_id,
                            next_round_idx,
                            "idempotency",
                            "在隔离数据上执行重复提交与同步竞争并发测试",
                            "验证并发竞争无服务端异常且最终业务状态一致",
                            "completed",
                            {"cases": len(idem_cases)},
                            [],
                            idem_ev,
                            (time.monotonic() - t0) * 1000,
                            ctx=ctx,
                        )
                        all_evidence.extend(persisted)
                        next_round_idx += 1

                # 4. Dependency Fault
                if "dependency_fault" in categories:
                    t0 = time.monotonic()
                    fault_ev, fault_missing = await run_dependency_fault_checks(
                        origin=origin,
                        fault_stubs=list(profile.get("fault_stubs") or []),
                        target_keys=target_ep_keys,
                        auth_headers=auth_headers,
                        allowed_origins=self.settings.target_allowed_origins,
                        allow_writes=allow_writes,
                        max_bytes=self.settings.response_max_bytes,
                        trust_env=self.settings.trust_system_proxy,
                    )
                    missing_evidence.extend(fault_missing)
                    if fault_ev:
                        requests_used += len(fault_ev)
                        persisted = await self._save_round_and_evidence(
                            run_id,
                            next_round_idx,
                            "dependency_fault",
                            "按测试环境依赖替身规则模拟延迟、超时与上游错误",
                            "验证调用重试与降级响应达标",
                            "completed",
                            {"stubs": len(fault_ev)},
                            [],
                            fault_ev,
                            (time.monotonic() - t0) * 1000,
                            ctx=ctx,
                        )
                        all_evidence.extend(persisted)
                        next_round_idx += 1

                # 5. Compatibility & Regression
                if "compatibility" in categories:
                    t0 = time.monotonic()
                    if baseline_endpoints and baseline_catalog_version:
                        compat_report, compat_ev = evaluate_compatibility_diff(
                            baseline_endpoints,
                            catalog_endpoints,
                            from_version=baseline_catalog_version,
                            to_version=catalog_version,
                        )
                        persisted = await self._save_round_and_evidence(
                            run_id,
                            next_round_idx,
                            "compatibility",
                            f"以接口目录 v{baseline_catalog_version} 为基线执行契约兼容性比对",
                            "识别破坏性契约变更并标记受影响旧用例",
                            "completed",
                            {
                                "from_version": baseline_catalog_version,
                                "to_version": catalog_version,
                            },
                            [],
                            compat_ev,
                            (time.monotonic() - t0) * 1000,
                            ctx=ctx,
                        )
                        all_evidence.extend(persisted)
                        next_round_idx += 1
                    else:
                        missing_evidence.append(
                            {
                                "category": "compatibility",
                                "target_key": "*",
                                "reason": (
                                    "当前项目尚未存在旧版基线接口目录"
                                    "（至少需要 2 个版本才能执行契约兼容回归）。"
                                ),
                            }
                        )

                # 6. Dedicated Performance Load Runner
                if "performance" in categories:
                    t0 = time.monotonic()
                    perf_cfg = dict(profile.get("perf_config") or {})
                    perf_cfg.setdefault("max_p95_ms", pass_criteria.get("max_p95_ms", 800.0))
                    perf_cfg.setdefault("max_p99_ms", pass_criteria.get("max_p99_ms", 1500.0))
                    perf_cfg.setdefault("max_error_rate", pass_criteria.get("max_error_rate", 0.05))
                    perf_targets = [
                        c
                        for c in cases
                        if c.get("category") in {"functional", "performance"}
                        and (
                            allow_writes
                            or not is_mutating_method((c.get("request_spec") or {}).get("method"))
                        )
                    ]
                    if not perf_targets and target_ep_keys:
                        # Build read-only GET probes for selected endpoints when no perf case saved.
                        for key in list(target_ep_keys)[:3]:
                            ep = ep_by_key.get(key)
                            if ep and ep.method == "GET":
                                perf_targets.append(
                                    {
                                        "id": f"perf-probe-{key}",
                                        "endpoint_key": key,
                                        "request_spec": {
                                            "method": "GET",
                                            "path": re.sub(r"\{[^}]+\}", "1", ep.path),
                                            "query": {},
                                        },
                                    }
                                )
                    if perf_targets:
                        await self._append_event(
                            run_id,
                            "performance",
                            f"启动独立性能执行器：分档并发 {perf_cfg.get('tiers', [2, 5, 10])}。",
                        )
                        perf_report, perf_ev = await run_performance_load(
                            origin=origin,
                            target_cases=perf_targets,
                            perf_config=perf_cfg,
                            auth_headers=auth_headers,
                            allowed_origins=self.settings.target_allowed_origins,
                            allow_writes=allow_writes,
                            max_bytes=self.settings.response_max_bytes,
                            trust_env=self.settings.trust_system_proxy,
                        )
                        persisted = await self._save_round_and_evidence(
                            run_id,
                            next_round_idx,
                            "performance",
                            "运行独立分档并发性能执行器（P95/P99、吞吐、错误率与稳态漂移）",
                            f"P95 <= {perf_cfg['max_p95_ms']}ms, P99 <= {perf_cfg['max_p99_ms']}ms",
                            "completed",
                            perf_cfg,
                            [],
                            perf_ev,
                            (time.monotonic() - t0) * 1000,
                            ctx=ctx,
                        )
                        all_evidence.extend(persisted)
                        next_round_idx += 1
                    else:
                        missing_evidence.append(
                            {
                                "category": "performance",
                                "target_key": "*",
                                "reason": "未找到可供压测的只读/性能用例或 GET 目标接口。",
                            }
                        )

                # ===== Automatic Multi-Round Supplementary Testing (Control Follow-up) =====
                failed_initial = [e for e in all_evidence if e.get("passed") is False]
                if (
                    enable_agent_followups
                    and failed_initial
                    and next_round_idx < max_rounds
                    and requests_used < max_target_requests
                ):
                    # Deterministic control follow-up for failed GET endpoints:
                    # compare empty/no-filter query structure within scope and budget.
                    failed_get_keys = list(
                        dict.fromkeys(
                            e["target_key"]
                            for e in failed_initial
                            if e["target_type"] == "endpoint" and e["target_key"].startswith("GET ")
                        )
                    )
                    control_cases: list[tuple[str, RequestCase, dict[str, Any]]] = []
                    for key in failed_get_keys[:2]:
                        ep = ep_by_key.get(key)
                        if ep is None:
                            continue
                        clean_path = re.sub(r"\{[^}]+\}", "1", ep.path)
                        # Check matching approved cases to compare empty vs non-empty query.
                        matching = [c for c in cases if c["endpoint_key"] == key]
                        base_assertions = (
                            matching[0]["request_spec"].get("assertions")
                            if matching
                            else [{"kind": "status", "expected": 200}]
                        )
                        ctrl_spec = {
                            "method": "GET",
                            "path": clean_path,
                            "query": {"keyword": "__api_agent_empty_control__"}
                            if any(
                                p.location == "query" and "keyword" in p.name.lower()
                                for p in ep.parameters
                            )
                            else {},
                            "assertions": base_assertions,
                        }
                        control_cases.append(
                            (
                                key,
                                compile_case_to_request(f"ctrl-{len(control_cases)}", ctrl_spec),
                                ctrl_spec,
                            )
                        )
                    if control_cases and requests_used + len(control_cases) <= max_target_requests:
                        t_ctrl = time.monotonic()
                        await self._append_event(
                            run_id,
                            "followup",
                            (
                                f"第 {next_round_idx} 轮补测：针对 {len(control_cases)} 个失败 "
                                "GET 接口执行对照验证（比较空结果与有结果响应结构）。"
                            ),
                        )
                        ctrl_res = await execute_case_batch(
                            execution_service=execution_service,
                            origin=origin,
                            allowed_methods=allowed_methods,
                            path_templates=path_templates,
                            auth_ref=auth_ref,
                            variables={},
                            requests=[item[1] for item in control_cases],
                            engine=engine,
                            timeout_ms=20_000,
                        )
                        requests_used += len(control_cases)
                        ctrl_ev: list[dict[str, Any]] = []
                        for idx, ex in enumerate(ctrl_res.get("executions") or []):
                            tkey, req_obj, _spec = control_cases[idx]
                            for a_res in ex.get("assertions") or []:
                                a_idx = int(a_res.get("index", 0))
                                exp_val = (
                                    req_obj.assertions[a_idx].expected
                                    if 0 <= a_idx < len(req_obj.assertions)
                                    else None
                                )
                                ctrl_ev.append(
                                    {
                                        "evidence_key": f"r{next_round_idx}:ctrl-{idx}:a{a_idx}",
                                        "target_type": "endpoint",
                                        "target_key": tkey,
                                        "category": "functional",
                                        "case_id": f"control-{idx}",
                                        "case_version": 1,
                                        "case_name": f"Agent 自动对照补测 · {tkey}",
                                        "assertion_index": a_idx,
                                        "kind": a_res.get("kind", "status"),
                                        "pointer": a_res.get("pointer", ""),
                                        "expected": exp_val,
                                        "actual": a_res.get("actual"),
                                        "actual_present": bool(a_res.get("actual_present", False)),
                                        "actual_type": a_res.get("actual_type"),
                                        "passed": a_res.get("passed"),
                                        "http_status": ex.get("http_status"),
                                        "latency_ms": ex.get("response_time_ms"),
                                        "message": f"[对照补测] {a_res.get('message') or ''}",
                                    }
                                )
                        persisted = await self._save_round_and_evidence(
                            run_id,
                            next_round_idx,
                            "agent_followup",
                            (
                                f"首轮检测到 {len(failed_initial)} 条失败断言，"
                                "在只读预算内执行对照验证"
                            ),
                            "确认失败是否跨有结果/无结果查询稳定复现",
                            "completed",
                            {
                                "followups": [c[0] for c in control_cases],
                                "allow_mutating_followups": allow_mutating_followups,
                            },
                            ctrl_res.get("executions") or [],
                            ctrl_ev,
                            (time.monotonic() - t_ctrl) * 1000,
                            ctx=ctx,
                        )
                        all_evidence.extend(persisted)
                        next_round_idx += 1

                # Compute deterministic authoritative coverage matrix & verdict
                coverage_matrix, verdict, summary_metrics = build_coverage_and_verdict(
                    targets=targets,
                    selected_categories=categories,
                    required_categories=required_categories,
                    evidence_rows=all_evidence,
                    missing_evidence=missing_evidence,
                    max_failed_assertions=int(pass_criteria.get("max_failed_assertions") or 0),
                )

                # Optional Agent evidence-grounded commentary (never overrides verdict)
                max_model_calls = _parse_max_model_calls(budget_cfg)
                commentary = await self._build_commentary(
                    agent=agent,
                    verdict=verdict,
                    summary_metrics=summary_metrics,
                    evidence=all_evidence,
                    missing_evidence=missing_evidence,
                    max_model_calls=max_model_calls,
                    ctx=ctx,
                )
                if commentary and commentary.get("used_llm"):
                    model_calls_used += 1

        except TimeoutError:
            final_status = "timed_out"
            stop_reason = "wall_time_exhausted"
            coverage_matrix, verdict, summary_metrics = build_coverage_and_verdict(
                targets=targets,
                selected_categories=categories,
                required_categories=required_categories,
                evidence_rows=all_evidence,
                missing_evidence=missing_evidence,
                max_failed_assertions=int(pass_criteria.get("max_failed_assertions") or 0),
            )
        except asyncio.CancelledError:
            final_status = "cancelled"
            stop_reason = "cancelled_by_user"
            coverage_matrix, verdict, summary_metrics = build_coverage_and_verdict(
                targets=targets,
                selected_categories=categories,
                required_categories=required_categories,
                evidence_rows=all_evidence,
                missing_evidence=missing_evidence,
                max_failed_assertions=int(pass_criteria.get("max_failed_assertions") or 0),
            )
            with anyio.CancelScope(shield=True):
                await self._finalize_run(
                    run_id,
                    status=final_status,
                    verdict=verdict,
                    stop_reason=stop_reason,
                    coverage_matrix=coverage_matrix,
                    missing_evidence=missing_evidence,
                    summary_metrics=summary_metrics,
                    perf_report=perf_report,
                    compat_report=compat_report,
                    security_report=security_report,
                    commentary=commentary,
                    budget_usage={
                        "rounds_executed": next_round_idx,
                        "max_rounds": max_rounds,
                        "target_requests_used": requests_used,
                        "max_target_requests": max_target_requests,
                        "model_calls_used": model_calls_used,
                        "max_model_calls": _parse_max_model_calls(budget_cfg),
                    },
                    duration_ms=(time.monotonic() - started_mono) * 1000,
                    ctx=ctx,
                )
            raise
        except Exception:
            logger.exception("Acceptance run %s failed unexpectedly", run_id)
            final_status = "error"
            stop_reason = "acceptance_internal_error"
            coverage_matrix, verdict, summary_metrics = build_coverage_and_verdict(
                targets=targets,
                selected_categories=categories,
                required_categories=required_categories,
                evidence_rows=all_evidence,
                missing_evidence=missing_evidence,
                max_failed_assertions=int(pass_criteria.get("max_failed_assertions") or 0),
            )

        await self._finalize_run(
            run_id,
            status=final_status,
            verdict=verdict,
            stop_reason=stop_reason,
            coverage_matrix=coverage_matrix,
            missing_evidence=missing_evidence,
            summary_metrics=summary_metrics,
            perf_report=perf_report,
            compat_report=compat_report,
            security_report=security_report,
            commentary=commentary,
            budget_usage={
                "rounds_executed": next_round_idx,
                "max_rounds": max_rounds,
                "target_requests_used": requests_used,
                "max_target_requests": max_target_requests,
                "model_calls_used": model_calls_used,
                "max_model_calls": _parse_max_model_calls(budget_cfg),
            },
            duration_ms=(time.monotonic() - started_mono) * 1000,
            ctx=ctx,
        )

    async def _build_commentary(
        self,
        *,
        agent: AgentService | None,
        verdict: str,
        summary_metrics: dict[str, Any],
        evidence: list[dict[str, Any]],
        missing_evidence: list[dict[str, Any]],
        max_model_calls: int,
        ctx: Context,
    ) -> dict[str, Any]:
        """根据真实证据生成报告解读；优先调用已配置模型，未配置或超时则输出确定性证据总结。"""
        failed = [e for e in evidence if e.get("passed") is False]
        deterministic_recs: list[str] = []
        for item in failed[:5]:
            ptr_txt = item.get("pointer") or "-"
            msg_txt = item.get("message") or "期望与实际不符"
            deterministic_recs.append(
                f"[{item['evidence_key']}] 修复 {item['target_key']} 的 "
                f"{item['kind']}({ptr_txt}) 断言偏差：{msg_txt}。"
            )
        for miss in missing_evidence[:5]:
            deterministic_recs.append(f"补齐 [{miss['category']}] 缺失证据：{miss['reason']}")

        verdict_cn = {
            "passed": "通过",
            "failed": "不通过",
            "insufficient_evidence": "证据不足",
        }.get(verdict, verdict)
        tot_ev = summary_metrics.get("total_evidence", 0)
        p_ev = summary_metrics.get("passed_assertions", 0)
        f_ev = summary_metrics.get("failed_assertions", 0)
        m_ev = summary_metrics.get("missing_evidence_count", 0)
        fallback_overview = (
            f"本次自动验收系统裁定为「{verdict_cn}」：共记录 {tot_ev} 条断言证据，"
            f"通过 {p_ev} 条、失败 {f_ev} 条、缺失前提/证据 {m_ev} 项。"
        )
        if agent is None or getattr(agent, "client", None) is None or max_model_calls <= 0:
            return {
                "used_llm": False,
                "overview": fallback_overview,
                "recommendations": deterministic_recs,
                "referenced_evidence_ids": [e["evidence_key"] for e in failed[:10]],
            }

        try:
            from api_agent.llm.schemas import ChatCompletionRequest, ChatMessage

            prompt_data = ctx.clean(
                {
                    "authoritative_verdict": verdict,
                    "summary_metrics": summary_metrics,
                    "failed_evidence": failed[:20],
                    "missing_evidence": missing_evidence[:10],
                }
            )
            async with asyncio.timeout(25.0):
                resp = await agent.client.chat_completion(
                    ChatCompletionRequest(
                        model=agent.client.model,
                        messages=[
                            ChatMessage(
                                role="system",
                                content=(
                                    "你是 API 验收报告解读助手。只输出 JSON 对象："
                                    '{"overview": "中文概述", "recommendations": ["建议1", ...]}。'
                                    "严格基于给定证据 ID 解释失败原因，"
                                    "不得篡改系统裁定结论，不得虚构未执行的检查。"
                                ),
                            ),
                            ChatMessage(
                                role="user",
                                content=json.dumps(prompt_data, ensure_ascii=False),
                            ),
                        ],
                        temperature=0.1,
                        max_tokens=1200,
                        response_format={"type": "json_object"},
                    )
                )
            parsed = json.loads((resp.content or "").strip())
            if isinstance(parsed, dict) and isinstance(parsed.get("overview"), str):
                return {
                    "used_llm": True,
                    "overview": ctx.text(parsed["overview"])[:3000],
                    "recommendations": [
                        ctx.text(str(r))[:400] for r in (parsed.get("recommendations") or [])[:12]
                    ],
                    "referenced_evidence_ids": [e["evidence_key"] for e in failed[:10]],
                }
        except Exception:
            pass
        return {
            "used_llm": False,
            "overview": fallback_overview,
            "recommendations": deterministic_recs,
            "referenced_evidence_ids": [e["evidence_key"] for e in failed[:10]],
        }

    async def _execute_multi_url_run(
        self,
        *,
        run_id: str,
        project_id: str,
        catalog_version_id: str | None,
        frozen: dict[str, Any],
        categories: list[TestCategory],
        required_categories: list[TestCategory],
        engine: str,
        execution_service: ExecutionService,
        agent: AgentService | None,
        started_mono: float,
        ctx: Context,
    ) -> None:
        """多目标 URL 冻结执行流水线：按目标 URL 独立运行并推送逐条结果与逐 URL 汇总。"""
        frozen_targets: list[dict[str, Any]] = list(frozen.get("frozen_targets") or [])
        cases: list[dict[str, Any]] = list(frozen.get("cases") or [])
        targets: list[dict[str, str]] = list(frozen.get("targets") or [])
        pass_criteria: dict[str, Any] = dict(frozen.get("pass_criteria") or {})
        budget_cfg: dict[str, Any] = dict(frozen.get("budget") or {})
        allow_writes = bool(frozen.get("allow_writes", False))

        max_rounds = int(budget_cfg.get("max_rounds") or 2)
        max_target_requests = int(budget_cfg.get("max_target_requests") or 120)
        wall_time = float(budget_cfg.get("wall_time_seconds") or 180.0)

        catalog_endpoints: list[CatalogEndpoint] = []
        runtime_auth: dict[str, Any] | None = None
        saved_test_account: dict[str, Any] | None = None
        async with self.database.session() as session:
            if catalog_version_id:
                row = await session.get(ProjectCatalogVersion, catalog_version_id)
                if row:
                    catalog_endpoints = [
                        CatalogEndpoint.model_validate(ep) for ep in (row.endpoints or [])
                    ]
            from api_agent.projects.models import ProjectConfig

            cfg_row = await session.scalar(
                select(ProjectConfig).where(ProjectConfig.project_id == project_id)
            )
            if cfg_row is not None:
                extra_secrets: set[str] = set(ctx.redactor.secrets)
                if isinstance(cfg_row.runtime_auth_json, dict):
                    raw_tok = str(cfg_row.runtime_auth_json.get("token") or "").strip()
                    if raw_tok:
                        runtime_auth = dict(cfg_row.runtime_auth_json)
                        if len(raw_tok) >= 4:
                            extra_secrets.add(raw_tok)
                if isinstance(cfg_row.test_account_json, dict):
                    acct_pwd = str(cfg_row.test_account_json.get("password") or "")
                    if acct_pwd and len(acct_pwd) >= 4:
                        extra_secrets.add(acct_pwd)
                    if (
                        cfg_row.test_account_json.get("status") == "valid"
                        and cfg_row.test_account_json.get("identifier")
                        and acct_pwd
                    ):
                        saved_test_account = dict(cfg_row.test_account_json)
                if len(extra_secrets) > len(ctx.redactor.secrets):
                    ctx.redactor.secrets = tuple(sorted(extra_secrets, key=len, reverse=True))
        ep_by_key = {ep.key: ep for ep in catalog_endpoints}
        cases_by_ep: dict[str, list[dict[str, Any]]] = {}
        for case in cases:
            cases_by_ep.setdefault(str(case.get("endpoint_key") or ""), []).append(case)

        all_evidence: list[dict[str, Any]] = []
        missing_evidence: list[dict[str, Any]] = []
        stop_reason = "completed"
        final_status = "completed"
        requests_used = 0
        model_calls_used = 0
        next_round_idx = 0

        # Track structured per-URL -> per-endpoint -> per-case -> per-round results in place
        url_state: dict[str, dict[str, Any]] = {}
        for ft in frozen_targets:
            tid = str(ft["id"])
            ep_records: dict[str, dict[str, Any]] = {}
            for ek in ft.get("endpoint_keys") or []:
                ep_obj = ep_by_key.get(ek)
                ep_records[ek] = {
                    "endpoint_key": ek,
                    "method": ep_obj.method if ep_obj else ek.split(" ", 1)[0],
                    "path": ep_obj.path if ep_obj else (ek.split(" ", 1)[1] if " " in ek else ek),
                    "summary": ep_obj.summary if ep_obj else "",
                    "status": "pending",
                    "http_status": None,
                    "latency_ms": None,
                    "passed": 0,
                    "failed": 0,
                    "skipped": 0,
                    "insufficient_evidence": 0,
                    "cases": {},
                }
            url_state[tid] = {
                "target_url_id": tid,
                "service_key": ft.get("service_key") or "default",
                "service_name": ft.get("service_name") or "默认服务",
                "label": ft.get("label") or "默认节点",
                "base_url": str(ft.get("base_url") or ""),
                "status": "running",
                "verdict": "pending",
                "passed": 0,
                "failed": 0,
                "skipped": 0,
                "insufficient_evidence": 0,
                "total_cases": 0,
                "endpoint_count": len(ep_records),
                "endpoints": ep_records,
            }

        def _record_case_outcome(
            *,
            tid: str,
            ek: str,
            case: dict[str, Any],
            round_index: int,
            status: str,
            http_status: int | None,
            latency_ms: float | None,
            error_kind: str | None,
            assertions: list[dict[str, Any]],
            ev_items: list[dict[str, Any]],
        ) -> None:
            u_bucket = url_state[tid]
            ep_bucket = u_bucket["endpoints"].get(ek)
            if ep_bucket is None:
                return
            cid = str(case["id"])
            c_bucket = ep_bucket["cases"].setdefault(
                cid,
                {
                    "case_id": cid,
                    "case_version": int(case.get("version") or 1),
                    "case_name": str(case.get("name") or cid),
                    "category": str(case.get("category") or "functional"),
                    "status": status,
                    "http_status": http_status,
                    "latency_ms": latency_ms,
                    "rounds": [],
                },
            )
            c_bucket["status"] = status
            c_bucket["http_status"] = http_status
            c_bucket["latency_ms"] = latency_ms
            c_bucket["rounds"].append(
                {
                    "round_index": round_index,
                    "status": status,
                    "http_status": http_status,
                    "latency_ms": latency_ms,
                    "error_kind": error_kind,
                    "assertions": assertions,
                    "evidence": [
                        {
                            "evidence_key": e["evidence_key"],
                            "kind": e["kind"],
                            "pointer": e.get("pointer", ""),
                            "expected": e.get("expected"),
                            "actual": e.get("actual"),
                            "actual_present": e.get("actual_present", False),
                            "passed": e.get("passed"),
                            "message": e.get("message", ""),
                        }
                        for e in ev_items
                    ],
                }
            )
            # Recompute endpoint summary from its latest case statuses
            ep_cases = list(ep_bucket["cases"].values())
            ep_bucket["passed"] = sum(1 for c in ep_cases if c["status"] == "passed")
            ep_bucket["failed"] = sum(1 for c in ep_cases if c["status"] == "failed")
            ep_bucket["skipped"] = sum(1 for c in ep_cases if c["status"] == "skipped")
            ep_bucket["insufficient_evidence"] = sum(
                1 for c in ep_cases if c["status"] == "insufficient_evidence"
            )
            ep_bucket["http_status"] = http_status
            ep_bucket["latency_ms"] = latency_ms
            if ep_bucket["failed"] > 0:
                ep_bucket["status"] = "failed"
            elif ep_bucket["passed"] > 0:
                ep_bucket["status"] = "passed"
            elif ep_bucket["skipped"] > 0:
                ep_bucket["status"] = "skipped"
            else:
                ep_bucket["status"] = "insufficient_evidence"

            # Emit real-time in-place update frame
            self._emit(
                run_id,
                {
                    "type": "case_result",
                    "target_url_id": tid,
                    "target_url": u_bucket["base_url"],
                    "service_key": u_bucket["service_key"],
                    "service_name": u_bucket["service_name"],
                    "target_label": u_bucket["label"],
                    "endpoint_key": ek,
                    "case_id": cid,
                    "case_version": c_bucket["case_version"],
                    "case_name": c_bucket["case_name"],
                    "category": c_bucket["category"],
                    "round_index": round_index,
                    "status": status,
                    "passed": (
                        True if status == "passed" else (False if status == "failed" else None)
                    ),
                    "http_status": http_status,
                    "latency_ms": latency_ms,
                    "error_kind": error_kind,
                    "assertions": ctx.clean(assertions),
                    "evidence": ctx.clean(c_bucket["rounds"][-1]["evidence"]),
                },
            )

        def _build_url_summaries_list() -> list[dict[str, Any]]:
            result: list[dict[str, Any]] = []
            for ft in frozen_targets:
                u = url_state[str(ft["id"])]
                eps_out: list[dict[str, Any]] = []
                p_cnt = f_cnt = s_cnt = i_cnt = 0
                for ep_b in u["endpoints"].values():
                    cases_list = list(ep_b["cases"].values())
                    if not cases_list:
                        ep_b["status"] = "insufficient_evidence"
                        ep_b["insufficient_evidence"] = 1
                    p_cnt += ep_b["passed"]
                    f_cnt += ep_b["failed"]
                    s_cnt += ep_b["skipped"]
                    i_cnt += ep_b["insufficient_evidence"]
                    eps_out.append({**ep_b, "cases": cases_list})
                if f_cnt > 0:
                    u_verdict = "failed"
                elif p_cnt > 0 and i_cnt == 0:
                    u_verdict = "passed"
                else:
                    u_verdict = "insufficient_evidence"
                result.append(
                    {
                        "target_url_id": u["target_url_id"],
                        "service_key": u["service_key"],
                        "service_name": u["service_name"],
                        "label": u["label"],
                        "base_url": u["base_url"],
                        "status": "completed",
                        "verdict": u_verdict,
                        "passed": p_cnt,
                        "failed": f_cnt,
                        "skipped": s_cnt,
                        "insufficient_evidence": i_cnt,
                        "total_cases": p_cnt + f_cnt + s_cnt + i_cnt,
                        "endpoint_count": len(eps_out),
                        "endpoints": eps_out,
                    }
                )
            return result

        async def _run_one_case_on_target(
            *,
            ft: dict[str, Any],
            ek: str,
            case: dict[str, Any],
            round_index: int,
            spec_override: dict[str, Any] | None = None,
        ) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
            nonlocal requests_used
            tid = str(ft["id"])
            base_url = str(ft["base_url"])
            origin, base_prefix = _split_target_base_url(base_url)
            spec = dict(spec_override or case["request_spec"])
            method = str(spec.get("method") or "GET").upper()
            raw_path = str(spec.get("path") or "/")
            full_path = f"{base_prefix}{raw_path}" if base_prefix else raw_path
            spec_headers = dict(spec.get("headers") or {})
            ep_obj = ep_by_key.get(ek)

            # In-memory credential substitution for verified login functional cases so
            # placeholder examples (e.g. demo@example.com) test real login without storing secrets.
            if (
                saved_test_account is not None
                and str(case.get("category") or "") == "functional"
                and ep_obj is not None
                and ek == str(saved_test_account.get("login_endpoint_key") or "")
            ):
                from api_agent.acceptance.workbench_collab import _build_login_body

                spec["body"] = _build_login_body(ep_obj, saved_test_account)

            effective_auth = None if spec.get("auth_mode") == "none" else ft.get("auth_ref")
            case_runtime_secrets: dict[str, str] | None = None
            if (
                effective_auth is None
                and runtime_auth is not None
                and spec.get("auth_mode") != "none"
                and str(case.get("category") or "") != "auth"
            ):
                r_service = str(runtime_auth.get("service_key") or "").strip()
                r_origin = str(runtime_auth.get("source_origin") or "").strip()
                ft_service = str(ft.get("service_key") or "default").strip()
                same_service = (
                    not r_service
                    or r_service == "default"
                    or ft_service == r_service
                    or (bool(r_origin) and origin == r_origin)
                )
                should_inject = same_service
                if should_inject and ep_obj is not None:
                    from api_agent.acceptance.workbench_collab import (
                        _is_login_endpoint,
                        _is_register_endpoint,
                    )

                    # Source scans may miss authentication enforced by service-wide filters.
                    should_inject = not (
                        _is_login_endpoint(ep_obj) or _is_register_endpoint(ep_obj)
                    )

                r_token = str(runtime_auth.get("token") or "").strip()
                r_header = str(runtime_auth.get("header_name") or "Authorization").strip()
                raw_prefix = str(runtime_auth.get("prefix") or "")
                if should_inject and r_token and r_header:
                    if (
                        r_header.lower() == "authorization"
                        and raw_prefix.strip().lower() == "bearer"
                    ):
                        effective_auth = {
                            "kind": "bearer",
                            "env_var": "PROJECT_RUNTIME_TOKEN",
                        }
                        case_runtime_secrets = {"PROJECT_RUNTIME_TOKEN": r_token}
                    else:
                        clean_prefix = (
                            ""
                            if (
                                r_header.lower() != "authorization"
                                and raw_prefix.strip().lower() == "bearer"
                            )
                            else raw_prefix
                        )
                        effective_auth = {
                            "kind": "header",
                            "env_var": "PROJECT_RUNTIME_TOKEN",
                            "header_name": r_header,
                        }
                        case_runtime_secrets = {"PROJECT_RUNTIME_TOKEN": f"{clean_prefix}{r_token}"}
            spec_with_prefix = {**spec, "path": full_path, "headers": spec_headers}

            template_paths = [full_path]
            if ep_obj:
                tpl_p = f"{base_prefix}{ep_obj.path}" if base_prefix else ep_obj.path
                if tpl_p not in template_paths:
                    template_paths.append(tpl_p)

            is_ws_case = (
                method == "WEBSOCKET"
                or str(spec.get("protocol") or "").lower() == "websocket"
                or (ep_obj is not None and ep_obj.method == "WEBSOCKET")
            )
            if is_ws_case:
                req_case = None
                ws_spec = spec_with_prefix
                if case_runtime_secrets and effective_auth:
                    hdr_name = (
                        "Authorization"
                        if effective_auth.get("kind") == "bearer"
                        else str(effective_auth.get("header_name") or "Authorization")
                    )
                    hdr_val = (
                        f"Bearer {case_runtime_secrets['PROJECT_RUNTIME_TOKEN']}"
                        if effective_auth.get("kind") == "bearer"
                        else case_runtime_secrets["PROJECT_RUNTIME_TOKEN"]
                    )
                    ws_hdrs = {
                        k: v for k, v in spec_headers.items() if k.lower() != hdr_name.lower()
                    }
                    ws_hdrs[hdr_name] = hdr_val
                    ws_spec = {**spec_with_prefix, "headers": ws_hdrs}
                res = await execute_websocket_case(
                    streams=self._get_streams(),
                    settings=self.settings,
                    origin=origin,
                    spec=ws_spec,
                    auth_ref=None if case_runtime_secrets else effective_auth,
                    category=str(case.get("category") or "functional"),
                )
            else:
                # Empty assertions compile to a JSON check, which cannot validate an SSE stream.
                if ep_obj and _is_sse_endpoint(ep_obj) and not spec_with_prefix.get("assertions"):
                    spec_with_prefix["assertions"] = [{"kind": "response_time", "expected": 15000}]
                # Bind only the generator's fixed, non-sensitive compatibility values. The
                # execution schema requires runtime placeholders for custom request headers.
                header_vars: dict[str, str] = {}
                for name, value in spec_headers.items():
                    if (name, value) in COMPATIBILITY_HEADERS:
                        variable = f"compat_header_{len(header_vars)}"
                        header_vars[variable] = value
                        spec_headers[name] = "{{" + variable + "}}"
                req_case = compile_case_to_request(f"c-{case['id'][:10]}", spec_with_prefix)
                res = await execute_case_batch(
                    execution_service=execution_service,
                    origin=origin,
                    allowed_methods=[method],
                    path_templates=template_paths,
                    auth_ref=effective_auth,
                    variables=header_vars,
                    requests=[req_case],
                    engine=engine,
                    timeout_ms=20_000,
                    strict_scope=False,
                    runtime_secrets=case_runtime_secrets,
                )
            requests_used += 1
            ex_list = res.get("executions") or []
            exec_records: list[dict[str, Any]] = []
            ev_records: list[dict[str, Any]] = []
            case_status = "insufficient_evidence"
            t_short = tid[:8]
            c_short = str(case["id"])[:10]

            if not ex_list:
                batch_err = str(res.get("error_kind") or res.get("status") or "invalid_plan")
                hint = (
                    f"发包前校验未通过（{batch_err}）：请检查目标 URL 白名单、"
                    "TARGET_AUTH_ENV_VARS 鉴权环境变量配置或用例路径模板。"
                )
                err_assertion = {
                    "index": -1,
                    "kind": "transport",
                    "pointer": "",
                    "expected": "请求计划通过安全与鉴权范围校验",
                    "actual": batch_err,
                    "passed": False,
                    "message": hint,
                }
                ev_records.append(
                    {
                        "evidence_key": f"r{round_index}:{t_short}:{c_short}:plan_err",
                        "target_url_id": tid,
                        "target_url": base_url,
                        "service_key": ft.get("service_key") or "default",
                        "service_name": ft.get("service_name") or "默认服务",
                        "target_label": ft.get("label") or "默认节点",
                        "target_type": "endpoint",
                        "target_key": ek,
                        "category": case["category"],
                        "case_id": case["id"],
                        "case_version": case["version"],
                        "case_name": case["name"],
                        "assertion_index": 0,
                        "kind": "transport",
                        "pointer": "",
                        "expected": "请求计划通过安全与鉴权范围校验",
                        "actual": batch_err,
                        "actual_present": True,
                        "actual_type": "string",
                        "passed": False,
                        "http_status": None,
                        "latency_ms": None,
                        "error_kind": "plan_rejected",
                        "message": hint,
                    }
                )
                exec_records.append(
                    {
                        "target_url_id": tid,
                        "target_url": base_url,
                        "service_key": ft.get("service_key") or "default",
                        "service_name": ft.get("service_name") or "默认服务",
                        "target_label": ft.get("label") or "默认节点",
                        "case_id": case["id"],
                        "case_version": case["version"],
                        "case_name": case["name"],
                        "endpoint_key": ek,
                        "category": case["category"],
                        "status": "error",
                        "http_status": None,
                        "response_time_ms": None,
                        "error_kind": "plan_rejected",
                        "assertions": [err_assertion],
                    }
                )
                case_status = "failed"
                _record_case_outcome(
                    tid=tid,
                    ek=ek,
                    case=case,
                    round_index=round_index,
                    status=case_status,
                    http_status=None,
                    latency_ms=None,
                    error_kind="plan_rejected",
                    assertions=[err_assertion],
                    ev_items=ev_records,
                )
                return case_status, exec_records, ev_records

            for ex in ex_list:
                raw_status = str(ex.get("status") or "error")
                http_st = ex.get("http_status")
                lat_ms = ex.get("response_time_ms")
                err_k = ex.get("error_kind")
                assertions_raw = list(ex.get("assertions") or [])
                assertions_spec = req_case.assertions if req_case is not None else []
                enriched_assertions: list[dict[str, Any]] = []
                any_failed = False
                any_passed = False

                if err_k and http_st is None:
                    transport_hint = _format_transport_error_hint(str(err_k), base_url, raw_path)
                    transport_passed: bool | None = None if err_k == "write_not_allowed" else False
                    if transport_passed is False:
                        any_failed = True
                    transport_expected = (
                        "目标服务可达并完成 WebSocket 握手"
                        if is_ws_case
                        else "目标服务可达并返回有效 HTTP 响应"
                    )
                    enriched_assertions.append(
                        {
                            "index": -1,
                            "kind": "transport",
                            "pointer": "",
                            "expected": transport_expected,
                            "actual": str(err_k),
                            "passed": transport_passed,
                            "message": transport_hint,
                        }
                    )
                    ev_records.append(
                        {
                            "evidence_key": f"r{round_index}:{t_short}:{c_short}:err",
                            "target_url_id": tid,
                            "target_url": base_url,
                            "service_key": ft.get("service_key") or "default",
                            "service_name": ft.get("service_name") or "默认服务",
                            "target_label": ft.get("label") or "默认节点",
                            "target_type": "endpoint",
                            "target_key": ek,
                            "category": case["category"],
                            "case_id": case["id"],
                            "case_version": case["version"],
                            "case_name": case["name"],
                            "assertion_index": 0,
                            "kind": "transport",
                            "pointer": "",
                            "expected": transport_expected,
                            "actual": str(err_k),
                            "actual_present": True,
                            "actual_type": "string",
                            "passed": transport_passed,
                            "http_status": http_st,
                            "latency_ms": lat_ms,
                            "error_kind": err_k,
                            "message": transport_hint,
                        }
                    )

                for a_res in assertions_raw:
                    a_idx = int(a_res.get("index", 0))
                    exp_val = (
                        assertions_spec[a_idx].expected
                        if 0 <= a_idx < len(assertions_spec)
                        else a_res.get("expected")
                    )
                    passed_val = a_res.get("passed")
                    raw_msg = str(a_res.get("message") or "")
                    if http_st is None and err_k and raw_msg == "Response could not be evaluated":
                        raw_msg = "未收到目标服务 HTTP 响应，无法评估该断言"
                    if passed_val is False:
                        any_failed = True
                    elif passed_val is True:
                        any_passed = True
                    enriched_assertions.append(
                        {
                            **a_res,
                            "kind": a_res.get("kind", "status"),
                            "pointer": a_res.get("pointer", ""),
                            "expected": exp_val,
                            "actual": a_res.get("actual"),
                            "passed": passed_val,
                            "message": raw_msg,
                        }
                    )
                    ev_records.append(
                        {
                            "evidence_key": f"r{round_index}:{t_short}:{c_short}:a{a_idx}",
                            "target_url_id": tid,
                            "target_url": base_url,
                            "service_key": ft.get("service_key") or "default",
                            "service_name": ft.get("service_name") or "默认服务",
                            "target_label": ft.get("label") or "默认节点",
                            "target_type": "endpoint",
                            "target_key": ek,
                            "category": case["category"],
                            "case_id": case["id"],
                            "case_version": case["version"],
                            "case_name": case["name"],
                            "assertion_index": a_idx,
                            "kind": a_res.get("kind", "status"),
                            "pointer": a_res.get("pointer", ""),
                            "expected": exp_val,
                            "actual": a_res.get("actual"),
                            "actual_present": bool(a_res.get("actual_present", False)),
                            "actual_type": a_res.get("actual_type"),
                            "passed": passed_val,
                            "http_status": http_st,
                            "latency_ms": lat_ms,
                            "error_kind": err_k,
                            "message": raw_msg,
                        }
                    )

                raw_body = (ex.get("response") or {}).get("body")
                if (
                    http_st is not None
                    and pass_criteria.get("forbid_stacktrace_leak", True)
                    and (
                        spec.get("check_no_stacktrace")
                        or case["category"] in {"exception", "validation", "security"}
                    )
                ):
                    leaks = detect_internal_error_leak(raw_body)
                    leak_msg = (
                        "未检测到内部堆栈或 SQL 错误泄露"
                        if not leaks
                        else f"响应体泄露内部错误特征：{', '.join(leaks)}"
                    )
                    if leaks:
                        any_failed = True
                        enriched_assertions.append(
                            {
                                "index": 900,
                                "kind": "no_stacktrace_leak",
                                "pointer": "",
                                "expected": "无堆栈或 SQL 内部错误泄露",
                                "actual": leaks,
                                "passed": False,
                                "message": leak_msg,
                            }
                        )
                    ev_records.append(
                        {
                            "evidence_key": f"r{round_index}:{t_short}:{c_short}:leak",
                            "target_url_id": tid,
                            "target_url": base_url,
                            "service_key": ft.get("service_key") or "default",
                            "service_name": ft.get("service_name") or "默认服务",
                            "target_label": ft.get("label") or "默认节点",
                            "target_type": "endpoint",
                            "target_key": ek,
                            "category": case["category"],
                            "case_id": case["id"],
                            "case_version": case["version"],
                            "case_name": f"{case['name']} · 堆栈/内部错误泄露检测",
                            "assertion_index": 900,
                            "kind": "no_stacktrace_leak",
                            "pointer": "",
                            "expected": "无堆栈或 SQL 内部错误泄露",
                            "actual": leaks,
                            "actual_present": True,
                            "actual_type": "array",
                            "passed": len(leaks) == 0,
                            "http_status": http_st,
                            "latency_ms": lat_ms,
                            "error_kind": err_k,
                            "message": leak_msg,
                        }
                    )

                if err_k == "write_not_allowed":
                    case_status = "skipped"
                elif any_failed or raw_status in {"failed", "error"}:
                    case_status = "failed"
                elif any_passed or raw_status == "passed":
                    case_status = "passed"
                else:
                    case_status = "insufficient_evidence"

                exec_records.append(
                    {
                        "target_url_id": tid,
                        "target_url": base_url,
                        "service_key": ft.get("service_key") or "default",
                        "service_name": ft.get("service_name") or "默认服务",
                        "target_label": ft.get("label") or "默认节点",
                        "case_id": case["id"],
                        "case_version": case["version"],
                        "case_name": case["name"],
                        "endpoint_key": ek,
                        "category": case["category"],
                        "status": raw_status,
                        "http_status": http_st,
                        "response_time_ms": lat_ms,
                        "error_kind": err_k,
                        "assertions": enriched_assertions,
                    }
                )

                _record_case_outcome(
                    tid=tid,
                    ek=ek,
                    case=case,
                    round_index=round_index,
                    status=case_status,
                    http_status=http_st,
                    latency_ms=lat_ms,
                    error_kind=err_k,
                    assertions=enriched_assertions,
                    ev_items=ev_records,
                )

            return case_status, exec_records, ev_records

        failed_readonly_followups: list[tuple[dict[str, Any], str, dict[str, Any]]] = []
        commentary: dict[str, Any] | None = None
        url_summaries: list[dict[str, Any]] = []

        try:
            async with asyncio.timeout(wall_time):
                # ===== Round 0: Execute across every frozen target URL =====
                r0_start = time.monotonic()
                await self._append_event(
                    run_id,
                    "round_0",
                    f"第 0 轮：按冻结范围对 {len(frozen_targets)} 个目标 URL 独立执行小T 用例。",
                )
                r0_executions: list[dict[str, Any]] = []
                r0_evidence: list[dict[str, Any]] = []

                for ft in frozen_targets:
                    tid = str(ft["id"])
                    if requests_used >= max_target_requests:
                        stop_reason = "target_budget_exhausted"
                        break
                    for ek in ft.get("endpoint_keys") or []:
                        ep_cases = cases_by_ep.get(ek) or []
                        total_ep = len(ep_cases)
                        done_ep = 0
                        passed_ep = 0
                        if total_ep > 0:
                            self._emit(
                                run_id,
                                {
                                    "type": "endpoint_progress",
                                    "phase": "testing",
                                    "target_url_id": tid,
                                    "endpoint_key": ek,
                                    "status": "testing",
                                    "done_cases": 0,
                                    "total_cases": total_ep,
                                    "passed_cases": 0,
                                },
                            )
                        for case in ep_cases:
                            if requests_used >= max_target_requests:
                                stop_reason = "target_budget_exhausted"
                                break
                            spec = case["request_spec"]
                            method = str(spec.get("method") or "GET").upper()
                            if is_mutating_method(method) and not allow_writes:
                                missing_evidence.append(
                                    {
                                        "target_url_id": tid,
                                        "target_url": ft["base_url"],
                                        "category": case["category"],
                                        "target_key": ek,
                                        "reason": (
                                            f"[{ft['service_name']} · {ft['label']}] "
                                            f"用例「{case['name']}」为写操作（{method}），"
                                            "本次未开启允许写入，已跳过。"
                                        ),
                                    }
                                )
                                _record_case_outcome(
                                    tid=tid,
                                    ek=ek,
                                    case=case,
                                    round_index=0,
                                    status="skipped",
                                    http_status=None,
                                    latency_ms=None,
                                    error_kind="write_not_allowed",
                                    assertions=[],
                                    ev_items=[],
                                )
                                done_ep += 1
                                self._emit(
                                    run_id,
                                    {
                                        "type": "endpoint_progress",
                                        "phase": "testing",
                                        "target_url_id": tid,
                                        "endpoint_key": ek,
                                        "status": "testing" if done_ep < total_ep else "done",
                                        "done_cases": done_ep,
                                        "total_cases": total_ep,
                                        "passed_cases": passed_ep,
                                    },
                                )
                                continue

                            c_status, ex_recs, ev_recs = await _run_one_case_on_target(
                                ft=ft, ek=ek, case=case, round_index=0
                            )
                            done_ep += 1
                            if c_status == "passed":
                                passed_ep += 1
                            self._emit(
                                run_id,
                                {
                                    "type": "endpoint_progress",
                                    "phase": "testing",
                                    "target_url_id": tid,
                                    "endpoint_key": ek,
                                    "status": "testing" if done_ep < total_ep else "done",
                                    "done_cases": done_ep,
                                    "total_cases": total_ep,
                                    "passed_cases": passed_ep,
                                },
                            )
                            r0_executions.extend(ex_recs)
                            r0_evidence.extend(ev_recs)
                            if c_status == "failed" and method == "GET":
                                failed_readonly_followups.append((ft, ek, case))

                persisted_r0 = await self._save_round_and_evidence(
                    run_id,
                    next_round_idx,
                    "initial_frozen",
                    "按冻结多目标 URL、目录版本与生效 Skill 执行首轮小T 用例",
                    f"覆盖 {len(frozen_targets)} 个目标 URL",
                    "completed",
                    {
                        "target_count": len(frozen_targets),
                        "target_urls": [ft["base_url"] for ft in frozen_targets],
                    },
                    r0_executions,
                    r0_evidence,
                    (time.monotonic() - r0_start) * 1000,
                    ctx=ctx,
                )
                all_evidence.extend(persisted_r0)
                next_round_idx += 1

                # ===== Round 1: Follow-up on failed read-only (target_url, endpoint) =====
                if (
                    failed_readonly_followups
                    and max_rounds >= 2
                    and requests_used < max_target_requests
                ):
                    r1_start = time.monotonic()
                    await self._append_event(
                        run_id,
                        "round_1",
                        (
                            f"第 1 轮（小T 补测）：针对首轮失败的 "
                            f"{min(len(failed_readonly_followups), 6)} 项只读接口开展对照复验。"
                        ),
                    )
                    r1_executions: list[dict[str, Any]] = []
                    r1_evidence: list[dict[str, Any]] = []
                    for ft, ek, case in failed_readonly_followups[:6]:
                        if requests_used >= max_target_requests:
                            stop_reason = "target_budget_exhausted"
                            break
                        _, ex_recs, ev_recs = await _run_one_case_on_target(
                            ft=ft, ek=ek, case=case, round_index=1
                        )
                        r1_executions.extend(ex_recs)
                        r1_evidence.extend(ev_recs)

                    persisted_r1 = await self._save_round_and_evidence(
                        run_id,
                        next_round_idx,
                        "agent_followup",
                        "遵循生效 Skill 补测条件：对首轮失败的只读节点用例执行对照复验",
                        "确认节点级失败是否稳定复现并独立保留对应 URL 证据",
                        "completed",
                        {"followup_count": len(r1_executions)},
                        r1_executions,
                        r1_evidence,
                        (time.monotonic() - r1_start) * 1000,
                        ctx=ctx,
                    )
                    all_evidence.extend(persisted_r1)
                    next_round_idx += 1

                url_summaries = _build_url_summaries_list()
                coverage_matrix, verdict, summary_metrics = build_coverage_and_verdict(
                    targets=targets,
                    selected_categories=categories,
                    required_categories=required_categories,
                    evidence_rows=all_evidence,
                    missing_evidence=missing_evidence,
                    max_failed_assertions=int(pass_criteria.get("max_failed_assertions") or 0),
                )
                summary_metrics["url_count"] = len(url_summaries)
                summary_metrics["passed_urls"] = sum(
                    1 for u in url_summaries if u["verdict"] == "passed"
                )
                summary_metrics["failed_urls"] = sum(
                    1 for u in url_summaries if u["verdict"] == "failed"
                )
                summary_metrics["skipped_cases"] = sum(int(u["skipped"]) for u in url_summaries)
                subagent_report = frozen.get("subagent_report")
                if isinstance(subagent_report, dict):
                    summary_metrics["subagent"] = subagent_report
                summary_metrics["result_highlights"] = extract_result_highlights(
                    run_name=str(frozen.get("project_name") or "项目测试"),
                    verdict=verdict,
                    url_summaries=url_summaries,
                    evidence=all_evidence,
                    applied_skills=list(frozen.get("applied_skills") or []),
                    subagent_report=subagent_report if isinstance(subagent_report, dict) else None,
                )

                commentary = await self._build_commentary(
                    agent=agent,
                    verdict=verdict,
                    summary_metrics=summary_metrics,
                    evidence=all_evidence,
                    missing_evidence=missing_evidence,
                    max_model_calls=_parse_max_model_calls(budget_cfg),
                    ctx=ctx,
                )
                if commentary and commentary.get("used_llm"):
                    model_calls_used += 1

        except TimeoutError:
            final_status = "timed_out"
            stop_reason = "wall_time_exhausted"
            url_summaries = _build_url_summaries_list()
            coverage_matrix, verdict, summary_metrics = build_coverage_and_verdict(
                targets=targets,
                selected_categories=categories,
                required_categories=required_categories,
                evidence_rows=all_evidence,
                missing_evidence=missing_evidence,
                max_failed_assertions=int(pass_criteria.get("max_failed_assertions") or 0),
            )
        except asyncio.CancelledError:
            final_status = "cancelled"
            stop_reason = "cancelled_by_user"
            url_summaries = _build_url_summaries_list()
            coverage_matrix, verdict, summary_metrics = build_coverage_and_verdict(
                targets=targets,
                selected_categories=categories,
                required_categories=required_categories,
                evidence_rows=all_evidence,
                missing_evidence=missing_evidence,
                max_failed_assertions=int(pass_criteria.get("max_failed_assertions") or 0),
            )
            with anyio.CancelScope(shield=True):
                await self._finalize_run(
                    run_id,
                    status=final_status,
                    verdict=verdict,
                    stop_reason=stop_reason,
                    coverage_matrix=coverage_matrix,
                    missing_evidence=missing_evidence,
                    summary_metrics=summary_metrics,
                    url_summaries=url_summaries,
                    perf_report=None,
                    compat_report=None,
                    security_report=None,
                    commentary=commentary,
                    budget_usage={
                        "rounds_executed": next_round_idx,
                        "max_rounds": max_rounds,
                        "target_requests_used": requests_used,
                        "max_target_requests": max_target_requests,
                        "model_calls_used": model_calls_used,
                        "max_model_calls": _parse_max_model_calls(budget_cfg),
                    },
                    duration_ms=(time.monotonic() - started_mono) * 1000,
                    ctx=ctx,
                )
            raise
        except Exception:
            logger.exception("Multi-URL acceptance run %s failed unexpectedly", run_id)
            final_status = "error"
            stop_reason = "acceptance_internal_error"
            url_summaries = _build_url_summaries_list()
            coverage_matrix, verdict, summary_metrics = build_coverage_and_verdict(
                targets=targets,
                selected_categories=categories,
                required_categories=required_categories,
                evidence_rows=all_evidence,
                missing_evidence=missing_evidence,
                max_failed_assertions=int(pass_criteria.get("max_failed_assertions") or 0),
            )

        await self._finalize_run(
            run_id,
            status=final_status,
            verdict=verdict,
            stop_reason=stop_reason,
            coverage_matrix=coverage_matrix,
            missing_evidence=missing_evidence,
            summary_metrics=summary_metrics,
            url_summaries=url_summaries,
            perf_report=None,
            compat_report=None,
            security_report=None,
            commentary=commentary,
            budget_usage={
                "rounds_executed": next_round_idx,
                "max_rounds": max_rounds,
                "target_requests_used": requests_used,
                "max_target_requests": max_target_requests,
                "model_calls_used": model_calls_used,
                "max_model_calls": _parse_max_model_calls(budget_cfg),
            },
            duration_ms=(time.monotonic() - started_mono) * 1000,
            ctx=ctx,
        )

    async def _finalize_run(
        self,
        run_id: str,
        *,
        status: str,
        verdict: str,
        stop_reason: str,
        coverage_matrix: list[dict[str, Any]],
        missing_evidence: list[dict[str, Any]],
        summary_metrics: dict[str, Any],
        url_summaries: list[dict[str, Any]] | None = None,
        perf_report: dict[str, Any] | None,
        compat_report: dict[str, Any] | None,
        security_report: dict[str, Any] | None,
        commentary: dict[str, Any] | None,
        budget_usage: dict[str, Any],
        duration_ms: float,
        ctx: Context,
    ) -> None:
        now = utc_now()
        async with self.database.session() as session:
            run = await session.get(AcceptanceRun, run_id)
            if run is None:
                return
            run.status = status
            run.verdict = verdict
            run.stop_reason = stop_reason
            run.coverage_matrix = ctx.clean(coverage_matrix)
            run.missing_evidence = ctx.clean(missing_evidence)
            run.summary_metrics = ctx.clean(summary_metrics)
            if url_summaries is not None:
                run.url_summaries = ctx.clean(url_summaries)
            run.performance_report = ctx.clean(perf_report) if perf_report else None
            run.compatibility_report = ctx.clean(compat_report) if compat_report else None
            run.security_report = ctx.clean(security_report) if security_report else None
            run.commentary = ctx.clean(commentary) if commentary else None
            run.budget_usage = ctx.clean(budget_usage)
            run.duration_ms = round(duration_ms, 2)
            run.ended_at = now
            events = list(run.events or [])
            events.append(
                {
                    "seq": len(events) + 1,
                    "timestamp": now.isoformat(),
                    "stage": "verdict",
                    "message": f"验收结束（{status}），权威裁定：{verdict}。",
                }
            )
            run.events = events
            await session.commit()

        safe_summary_metrics = ctx.clean(summary_metrics)
        safe_url_summaries = ctx.clean(url_summaries) if url_summaries is not None else []
        self._emit(
            run_id,
            {
                "type": "done",
                "run_id": run_id,
                "status": status,
                "verdict": verdict,
                "stop_reason": stop_reason,
                "summary_metrics": safe_summary_metrics,
                "url_summaries": safe_url_summaries,
            },
            done=True,
        )

    async def cancel(self, run_id: str) -> AcceptanceRunDetail:
        """取消运行中的验收任务并保留已完成轮次与部分报告（含尚未进入执行主体的早取消落库）。"""
        task = self.active.get(run_id)
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        # 若任务在进入 _execute_run_body try 块前即被取消，补齐数据库终态防止卡死在 queued/running。
        async with self.database.session() as session:
            row = await session.get(AcceptanceRun, run_id)
            if row is not None and row.status in {"queued", "running"}:
                now = utc_now()
                row.status = "cancelled"
                row.stop_reason = row.stop_reason or "user_cancelled"
                row.ended_at = row.ended_at or now
                await session.commit()
                self._emit(
                    run_id,
                    {
                        "type": "done",
                        "run_id": run_id,
                        "status": "cancelled",
                        "verdict": row.verdict,
                        "stop_reason": row.stop_reason,
                        "summary_metrics": row.summary_metrics or {},
                        "url_summaries": row.url_summaries or [],
                    },
                    done=True,
                )
        return await self.get_run(run_id)

    async def merge_retry_run_into_parent(
        self,
        parent_run_id: str,
        retry_run_id: str,
        *,
        retried_endpoint_keys: list[str] | None = None,
        guidance: str = "",
    ) -> AcceptanceRunDetail | None:
        """将定向复测子运行的结果原地合并回主验收运行并删除临时子运行，避免覆盖未复测接口。"""
        clean_parent_id = str(parent_run_id or "").strip()
        clean_retry_id = str(retry_run_id or "").strip()
        if not clean_parent_id or not clean_retry_id or clean_parent_id == clean_retry_id:
            return None

        async with self.database.session() as session:
            parent_run = await session.get(AcceptanceRun, clean_parent_id)
            retry_run = await session.get(AcceptanceRun, clean_retry_id)
            if (
                parent_run is None
                or retry_run is None
                or parent_run.project_id != retry_run.project_id
            ):
                return None

            parent_summaries: list[dict[str, Any]] = copy.deepcopy(
                list(parent_run.url_summaries or [])
            )
            retry_summaries: list[dict[str, Any]] = copy.deepcopy(
                list(retry_run.url_summaries or [])
            )

            retried_pairs: set[tuple[str, str]] = set()
            all_retried_keys: set[str] = {
                str(k).strip() for k in (retried_endpoint_keys or []) if str(k).strip()
            }

            parent_by_tid: dict[str, dict[str, Any]] = {
                str(u.get("target_url_id") or ""): u for u in parent_summaries
            }

            for retry_u in retry_summaries:
                tid = str(retry_u.get("target_url_id") or "")
                retry_eps_by_key: dict[str, dict[str, Any]] = {}
                for ep in retry_u.get("endpoints") or []:
                    ek = str(ep.get("endpoint_key") or "").strip()
                    if not ek:
                        continue
                    ep_copy = copy.deepcopy(ep)
                    ep_copy["retried"] = True
                    retry_eps_by_key[ek] = ep_copy
                    retried_pairs.add((tid, ek))
                    all_retried_keys.add(ek)

                parent_u = parent_by_tid.get(tid)
                if parent_u is None:
                    merged_u = copy.deepcopy(retry_u)
                    merged_u["endpoints"] = list(retry_eps_by_key.values())
                    parent_summaries.append(merged_u)
                    parent_by_tid[tid] = merged_u
                    parent_u = merged_u
                else:
                    merged_eps: list[dict[str, Any]] = []
                    seen_keys: set[str] = set()
                    for existing_ep in parent_u.get("endpoints") or []:
                        ek = str(existing_ep.get("endpoint_key") or "").strip()
                        if ek in retry_eps_by_key:
                            merged_eps.append(retry_eps_by_key[ek])
                        else:
                            merged_eps.append(existing_ep)
                        if ek:
                            seen_keys.add(ek)
                    for ek, retry_ep in retry_eps_by_key.items():
                        if ek not in seen_keys:
                            merged_eps.append(retry_ep)
                    parent_u["endpoints"] = merged_eps

                eps_out = list(parent_u.get("endpoints") or [])
                p_cnt = sum(int(ep.get("passed") or 0) for ep in eps_out)
                f_cnt = sum(int(ep.get("failed") or 0) for ep in eps_out)
                s_cnt = sum(int(ep.get("skipped") or 0) for ep in eps_out)
                i_cnt = sum(int(ep.get("insufficient_evidence") or 0) for ep in eps_out)
                if f_cnt > 0:
                    u_verdict = "failed"
                elif p_cnt > 0 and i_cnt == 0:
                    u_verdict = "passed"
                else:
                    u_verdict = "insufficient_evidence"
                parent_u["status"] = "completed"
                parent_u["verdict"] = u_verdict
                parent_u["passed"] = p_cnt
                parent_u["failed"] = f_cnt
                parent_u["skipped"] = s_cnt
                parent_u["insufficient_evidence"] = i_cnt
                parent_u["total_cases"] = p_cnt + f_cnt + s_cnt + i_cnt
                parent_u["endpoint_count"] = len(eps_out)

            # Re-parent retry rounds onto parent_run with sequential round_index.
            parent_rounds = list(
                (
                    await session.scalars(
                        select(AcceptanceRound)
                        .where(AcceptanceRound.run_id == clean_parent_id)
                        .order_by(AcceptanceRound.round_index.asc())
                    )
                ).all()
            )
            next_round_idx = max((r.round_index for r in parent_rounds), default=-1) + 1
            child_rounds = list(
                (
                    await session.scalars(
                        select(AcceptanceRound)
                        .where(AcceptanceRound.run_id == clean_retry_id)
                        .order_by(AcceptanceRound.round_index.asc())
                    )
                ).all()
            )
            ep_preview = ", ".join(sorted(all_retried_keys)[:6]) or "指定失败接口"
            guidance_suffix = f"：{guidance.strip()[:200]}" if guidance.strip() else ""
            round_idx_map: dict[int, int] = {}
            for child_round in child_rounds:
                old_idx = child_round.round_index
                round_idx_map[old_idx] = next_round_idx
                child_round.run_id = clean_parent_id
                child_round.round_index = next_round_idx
                child_round.kind = "agent_retry"
                child_round.trigger_reason = f"主 Agent 定向复测（{ep_preview}）{guidance_suffix}"
                next_round_idx += 1

            # Replace stale parent evidence for retried (target_url_id, target_key) pairs,
            # then migrate child evidence before deleting retry_run so CASCADE cannot remove them.
            parent_ev_rows = list(
                (
                    await session.scalars(
                        select(AcceptanceEvidence).where(
                            AcceptanceEvidence.run_id == clean_parent_id
                        )
                    )
                ).all()
            )
            for ev in parent_ev_rows:
                pair = (str(ev.target_url_id or ""), str(ev.target_key or ""))
                if pair in retried_pairs or (
                    ev.target_url_id is None and str(ev.target_key or "") in all_retried_keys
                ):
                    await session.delete(ev)

            child_ev_rows = list(
                (
                    await session.scalars(
                        select(AcceptanceEvidence).where(
                            AcceptanceEvidence.run_id == clean_retry_id
                        )
                    )
                ).all()
            )
            fallback_round_idx = max(0, next_round_idx - 1)
            for ev in child_ev_rows:
                mapped_round = round_idx_map.get(ev.round_index, fallback_round_idx)
                ev.run_id = clean_parent_id
                ev.round_index = mapped_round
                if not str(ev.evidence_key or "").startswith("retry"):
                    ev.evidence_key = f"retry{mapped_round}:{ev.evidence_key}"[:160]

            await session.flush()

            merged_missing = [
                item
                for item in list(parent_run.missing_evidence or [])
                if (
                    str(item.get("target_url_id") or ""),
                    str(item.get("target_key") or ""),
                )
                not in retried_pairs
                and not (
                    not item.get("target_url_id")
                    and str(item.get("target_key") or "") in all_retried_keys
                )
            ]
            merged_missing.extend(list(retry_run.missing_evidence or []))

            all_ev_rows = list(
                (
                    await session.scalars(
                        select(AcceptanceEvidence)
                        .where(AcceptanceEvidence.run_id == clean_parent_id)
                        .order_by(AcceptanceEvidence.round_index.asc(), AcceptanceEvidence.id.asc())
                    )
                ).all()
            )
            all_ev_dicts: list[dict[str, Any]] = [
                {
                    "evidence_key": ev.evidence_key,
                    "target_url_id": ev.target_url_id,
                    "target_url": ev.target_url,
                    "service_key": ev.service_key,
                    "service_name": ev.service_name,
                    "target_label": ev.target_label,
                    "target_type": ev.target_type,
                    "target_key": ev.target_key,
                    "category": ev.category,
                    "case_id": ev.case_id,
                    "case_version": ev.case_version,
                    "case_name": ev.case_name,
                    "round_index": ev.round_index,
                    "kind": ev.kind,
                    "pointer": ev.pointer,
                    "expected": ev.expected,
                    "actual": ev.actual,
                    "passed": ev.passed,
                    "http_status": ev.http_status,
                    "latency_ms": ev.latency_ms,
                    "error_kind": ev.error_kind,
                    "message": ev.message,
                }
                for ev in all_ev_rows
            ]

            targets: list[dict[str, str]] = [
                {
                    "target_type": str(t.get("target_type") or "endpoint"),
                    "target_key": str(t.get("target_key") or ""),
                    "label": str(t.get("label") or t.get("target_key") or ""),
                }
                for t in ((parent_run.frozen_config or {}).get("targets") or [])
                if isinstance(t, dict) and str(t.get("target_key") or "").strip()
            ]
            seen_target_keys: set[str] = {t["target_key"] for t in targets}
            for u in parent_summaries:
                for ep in u.get("endpoints") or []:
                    ek = str(ep.get("endpoint_key") or "").strip()
                    if ek and ek not in seen_target_keys:
                        seen_target_keys.add(ek)
                        targets.append(
                            {
                                "target_type": "endpoint",
                                "target_key": ek,
                                "label": str(ep.get("summary") or ek),
                            }
                        )

            selected_categories = list(parent_run.categories or ["functional"])
            required_categories = list(parent_run.required_categories or ["functional"])
            pass_criteria = (parent_run.frozen_config or {}).get("pass_criteria") or {}
            coverage_matrix, verdict, summary_metrics = build_coverage_and_verdict(
                targets=targets,
                selected_categories=selected_categories,
                required_categories=required_categories,
                evidence_rows=all_ev_dicts,
                missing_evidence=merged_missing,
                max_failed_assertions=int(pass_criteria.get("max_failed_assertions") or 0),
            )
            summary_metrics["url_count"] = len(parent_summaries)
            summary_metrics["passed_urls"] = sum(
                1 for u in parent_summaries if u.get("verdict") == "passed"
            )
            summary_metrics["failed_urls"] = sum(
                1 for u in parent_summaries if u.get("verdict") == "failed"
            )
            summary_metrics["skipped_cases"] = sum(
                int(u.get("skipped") or 0) for u in parent_summaries
            )
            existing_subagent = (
                (parent_run.summary_metrics or {}).get("subagent")
                if isinstance(parent_run.summary_metrics, dict)
                else None
            )
            if isinstance(existing_subagent, dict):
                summary_metrics["subagent"] = existing_subagent
            summary_metrics["result_highlights"] = extract_result_highlights(
                run_name=parent_run.name,
                verdict=verdict,
                url_summaries=parent_summaries,
                evidence=all_ev_dicts,
                applied_skills=list(parent_run.applied_skills or []),
                subagent_report=existing_subagent if isinstance(existing_subagent, dict) else None,
            )

            parent_budget = dict(parent_run.budget_usage or {})
            retry_budget = dict(retry_run.budget_usage or {})
            merged_budget = {
                "rounds_executed": next_round_idx,
                "max_rounds": max(
                    int(parent_budget.get("max_rounds") or 0),
                    int(retry_budget.get("max_rounds") or 0),
                    next_round_idx,
                ),
                "target_requests_used": int(parent_budget.get("target_requests_used") or 0)
                + int(retry_budget.get("target_requests_used") or 0),
                "max_target_requests": max(
                    int(parent_budget.get("max_target_requests") or 0),
                    int(retry_budget.get("max_target_requests") or 0),
                ),
                "model_calls_used": int(parent_budget.get("model_calls_used") or 0)
                + int(retry_budget.get("model_calls_used") or 0),
                "max_model_calls": max(
                    int(parent_budget.get("max_model_calls") or 0),
                    int(retry_budget.get("max_model_calls") or 0),
                ),
            }

            now = utc_now()
            events = list(parent_run.events or [])
            events.append(
                {
                    "seq": len(events) + 1,
                    "timestamp": now.isoformat(),
                    "stage": "agent_retry_merged",
                    "message": (
                        f"已原地合并定向复测结果（{ep_preview}），"
                        f"保留其余未复测接口状态，最新权威裁定：{verdict}。"
                    ),
                }
            )

            parent_run.status = "completed"
            parent_run.verdict = verdict
            parent_run.url_summaries = parent_summaries
            parent_run.coverage_matrix = coverage_matrix
            parent_run.missing_evidence = merged_missing
            parent_run.summary_metrics = summary_metrics
            parent_run.budget_usage = merged_budget
            parent_run.duration_ms = round(
                float(parent_run.duration_ms or 0.0) + float(retry_run.duration_ms or 0.0), 2
            )
            parent_run.ended_at = now
            parent_run.events = events

            await session.delete(retry_run)
            await session.commit()

        self.live.pop(clean_retry_id, None)
        self._terminal_live.pop(clean_retry_id, None)
        return await self.get_run(clean_parent_id)

    async def list_runs(
        self, project_id: str, *, limit: int = 50, offset: int = 0
    ) -> list[AcceptanceRunSummary]:
        """分页列出指定项目的历史验收与多 URL 测试任务摘要。"""
        async with self.database.session() as session:
            project = await ProjectService(session).get_project(project_id)
            rows = (
                await session.scalars(
                    select(AcceptanceRun)
                    .where(AcceptanceRun.project_id == project_id)
                    .order_by(AcceptanceRun.created_at.desc(), AcceptanceRun.id.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
            return [
                AcceptanceRunSummary.model_validate(r).model_copy(
                    update={"project_name": project.name}
                )
                for r in rows
            ]

    async def list_all_runs(
        self, *, limit: int = 80, offset: int = 0, project_id: str | None = None
    ) -> list[AcceptanceRunSummary]:
        """跨项目列出全部保留的验收/多 URL 运行历史（附带项目名称供右侧请求历史栏展示）。"""
        async with self.database.session() as session:
            stmt = (
                select(AcceptanceRun, Project.name)
                .join(Project, Project.id == AcceptanceRun.project_id)
                .order_by(AcceptanceRun.created_at.desc(), AcceptanceRun.id.desc())
                .limit(limit)
                .offset(offset)
            )
            if project_id:
                stmt = stmt.where(AcceptanceRun.project_id == project_id)
            pairs = (await session.execute(stmt)).all()
            return [
                AcceptanceRunSummary.model_validate(run_row).model_copy(
                    update={"project_name": str(proj_name or "")}
                )
                for run_row, proj_name in pairs
            ]

    async def list_active_runs(self) -> list[AcceptanceRunSummary]:
        """列出当前处于排队或运行状态的全部后台验收任务。"""
        async with self.database.session() as session:
            pairs = (
                await session.execute(
                    select(AcceptanceRun, Project.name)
                    .join(Project, Project.id == AcceptanceRun.project_id)
                    .where(AcceptanceRun.status.in_(["queued", "running"]))
                    .order_by(AcceptanceRun.created_at.desc())
                )
            ).all()
            return [
                AcceptanceRunSummary.model_validate(r).model_copy(
                    update={"project_name": str(pname or "")}
                )
                for r, pname in pairs
            ]

    async def get_run(self, run_id: str) -> AcceptanceRunDetail:
        """读取单次验收任务的完整详情、轮次快照与逐条断言证据。"""
        async with self.database.session() as session:
            run = await session.get(AcceptanceRun, run_id)
            if run is None:
                raise not_found("AcceptanceRun")
            proj = await session.get(Project, run.project_id)
            rounds = (
                await session.scalars(
                    select(AcceptanceRound)
                    .where(AcceptanceRound.run_id == run_id)
                    .order_by(AcceptanceRound.round_index.asc())
                )
            ).all()
            evidence = (
                await session.scalars(
                    select(AcceptanceEvidence)
                    .where(AcceptanceEvidence.run_id == run_id)
                    .order_by(
                        AcceptanceEvidence.round_index.asc(),
                        AcceptanceEvidence.created_at.asc(),
                        AcceptanceEvidence.id.asc(),
                    )
                )
            ).all()
            data = AcceptanceRunSummary.model_validate(run).model_dump()
            data["project_name"] = proj.name if proj else ""
            data.update(
                frozen_config=run.frozen_config or {},
                coverage_matrix=run.coverage_matrix or [],
                missing_evidence=run.missing_evidence or [],
                url_summaries=run.url_summaries or [],
                applied_skills=run.applied_skills or [],
                performance_report=run.performance_report,
                compatibility_report=run.compatibility_report,
                security_report=run.security_report,
                commentary=run.commentary,
                budget_usage=run.budget_usage or {},
                events=run.events or [],
                rounds=[
                    {
                        "id": r.id,
                        "run_id": r.run_id,
                        "round_index": r.round_index,
                        "kind": r.kind,
                        "trigger_reason": r.trigger_reason,
                        "target_expectation": r.target_expectation,
                        "status": r.status,
                        "plan_snapshot": r.plan_snapshot or {},
                        "executions": r.executions or [],
                        "diagnosis": r.diagnosis,
                        "adaptation": r.adaptation,
                        "duration_ms": r.duration_ms,
                        "created_at": r.created_at,
                    }
                    for r in rounds
                ],
                evidence=[
                    {
                        "id": e.id,
                        "run_id": e.run_id,
                        "round_index": e.round_index,
                        "evidence_key": e.evidence_key,
                        "target_url_id": e.target_url_id,
                        "target_url": e.target_url or "",
                        "service_key": e.service_key or "",
                        "service_name": e.service_name or "",
                        "target_label": e.target_label or "",
                        "target_type": e.target_type,
                        "target_key": e.target_key,
                        "category": e.category,
                        "case_id": e.case_id,
                        "case_version": e.case_version,
                        "case_name": e.case_name,
                        "assertion_index": e.assertion_index,
                        "kind": e.kind,
                        "pointer": e.pointer,
                        "expected": e.expected,
                        "actual": e.actual,
                        "actual_present": e.actual_present,
                        "actual_type": e.actual_type,
                        "passed": e.passed,
                        "http_status": e.http_status,
                        "latency_ms": e.latency_ms,
                        "error_kind": e.error_kind,
                        "message": e.message,
                        "created_at": e.created_at,
                    }
                    for e in evidence
                ],
            )
            return AcceptanceRunDetail.model_validate(data)

    async def delete_run(self, run_id: str) -> None:
        """删除已结束的验收任务记录（若仍在运行中则拒绝并返回 409）。"""
        if run_id in self.active and not self.active[run_id].done():
            raise ApiError(409, "acceptance_run_active", "请先取消正在运行的验收任务再删除")
        async with self.database.session() as session:
            run = await session.get(AcceptanceRun, run_id)
            if run is None:
                raise not_found("AcceptanceRun")
            await session.delete(run)
            await session.commit()
        self.live.pop(run_id, None)
        self._terminal_live.pop(run_id, None)

    async def observe(self, run_id: str) -> AsyncIterator[str]:
        """以 NDJSON 流式推送验收任务实时进度、轮次与最终裁定，断开观察不取消后台运行。"""
        detail = await self.get_run(run_id)
        if detail.status not in {"queued", "running"}:
            yield (
                json.dumps(
                    {
                        "type": "done",
                        "run_id": run_id,
                        "status": detail.status,
                        "verdict": detail.verdict,
                        "stop_reason": detail.stop_reason,
                        "summary_metrics": detail.summary_metrics,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            return

        state = self.live.get(run_id) or self._terminal_live.get(run_id)
        if state is None:
            latest = await self.get_run(run_id)
            yield (
                json.dumps(
                    {
                        "type": "done",
                        "run_id": run_id,
                        "status": latest.status,
                        "verdict": latest.verdict,
                        "stop_reason": latest.stop_reason,
                        "summary_metrics": latest.summary_metrics,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            return
        cursor = 0
        yield (
            json.dumps(
                {
                    "type": "snapshot",
                    "run_id": run_id,
                    "status": detail.status,
                    "events": detail.events,
                },
                ensure_ascii=False,
            )
            + "\n"
        )
        while True:
            while cursor < len(state.frames):
                frame = state.frames[cursor]
                cursor += 1
                yield json.dumps(frame, ensure_ascii=False) + "\n"
                if frame.get("type") == "done":
                    return
            if state.done:
                return
            event = state.notifier.snapshot()
            try:
                await asyncio.wait_for(event.wait(), timeout=10.0)
            except TimeoutError:
                yield json.dumps({"type": "heartbeat"}, ensure_ascii=False) + "\n"

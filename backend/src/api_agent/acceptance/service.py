"""项目工作台事务服务：版本化用例、业务场景、草稿生成、即时试跑与扩展环境配置管理。

职责：管理 ProjectCase / ProjectScenario / ProjectTestProfile 的版本化持久化与回滚，
提供单接口与多步骤场景的 try-run 试跑能力（严格隔离环境凭据与跨源覆盖），并将历史记录关联至项目。
主要依赖：acceptance.evaluators、acceptance.generators、execution.service、projects.service。
边界：不负责后台长任务队列调度（由 AcceptanceRunManager 承担），严禁在响应或日志中泄露环境密钥。
"""

from __future__ import annotations

import os
import time
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api_agent.acceptance.evaluators import (
    compile_case_to_request,
    detect_internal_error_leak,
    execute_case_batch,
    execute_websocket_case,
)
from api_agent.acceptance.generators import (
    build_deterministic_drafts,
    enrich_drafts_with_agent,
    generate_deterministic_data,
)
from api_agent.acceptance.models import (
    ProjectCase,
    ProjectCaseVersion,
    ProjectScenario,
    ProjectScenarioVersion,
    ProjectTestProfile,
)
from api_agent.acceptance.schemas import (
    CaseApproveRequest,
    DraftGenerateRequest,
    DraftGenerateResponse,
    ProjectCaseCreate,
    ProjectCaseResponse,
    ProjectCaseUpdate,
    ProjectCaseVersionResponse,
    ProjectScenarioCreate,
    ProjectScenarioResponse,
    ProjectScenarioUpdate,
    ProjectScenarioVersionResponse,
    ProjectTestProfileResponse,
    ProjectTestProfileUpdate,
    TryRunRequest,
    TryRunResponse,
)
from api_agent.console.models import ConsoleRequestRecord
from api_agent.execution.models import ExecutionRecord
from api_agent.execution.schemas import local_origin
from api_agent.execution.service import ExecutionService
from api_agent.infrastructure.api import ApiError, conflict, not_found
from api_agent.infrastructure.config import Settings
from api_agent.infrastructure.orm import new_id, utc_now
from api_agent.infrastructure.privacy import Context
from api_agent.projects.catalog_schemas import CatalogEndpoint
from api_agent.projects.catalog_service import ProjectCatalogService
from api_agent.projects.service import ProjectService


class AcceptanceWorkbenchService:
    """项目工作台用例、业务场景、草稿生成、即时试跑与扩展环境配置管理服务。"""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def _require_project(self, project_id: str):
        return await ProjectService(self.session).get_project(project_id)

    # ---------- Project Cases (append-only version snapshots) ----------

    async def list_cases(
        self,
        project_id: str,
        *,
        endpoint_key: str | None = None,
        category: str | None = None,
        approval_status: str | None = None,
    ) -> list[ProjectCaseResponse]:
        """按项目及可选接口/类别/审核状态过滤列出用例。"""
        await self._require_project(project_id)
        stmt = select(ProjectCase).where(ProjectCase.project_id == project_id)
        if endpoint_key:
            stmt = stmt.where(ProjectCase.endpoint_key == endpoint_key)
        if category:
            stmt = stmt.where(ProjectCase.category == category)
        if approval_status:
            stmt = stmt.where(ProjectCase.approval_status == approval_status)
        rows = (
            await self.session.scalars(stmt.order_by(ProjectCase.updated_at.desc(), ProjectCase.id))
        ).all()
        return [ProjectCaseResponse.model_validate(row) for row in rows]

    async def create_case(self, project_id: str, data: ProjectCaseCreate) -> ProjectCaseResponse:
        """创建用例并同步写入 v1 不可变历史快照。"""
        await self._require_project(project_id)
        spec_json = data.request_spec.model_dump(mode="json")
        now = utc_now()
        case = ProjectCase(
            id=new_id(),
            project_id=project_id,
            catalog_version_id=data.catalog_version_id,
            endpoint_key=data.endpoint_key,
            name=data.name,
            description=data.description,
            category=data.category,
            approval_status=data.approval_status,
            basis=data.basis,
            rationale=data.rationale,
            source_quote=data.source_quote,
            version=1,
            needs_review=False,
            review_reason="",
            request_spec=spec_json,
            tags=list(dict.fromkeys(data.tags)),
            created_at=now,
            updated_at=now,
        )
        ver = ProjectCaseVersion(
            id=new_id(),
            case_id=case.id,
            version=1,
            name=case.name,
            category=case.category,
            approval_status=case.approval_status,
            basis=case.basis,
            rationale=case.rationale,
            request_spec=spec_json,
            created_at=now,
        )
        self.session.add_all([case, ver])
        await self.session.commit()
        await self.session.refresh(case)
        return ProjectCaseResponse.model_validate(case)

    async def update_case(
        self, project_id: str, case_id: str, data: ProjectCaseUpdate
    ) -> ProjectCaseResponse:
        """修改用例并追加新版本号快照，保证历史验收结果仍可按原版本回看。"""
        case = await self.session.get(ProjectCase, case_id)
        if case is None or case.project_id != project_id:
            raise not_found("ProjectCase")

        if data.name is not None:
            case.name = data.name
        if data.description is not None:
            case.description = data.description
        if data.category is not None:
            case.category = data.category
        if data.approval_status is not None:
            case.approval_status = data.approval_status
        if data.rationale is not None:
            case.rationale = data.rationale
        if data.needs_review is not None:
            case.needs_review = data.needs_review
        if data.review_reason is not None:
            case.review_reason = data.review_reason
        if data.request_spec is not None:
            case.request_spec = data.request_spec.model_dump(mode="json")
        if data.tags is not None:
            case.tags = list(dict.fromkeys(data.tags))

        case.version += 1
        now = utc_now()
        case.updated_at = now
        ver = ProjectCaseVersion(
            id=new_id(),
            case_id=case.id,
            version=case.version,
            name=case.name,
            category=case.category,
            approval_status=case.approval_status,
            basis=case.basis,
            rationale=case.rationale,
            request_spec=dict(case.request_spec),
            created_at=now,
        )
        self.session.add(ver)
        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            raise conflict(
                "case_version_conflict", "用例同时被其他请求更新，请刷新后重试"
            ) from None
        await self.session.refresh(case)
        return ProjectCaseResponse.model_validate(case)

    async def approve_case(
        self, project_id: str, case_id: str, data: CaseApproveRequest
    ) -> ProjectCaseResponse:
        """批准草稿或确认受变更影响的用例复核完成。"""
        return await self.update_case(
            project_id,
            case_id,
            ProjectCaseUpdate(
                approval_status=data.approval_status,
                needs_review=False if data.clear_needs_review else None,
                review_reason="" if data.clear_needs_review else None,
            ),
        )

    async def delete_case(self, project_id: str, case_id: str) -> None:
        """删除项目下指定测试用例及其版本快照。"""
        case = await self.session.get(ProjectCase, case_id)
        if case is None or case.project_id != project_id:
            raise not_found("ProjectCase")
        await self.session.delete(case)
        await self.session.commit()

    async def delete_cases_batch(
        self,
        project_id: str,
        *,
        endpoint_keys: list[str] | None = None,
    ) -> int:
        """批量删除项目下全部或指定接口键集合对应的测试用例（清空目标 URL 联动清理）。"""
        await self._require_project(project_id)
        stmt = select(ProjectCase).where(ProjectCase.project_id == project_id)
        if endpoint_keys is not None:
            cleaned = [str(k).strip() for k in endpoint_keys if str(k).strip()]
            if not cleaned:
                return 0
            stmt = stmt.where(ProjectCase.endpoint_key.in_(cleaned))
        rows = list((await self.session.scalars(stmt)).all())
        for row in rows:
            await self.session.delete(row)
        await self.session.commit()
        return len(rows)

    async def list_case_versions(
        self, project_id: str, case_id: str
    ) -> list[ProjectCaseVersionResponse]:
        """按版本号降序列出单条测试用例的历史修订记录。"""
        case = await self.session.get(ProjectCase, case_id)
        if case is None or case.project_id != project_id:
            raise not_found("ProjectCase")
        rows = (
            await self.session.scalars(
                select(ProjectCaseVersion)
                .where(ProjectCaseVersion.case_id == case_id)
                .order_by(ProjectCaseVersion.version.desc())
            )
        ).all()
        return [ProjectCaseVersionResponse.model_validate(r) for r in rows]

    # ---------- Project Scenarios ----------

    async def list_scenarios(self, project_id: str) -> list[ProjectScenarioResponse]:
        """列出项目下保存的全部多步骤业务场景。"""
        await self._require_project(project_id)
        rows = (
            await self.session.scalars(
                select(ProjectScenario)
                .where(ProjectScenario.project_id == project_id)
                .order_by(ProjectScenario.updated_at.desc(), ProjectScenario.id)
            )
        ).all()
        return [ProjectScenarioResponse.model_validate(row) for row in rows]

    async def create_scenario(
        self, project_id: str, data: ProjectScenarioCreate
    ) -> ProjectScenarioResponse:
        """创建新的多步骤业务场景并写入初始 v1 版本快照。"""
        await self._require_project(project_id)
        steps_json = [step.model_dump(mode="json") for step in data.steps]
        now = utc_now()
        sc = ProjectScenario(
            id=new_id(),
            project_id=project_id,
            catalog_version_id=data.catalog_version_id,
            name=data.name,
            description=data.description,
            categories=list(dict.fromkeys(data.categories)),
            version=1,
            needs_review=False,
            review_reason="",
            variables=dict(data.variables),
            steps=steps_json,
            created_at=now,
            updated_at=now,
        )
        ver = ProjectScenarioVersion(
            id=new_id(),
            scenario_id=sc.id,
            version=1,
            name=sc.name,
            categories=list(sc.categories),
            variables=dict(sc.variables),
            steps=steps_json,
            created_at=now,
        )
        self.session.add_all([sc, ver])
        await self.session.commit()
        await self.session.refresh(sc)
        return ProjectScenarioResponse.model_validate(sc)

    async def update_scenario(
        self, project_id: str, scenario_id: str, data: ProjectScenarioUpdate
    ) -> ProjectScenarioResponse:
        """更新业务场景定义并递增版本号落盘历史快照。"""
        sc = await self.session.get(ProjectScenario, scenario_id)
        if sc is None or sc.project_id != project_id:
            raise not_found("ProjectScenario")
        if data.name is not None:
            sc.name = data.name
        if data.description is not None:
            sc.description = data.description
        if data.categories is not None:
            sc.categories = list(dict.fromkeys(data.categories))
        if data.needs_review is not None:
            sc.needs_review = data.needs_review
        if data.review_reason is not None:
            sc.review_reason = data.review_reason
        if data.variables is not None:
            sc.variables = dict(data.variables)
        if data.steps is not None:
            sc.steps = [step.model_dump(mode="json") for step in data.steps]
        sc.version += 1
        now = utc_now()
        sc.updated_at = now
        ver = ProjectScenarioVersion(
            id=new_id(),
            scenario_id=sc.id,
            version=sc.version,
            name=sc.name,
            categories=list(sc.categories),
            variables=dict(sc.variables),
            steps=list(sc.steps),
            created_at=now,
        )
        self.session.add(ver)
        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            raise conflict(
                "scenario_version_conflict", "业务场景同时被其他请求更新，请刷新后重试"
            ) from None
        await self.session.refresh(sc)
        return ProjectScenarioResponse.model_validate(sc)

    async def delete_scenario(self, project_id: str, scenario_id: str) -> None:
        """删除项目下指定业务场景及其版本历史。"""
        sc = await self.session.get(ProjectScenario, scenario_id)
        if sc is None or sc.project_id != project_id:
            raise not_found("ProjectScenario")
        await self.session.delete(sc)
        await self.session.commit()

    async def list_scenario_versions(
        self, project_id: str, scenario_id: str
    ) -> list[ProjectScenarioVersionResponse]:
        """按版本号降序列出单个业务场景的历史修订快照。"""
        sc = await self.session.get(ProjectScenario, scenario_id)
        if sc is None or sc.project_id != project_id:
            raise not_found("ProjectScenario")
        rows = (
            await self.session.scalars(
                select(ProjectScenarioVersion)
                .where(ProjectScenarioVersion.scenario_id == scenario_id)
                .order_by(ProjectScenarioVersion.version.desc())
            )
        ).all()
        return [ProjectScenarioVersionResponse.model_validate(r) for r in rows]

    # ---------- Draft & Test Data Generation ----------

    async def generate_drafts(
        self,
        project_id: str,
        payload: DraftGenerateRequest,
        *,
        agent: Any = None,
    ) -> DraftGenerateResponse:
        """先按契约生成确定性样例与边界用例，再按需调用 Agent 补充业务草稿。"""
        catalog = await ProjectCatalogService(self.session).get_catalog(
            project_id, payload.catalog_version
        )
        ep_map: dict[str, CatalogEndpoint] = {ep.key: ep for ep in catalog.endpoints}
        selected_eps = [ep_map[k] for k in payload.endpoint_keys if k in ep_map]
        if not selected_eps:
            raise ApiError(400, "endpoint_not_in_catalog", "所选接口不在当前接口目录版本中")

        data_samples: dict[str, dict[str, Any]] = {}
        warnings: list[str] = []
        draft_dicts: list[dict[str, Any]] = []
        used_agent = False

        # Release SQLite read tx before optional LLM calls
        await self.session.rollback()

        for ep in selected_eps:
            data_samples[ep.key] = generate_deterministic_data(ep)
            draft_dicts.extend(build_deterministic_drafts(ep, payload.categories))
            if (
                payload.use_agent
                and agent is not None
                and getattr(agent, "client", None) is not None
            ):
                agent_items, agent_notes = await enrich_drafts_with_agent(
                    ep, payload.categories, agent
                )
                if agent_items:
                    used_agent = True
                    draft_dicts.extend(agent_items)
                warnings.extend(agent_notes)
            elif payload.use_agent and (agent is None or getattr(agent, "client", None) is None):
                warnings.append("大模型未配置，已使用契约确定性生成器产出测试数据与用例草稿。")

        saved_drafts: list[ProjectCaseResponse] = []
        now = utc_now()
        for item in draft_dicts:
            if payload.save_as_drafts:
                case = ProjectCase(
                    id=new_id(),
                    project_id=project_id,
                    catalog_version_id=catalog.id,
                    endpoint_key=item["endpoint_key"],
                    name=item["name"][:160],
                    description=item["description"],
                    category=item["category"],
                    approval_status="draft",
                    basis=item["basis"],
                    rationale=item["rationale"],
                    version=1,
                    needs_review=item["basis"] == "inferred",
                    review_reason="业务预期为推断生成，请人工核对断言后批准"
                    if item["basis"] == "inferred"
                    else "",
                    request_spec=item["request_spec"],
                    tags=item["tags"],
                    created_at=now,
                    updated_at=now,
                )
                ver = ProjectCaseVersion(
                    id=new_id(),
                    case_id=case.id,
                    version=1,
                    name=case.name,
                    category=case.category,
                    approval_status="draft",
                    basis=case.basis,
                    rationale=case.rationale,
                    request_spec=dict(case.request_spec),
                    created_at=now,
                )
                self.session.add_all([case, ver])
                saved_drafts.append(ProjectCaseResponse.model_validate(case))
            else:
                saved_drafts.append(
                    ProjectCaseResponse(
                        id=new_id(),
                        project_id=project_id,
                        catalog_version_id=catalog.id,
                        endpoint_key=item["endpoint_key"],
                        name=item["name"][:160],
                        description=item["description"],
                        category=item["category"],
                        approval_status="draft",
                        basis=item["basis"],
                        rationale=item["rationale"],
                        source_quote=None,
                        version=1,
                        needs_review=item["basis"] == "inferred",
                        review_reason="",
                        request_spec=item["request_spec"],
                        tags=item["tags"],
                        created_at=now,
                        updated_at=now,
                    )
                )

        if payload.save_as_drafts:
            await self.session.commit()

        return DraftGenerateResponse(
            used_agent=used_agent,
            warnings=list(dict.fromkeys(warnings)),
            data_samples=data_samples,
            drafts=saved_drafts,
        )

    # ---------- Interactive Try-Run ----------

    async def try_run(
        self,
        project_id: str,
        payload: TryRunRequest,
        *,
        settings: Settings,
        streams: Any = None,
    ) -> TryRunResponse:
        """在选定运行环境下即时试跑单接口或业务场景，返回脱敏响应、断言与变量提取结果。"""
        await self._require_project(project_id)
        origin = payload.origin_override
        allowed_methods = ["GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"]
        path_templates: list[str] = []
        auth_ref: dict[str, Any] | None = None

        env_origin: str | None = None
        if payload.environment_id:
            env = await ProjectService(self.session).get_environment(payload.environment_id)
            if env.project_id != project_id:
                raise not_found("Environment")
            env_origin = local_origin(env.config.origin)
            origin = origin or env.config.origin
            allowed_methods = list(env.config.allowed_methods)
            path_templates = list(env.config.path_templates)
            auth_ref = env.config.auth_ref.model_dump(mode="json") if env.config.auth_ref else None

        if not origin:
            raise ApiError(400, "environment_origin_required", "请先选择运行环境或填写目标服务基址")
        try:
            origin = local_origin(origin)
        except ValueError as err:
            raise ApiError(400, "invalid_origin", str(err)) from None

        # 防止跨源凭据泄露：origin_override 与环境基址不同时剥离环境变量鉴权引用。
        if env_origin is not None and origin != env_origin:
            auth_ref = None

        requests = []
        ws_spec_dict: dict[str, Any] | None = None
        initial_vars = dict(payload.variables)
        if payload.mode == "endpoint" and payload.request_spec is not None:
            spec_dict = payload.request_spec.model_dump(mode="json")
            if spec_dict.get("auth_mode") == "none":
                auth_ref = None
            if (
                str(spec_dict.get("method") or "").upper() == "WEBSOCKET"
                or str(spec_dict.get("protocol") or "").lower() == "websocket"
            ):
                ws_spec_dict = spec_dict
            else:
                requests.append(compile_case_to_request("try-run-1", spec_dict))
        else:
            steps = []
            if payload.scenario_steps:
                steps = [s.model_dump(mode="json") for s in payload.scenario_steps]
            elif payload.scenario_id:
                sc = await self.session.get(ProjectScenario, payload.scenario_id)
                if sc is None or sc.project_id != project_id:
                    raise not_found("ProjectScenario")
                steps = list(sc.steps or [])
                initial_vars = {**(sc.variables or {}), **initial_vars}
            if not steps:
                raise ApiError(400, "empty_scenario", "场景至少需要 1 个可执行步骤")
            for idx, step in enumerate(steps):
                step_id = str(step.get("step_id") or f"step-{idx + 1}")
                requests.append(compile_case_to_request(step_id, step["request_spec"]))

        # Release SQLite read lock before target HTTP/WebSocket traffic
        await self.session.rollback()

        started = time.monotonic()
        if ws_spec_dict is not None:
            if streams is None:
                raise ApiError(503, "streams_unavailable", "长连接执行器当前不可用")
            result = await execute_websocket_case(
                streams=streams,
                settings=settings,
                origin=origin,
                spec=ws_spec_dict,
                auth_ref=auth_ref,
                category="functional",
            )
        else:
            execution_service = ExecutionService(settings)
            result = await execute_case_batch(
                execution_service=execution_service,
                origin=origin,
                allowed_methods=allowed_methods,
                path_templates=path_templates,
                auth_ref=auth_ref,
                variables=initial_vars,
                requests=requests,
                engine=payload.engine,
                timeout_ms=payload.timeout_ms,
                strict_scope=bool(payload.environment_id),
            )
        elapsed = round((time.monotonic() - started) * 1000, 2)

        # Scan response bodies for stacktrace leaks and scrub any env secrets
        secret_pool = [
            os.environ.get(name, "")
            for name in settings.target_auth_env_vars
            if os.environ.get(name)
        ]
        ctx = Context(secret_pool)
        leaks: list[str] = []
        executions = result.get("executions") or []
        for ex in executions:
            resp = ex.get("response")
            if isinstance(resp, dict) and resp.get("body"):
                leaks.extend(detect_internal_error_leak(resp["body"]))
                resp["body"] = ctx.text(resp["body"])
        return TryRunResponse(
            mode=payload.mode,
            status=str(result.get("status") or "error"),
            origin=origin,
            engine=payload.engine,
            duration_ms=float(result.get("duration_ms") or elapsed),
            executions=ctx.clean(executions),
            stacktrace_leaks=list(dict.fromkeys(leaks)),
            error_kind=result.get("error_kind"),
        )

    # ---------- Extended Test Profiles ----------

    async def get_profile(
        self, project_id: str, environment_id: str | None = None
    ) -> ProjectTestProfileResponse:
        """读取项目或指定运行环境的扩展验收配置（鉴权矩阵、只读校验、故障替身、性能与安全规则）。"""
        await self._require_project(project_id)
        stmt = select(ProjectTestProfile).where(ProjectTestProfile.project_id == project_id)
        if environment_id:
            stmt = stmt.where(ProjectTestProfile.environment_id == environment_id)
        else:
            stmt = stmt.where(ProjectTestProfile.environment_id.is_(None))
        row = await self.session.scalar(stmt)
        if row is None:
            return ProjectTestProfileResponse(
                project_id=project_id,
                environment_id=environment_id,
            )
        return ProjectTestProfileResponse.model_validate(row)

    async def upsert_profile(
        self, project_id: str, data: ProjectTestProfileUpdate
    ) -> ProjectTestProfileResponse:
        """创建或覆盖保存项目/运行环境的扩展验收配置。"""
        await self._require_project(project_id)
        if data.environment_id:
            env = await ProjectService(self.session).get_environment(data.environment_id)
            if env.project_id != project_id:
                raise not_found("Environment")
        stmt = select(ProjectTestProfile).where(ProjectTestProfile.project_id == project_id)
        if data.environment_id:
            stmt = stmt.where(ProjectTestProfile.environment_id == data.environment_id)
        else:
            stmt = stmt.where(ProjectTestProfile.environment_id.is_(None))
        row = await self.session.scalar(stmt)
        now = utc_now()
        if row is None:
            row = ProjectTestProfile(
                id=new_id(),
                project_id=project_id,
                environment_id=data.environment_id,
                auth_matrix=[item.model_dump(mode="json") for item in data.auth_matrix],
                db_validators=[item.model_dump(mode="json") for item in data.db_validators],
                fault_stubs=[item.model_dump(mode="json") for item in data.fault_stubs],
                perf_config=data.perf_config.model_dump(mode="json"),
                security_rules=data.security_rules.model_dump(mode="json"),
                created_at=now,
                updated_at=now,
            )
            self.session.add(row)
        else:
            row.auth_matrix = [item.model_dump(mode="json") for item in data.auth_matrix]
            row.db_validators = [item.model_dump(mode="json") for item in data.db_validators]
            row.fault_stubs = [item.model_dump(mode="json") for item in data.fault_stubs]
            row.perf_config = data.perf_config.model_dump(mode="json")
            row.security_rules = data.security_rules.model_dump(mode="json")
            row.updated_at = now
        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            raise conflict("profile_conflict", "扩展验收配置保存冲突，请重试") from None
        await self.session.refresh(row)
        return ProjectTestProfileResponse.model_validate(row)

    # ---------- Legacy History Linking ----------

    async def migrate_legacy_records(self, project_id: str) -> dict[str, int]:
        """将可按环境 origin 归属的旧控制台/计划执行记录关联到本项目，不改写原始证据。"""
        await self._require_project(project_id)
        envs, _total = await ProjectService(self.session).list_environments(project_id, 50, 0)
        origins = {env.config.origin.rstrip("/").lower() for env in envs}
        if not origins:
            return {"linked_console_requests": 0, "linked_executions": 0}

        console_rows = (
            await self.session.scalars(
                select(ConsoleRequestRecord).where(ConsoleRequestRecord.project_id.is_(None))
            )
        ).all()
        linked_console = 0
        for rec in console_rows:
            parsed = urlsplit(rec.url or "")
            rec_origin = (
                f"{parsed.scheme}://{parsed.netloc}".lower()
                if parsed.scheme and parsed.netloc
                else ""
            )
            if rec_origin and rec_origin in origins:
                rec.project_id = project_id
                linked_console += 1

        exec_rows = (
            await self.session.scalars(
                select(ExecutionRecord).where(ExecutionRecord.project_id.is_(None))
            )
        ).all()
        linked_exec = 0
        for rec in exec_rows:
            plan_origin = (
                str((rec.plan or {}).get("origin") or "").rstrip("/").lower()
                if isinstance(rec.plan, dict)
                else ""
            )
            if plan_origin and plan_origin in origins:
                rec.project_id = project_id
                linked_exec += 1

        if linked_console or linked_exec:
            await self.session.commit()
        return {
            "linked_console_requests": linked_console,
            "linked_executions": linked_exec,
        }

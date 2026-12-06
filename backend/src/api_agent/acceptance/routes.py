"""项目工作台验收与测试管理 FastAPI 路由层。

职责：提供用例/场景/草稿/即时试跑、多 URL 验收任务启动与 NDJSON 实时流订阅、覆盖矩阵证据筛选，
以及系统与项目级测试 Skill 的 CRUD 与绑定接口。
主要依赖：AcceptanceWorkbenchService、AcceptanceRunManager、TestSkillService。
边界：流式订阅接口先校验任务存在再下发响应头；仅负责入参校验与委托，不编写执行引擎逻辑。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession

from api_agent.acceptance.report import render_acceptance_markdown
from api_agent.acceptance.schemas import (
    ALL_TEST_CATEGORIES,
    TEST_CATEGORY_META,
    AcceptanceEvidenceResponse,
    AcceptanceRerunRequest,
    AcceptanceRunCreate,
    AcceptanceRunDetail,
    AcceptanceRunSummary,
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
from api_agent.acceptance.service import AcceptanceWorkbenchService
from api_agent.acceptance.skills import (
    ProjectSkillBindingUpdate,
    ProjectSkillsOverview,
    SkillScope,
    TestSkillCreate,
    TestSkillResponse,
    TestSkillService,
    TestSkillUpdate,
)
from api_agent.agent.routes import agent_for, generation_agent_for
from api_agent.infrastructure.api import ApiError
from api_agent.infrastructure.database import session_for
from api_agent.infrastructure.live import ndjson_response

router = APIRouter(prefix="/api", tags=["project acceptance"])
Session = Annotated[AsyncSession, Depends(session_for)]


async def _optional_agent(request: Request, session: AsyncSession, *, for_generation: bool = False):
    try:
        if for_generation:
            return await generation_agent_for(request, session)
        return await agent_for(request, session)
    except ApiError as error:
        if error.code != "model_not_configured":
            raise
        return None


@router.get("/acceptance/categories")
async def list_test_categories():
    """返回系统支持的十类验收测试元数据与通过证据说明。"""
    return {
        "items": [
            {
                "id": cat,
                "label": TEST_CATEGORY_META[cat]["label"],
                "evidence": TEST_CATEGORY_META[cat]["evidence"],
            }
            for cat in ALL_TEST_CATEGORIES
        ]
    }


# ---------- Cases ----------


@router.get("/projects/{project_id}/cases", response_model=list[ProjectCaseResponse])
async def list_project_cases(
    project_id: str,
    session: Session,
    endpoint_key: str | None = Query(None),
    category: str | None = Query(None),
    approval_status: str | None = Query(None),
):
    """列出项目下已保存的用例与待审核草稿。"""
    return await AcceptanceWorkbenchService(session).list_cases(
        project_id,
        endpoint_key=endpoint_key,
        category=category,
        approval_status=approval_status,
    )


@router.post("/projects/{project_id}/cases", response_model=ProjectCaseResponse, status_code=201)
async def create_project_case(project_id: str, data: ProjectCaseCreate, session: Session):
    """新建项目用例（自动记录 v1 不可变快照）。"""
    return await AcceptanceWorkbenchService(session).create_case(project_id, data)


@router.put("/projects/{project_id}/cases/{case_id}", response_model=ProjectCaseResponse)
async def update_project_case(
    project_id: str, case_id: str, data: ProjectCaseUpdate, session: Session
):
    """编辑用例并追加新版本快照，不改变旧验收报告所引用的历史版本。"""
    return await AcceptanceWorkbenchService(session).update_case(project_id, case_id, data)


@router.post("/projects/{project_id}/cases/{case_id}/approve", response_model=ProjectCaseResponse)
async def approve_project_case(
    project_id: str, case_id: str, data: CaseApproveRequest, session: Session
):
    """审核批准用例草稿或标记复核完成。"""
    return await AcceptanceWorkbenchService(session).approve_case(project_id, case_id, data)


@router.delete("/projects/{project_id}/cases/{case_id}", status_code=204)
async def delete_project_case(project_id: str, case_id: str, session: Session):
    """删除用例。"""
    await AcceptanceWorkbenchService(session).delete_case(project_id, case_id)


@router.delete("/projects/{project_id}/cases")
async def delete_project_cases_batch(
    project_id: str,
    session: Session,
    endpoint_key: Annotated[list[str] | None, Query()] = None,
):
    """按接口键列表（或整项目）批量删除已生成测试用例，供清空已选 URL/接口联动调用。"""
    deleted = await AcceptanceWorkbenchService(session).delete_cases_batch(
        project_id, endpoint_keys=endpoint_key
    )
    return {"deleted": deleted}


@router.get(
    "/projects/{project_id}/cases/{case_id}/versions",
    response_model=list[ProjectCaseVersionResponse],
)
async def list_project_case_versions(project_id: str, case_id: str, session: Session):
    """查看用例的不可变历史修订版本。"""
    return await AcceptanceWorkbenchService(session).list_case_versions(project_id, case_id)


# ---------- Scenarios ----------


@router.get("/projects/{project_id}/scenarios", response_model=list[ProjectScenarioResponse])
async def list_project_scenarios(project_id: str, session: Session):
    """列出项目下的多步骤业务场景。"""
    return await AcceptanceWorkbenchService(session).list_scenarios(project_id)


@router.post(
    "/projects/{project_id}/scenarios", response_model=ProjectScenarioResponse, status_code=201
)
async def create_project_scenario(project_id: str, data: ProjectScenarioCreate, session: Session):
    """新建业务场景及 v1 快照。"""
    return await AcceptanceWorkbenchService(session).create_scenario(project_id, data)


@router.put(
    "/projects/{project_id}/scenarios/{scenario_id}", response_model=ProjectScenarioResponse
)
async def update_project_scenario(
    project_id: str, scenario_id: str, data: ProjectScenarioUpdate, session: Session
):
    """更新业务场景步骤与变量链并追加新版本快照。"""
    return await AcceptanceWorkbenchService(session).update_scenario(project_id, scenario_id, data)


@router.delete("/projects/{project_id}/scenarios/{scenario_id}", status_code=204)
async def delete_project_scenario(project_id: str, scenario_id: str, session: Session):
    """删除业务场景。"""
    await AcceptanceWorkbenchService(session).delete_scenario(project_id, scenario_id)


@router.get(
    "/projects/{project_id}/scenarios/{scenario_id}/versions",
    response_model=list[ProjectScenarioVersionResponse],
)
async def list_project_scenario_versions(project_id: str, scenario_id: str, session: Session):
    """查看业务场景的历史版本快照。"""
    return await AcceptanceWorkbenchService(session).list_scenario_versions(project_id, scenario_id)


# ---------- Draft Generation & Interactive Try-Run ----------


@router.post("/projects/{project_id}/drafts/generate", response_model=DraftGenerateResponse)
async def generate_project_drafts(
    project_id: str, payload: DraftGenerateRequest, request: Request, session: Session
):
    """按契约生成确定性测试数据与用例草稿，并可选调用 Agent 补充业务数据与断言。"""
    agent = (
        await _optional_agent(request, session, for_generation=True) if payload.use_agent else None
    )
    return await AcceptanceWorkbenchService(session).generate_drafts(
        project_id, payload, agent=agent
    )


@router.post("/projects/{project_id}/try-run", response_model=TryRunResponse)
async def project_try_run(
    project_id: str, payload: TryRunRequest, request: Request, session: Session
):
    """在项目工作台内试跑单个接口或完整业务场景。"""
    return await AcceptanceWorkbenchService(session).try_run(
        project_id,
        payload,
        settings=request.app.state.settings,
        streams=getattr(request.app.state, "streams", None),
    )


# ---------- Extended Test Profiles & Legacy Record Linking ----------


@router.get("/projects/{project_id}/profiles", response_model=ProjectTestProfileResponse)
async def get_project_test_profile(
    project_id: str, session: Session, environment_id: str | None = Query(None)
):
    """获取项目在指定环境下的扩展测试配置（鉴权矩阵、只读库验证器、依赖替身、性能与安全）。"""
    return await AcceptanceWorkbenchService(session).get_profile(project_id, environment_id)


@router.put("/projects/{project_id}/profiles", response_model=ProjectTestProfileResponse)
async def upsert_project_test_profile(
    project_id: str, data: ProjectTestProfileUpdate, session: Session
):
    """保存或更新项目在指定环境下的扩展测试配置。"""
    return await AcceptanceWorkbenchService(session).upsert_profile(project_id, data)


@router.post("/projects/{project_id}/migrate-legacy-records")
async def migrate_legacy_project_records(project_id: str, session: Session):
    """按运行环境 origin 将历史控制台/计划执行记录归属到当前项目。"""
    return await AcceptanceWorkbenchService(session).migrate_legacy_records(project_id)


# ---------- Acceptance Runs & Reports ----------


@router.post(
    "/projects/{project_id}/acceptance-runs",
    response_model=AcceptanceRunSummary,
    status_code=202,
)
async def start_acceptance_run(
    project_id: str, payload: AcceptanceRunCreate, request: Request, session: Session
):
    """冻结配置并启动后台自动化多轮验收任务。"""
    agent = await _optional_agent(request, session)
    await session.rollback()
    return await request.app.state.acceptance_runs.start(project_id, payload, agent=agent)


@router.get("/projects/{project_id}/acceptance-runs", response_model=list[AcceptanceRunSummary])
async def list_project_acceptance_runs(
    project_id: str,
    request: Request,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """列出项目的全部历史验收任务与裁定结论。"""
    return await request.app.state.acceptance_runs.list_runs(project_id, limit=limit, offset=offset)


@router.get("/acceptance-runs", response_model=list[AcceptanceRunSummary])
async def list_all_acceptance_runs(
    request: Request,
    project_id: str | None = Query(None),
    limit: int = Query(80, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """列出全部项目的历史验收与多 URL 测试任务（保留跨项目历史供侧栏回看）。"""
    return await request.app.state.acceptance_runs.list_all_runs(
        limit=limit, offset=offset, project_id=project_id
    )


@router.get("/acceptance-runs/active", response_model=list[AcceptanceRunSummary])
async def list_active_acceptance_runs(request: Request):
    """列出当前所有运行中/排队中的验收任务，供切页恢复实时查看。"""
    return await request.app.state.acceptance_runs.list_active_runs()


@router.get("/acceptance-runs/{run_id}", response_model=AcceptanceRunDetail)
async def get_acceptance_run(run_id: str, request: Request):
    """读取完整验收报告（覆盖矩阵、逐 URL 汇总、生效 Skill、轮次轨迹与证据明细）。"""
    return await request.app.state.acceptance_runs.get_run(run_id)


@router.get("/acceptance-runs/{run_id}/live")
async def live_acceptance_run(run_id: str, request: Request):
    """以 NDJSON 实时流式订阅验收任务执行进度与裁定结果（先校验任务存在确保 404 语义正确）。"""
    await request.app.state.acceptance_runs.get_run(run_id)
    return ndjson_response(request.app.state.acceptance_runs.observe(run_id))


@router.get("/acceptance-runs/{run_id}/evidence", response_model=list[AcceptanceEvidenceResponse])
async def filter_acceptance_evidence(
    run_id: str,
    request: Request,
    category: str | None = Query(None),
    target_key: str | None = Query(None),
    target_url_id: str | None = Query(None),
    round_index: int | None = Query(None, ge=0),
    passed: bool | None = Query(None),
):
    """按目标 URL、测试类别、接口/场景、轮次或通过状态筛选原始断言证据。"""
    detail = await request.app.state.acceptance_runs.get_run(run_id)
    items = detail.evidence
    if category is not None:
        items = [e for e in items if e.category == category]
    if target_key is not None:
        items = [e for e in items if e.target_key == target_key]
    if target_url_id is not None:
        items = [e for e in items if e.target_url_id == target_url_id]
    if round_index is not None:
        items = [e for e in items if e.round_index == round_index]
    if passed is not None:
        items = [e for e in items if e.passed is passed]
    return items


# ---------- System & Project Test Skills ----------


@router.get("/skills", response_model=list[TestSkillResponse])
async def list_test_skills(
    session: Session,
    scope: Annotated[SkillScope | None, Query()] = None,
    project_id: Annotated[str | None, Query()] = None,
):
    """列出系统测试 Skill 或指定项目的项目 Skill。"""
    return await TestSkillService(session).list_skills(scope=scope, project_id=project_id)


@router.post("/skills", response_model=TestSkillResponse, status_code=201)
async def create_test_skill(payload: TestSkillCreate, session: Session):
    """创建系统测试 Skill 或导入项目测试 Skill。"""
    return await TestSkillService(session).create_skill(payload)


@router.put("/skills/{skill_id}", response_model=TestSkillResponse)
async def update_test_skill(skill_id: str, payload: TestSkillUpdate, session: Session):
    """更新系统或项目测试 Skill 的名称、说明、正文或默认启用态。"""
    return await TestSkillService(session).update_skill(skill_id, payload)


@router.delete("/skills/{skill_id}", status_code=204)
async def delete_test_skill(skill_id: str, session: Session):
    """删除测试 Skill（系统至少保留一条默认 Skill）。"""
    await TestSkillService(session).delete_skill(skill_id)


@router.get("/projects/{project_id}/skills", response_model=ProjectSkillsOverview)
async def get_project_skills(project_id: str, session: Session):
    """查看项目可用的系统 Skill、项目 Skill、当前绑定及实际生效列表。"""
    return await TestSkillService(session).get_project_skills_overview(project_id)


@router.put("/projects/{project_id}/skills/bindings", response_model=ProjectSkillsOverview)
async def update_project_skill_bindings(
    project_id: str, payload: ProjectSkillBindingUpdate, session: Session
):
    """更新项目绑定的生效测试 Skill 列表。"""
    return await TestSkillService(session).update_project_skill_bindings(project_id, payload)


@router.post("/acceptance-runs/{run_id}/cancel", response_model=AcceptanceRunDetail)
async def cancel_acceptance_run(run_id: str, request: Request):
    """停止运行中的验收任务并保留已完成轮次的部分报告。"""
    return await request.app.state.acceptance_runs.cancel(run_id)


@router.post(
    "/acceptance-runs/{run_id}/rerun",
    response_model=AcceptanceRunSummary,
    status_code=202,
)
async def rerun_acceptance_run(
    run_id: str, payload: AcceptanceRerunRequest, request: Request, session: Session
):
    """复用历史验收任务的配置在新版本目录上发起复跑回归。"""
    agent = await _optional_agent(request, session)
    await session.rollback()
    return await request.app.state.acceptance_runs.rerun(run_id, payload, agent=agent)


@router.get("/acceptance-runs/{run_id}/report")
async def download_acceptance_report(run_id: str, request: Request):
    """导出完整或部分验收报告为可归档 Markdown 文件。"""
    detail = await request.app.state.acceptance_runs.get_run(run_id)
    markdown = render_acceptance_markdown(detail.model_dump(mode="json"))
    return PlainTextResponse(
        markdown,
        media_type="text/markdown",
        headers={
            "Content-Disposition": f'attachment; filename="acceptance-{run_id}.md"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.delete("/acceptance-runs/{run_id}", status_code=204)
async def delete_acceptance_run(run_id: str, request: Request):
    """删除终态验收任务记录（运行中拒绝 409）。"""
    await request.app.state.acceptance_runs.delete_run(run_id)

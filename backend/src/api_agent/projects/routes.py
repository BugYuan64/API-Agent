"""项目管理与运行环境配置 HTTP 路由层。

职责：暴露项目 CRUD、项目级配置与测试账号 CRUD、工作台单独测试本机鉴权解析，以及版本化环境配置接口。
主要依赖：ProjectService、tasks.project_document.require_local_browser、database.session_for。
边界：仅负责参数解析、本机安全门禁与委托服务层，不直接操作 ORM 或 SQL。
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from api_agent.infrastructure.api import Page, PageInfo
from api_agent.infrastructure.database import session_for
from api_agent.projects.schemas import (
    EnvironmentCreate,
    EnvironmentHistoryResponse,
    EnvironmentResponse,
    EnvironmentRollback,
    EnvironmentUpdate,
    ProjectConfigResponse,
    ProjectConfigUpdate,
    ProjectCreate,
    ProjectResponse,
    ProjectTestAccountInput,
    ProjectTestAccountUpdate,
    ProjectUpdate,
    SoloTestAuthRequest,
    SoloTestAuthResponse,
)
from api_agent.projects.service import ProjectService
from api_agent.tasks.project_document import require_local_browser

router = APIRouter(prefix="/api", tags=["projects"])
Session = Annotated[AsyncSession, Depends(session_for)]
Pagination = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]


@router.post("/projects", response_model=ProjectResponse, status_code=201)
async def create_project(data: ProjectCreate, session: Session):
    """创建项目。

    实现：请求体由 ``ProjectCreate`` 校验（长度、禁止多余字段），
    再交给 ``ProjectService.create_project`` 处理唯一约束与提交；
    成功返回 201 和项目详情，重名时由 service 抛 409。
    """
    return await ProjectService(session).create_project(data)


@router.get("/projects", response_model=Page[ProjectResponse])
async def list_projects(session: Session, limit: Pagination = 50, offset: Offset = 0):
    """分页列出项目。

    实现：``limit`` 由 ``Pagination`` 限制在 1..200、``offset`` 不小于 0；
    服务层返回 ``(当页 ORM 对象, 总数)``，这里用 ``Page[ProjectResponse]`` 包成
    ``{items, page:{limit, offset, total}}`` 的统一分页结构。
    """
    projects, total = await ProjectService(session).list_projects(limit, offset)
    return Page[ProjectResponse](
        items=[ProjectResponse.model_validate(item) for item in projects],
        page=PageInfo(limit=limit, offset=offset, total=total),
    )


@router.get("/projects/{project_id}", response_model=ProjectResponse)
async def get_project(project_id: str, session: Session):
    """按 ID 查询单个项目。

    实现：直接透传给服务层；不存在时服务层抛 ``not_found``，由全局处理器渲染 404。
    """
    return await ProjectService(session).get_project(project_id)


@router.put("/projects/{project_id}", response_model=ProjectResponse)
async def update_project(project_id: str, data: ProjectUpdate, session: Session):
    """更新项目名称或说明；不存在返回 404，重名返回 409。"""
    return await ProjectService(session).update_project(project_id, data)


@router.delete("/projects/{project_id}", status_code=204)
async def delete_project(project_id: str, session: Session):
    """删除项目及其下属环境与历史版本；不存在返回 404。"""
    await ProjectService(session).delete_project(project_id)


@router.get("/projects/{project_id}/config", response_model=ProjectConfigResponse)
async def get_project_config(project_id: str, session: Session):
    """查询项目级持久化配置（允许写入开关、脱敏测试账号摘要、工作台勾选状态）。"""
    return await ProjectService(session).get_project_config(project_id)


@router.patch("/projects/{project_id}/config", response_model=ProjectConfigResponse)
async def update_project_config(project_id: str, data: ProjectConfigUpdate, session: Session):
    """更新项目级持久化配置（允许写入开关、测试账号或工作台勾选缓存）。"""
    return await ProjectService(session).update_project_config(project_id, data)


@router.post(
    "/projects/{project_id}/test-accounts",
    response_model=ProjectConfigResponse,
    status_code=201,
)
async def create_project_test_account(
    project_id: str, data: ProjectTestAccountInput, session: Session
):
    """在当前项目下新增一条测试账号（用户提供或 Agent 创建）。"""
    return await ProjectService(session).create_test_account(project_id, data)


@router.put(
    "/projects/{project_id}/test-accounts/{account_id}",
    response_model=ProjectConfigResponse,
)
async def update_project_test_account(
    project_id: str, account_id: str, data: ProjectTestAccountUpdate, session: Session
):
    """修改当前项目下指定的测试账号配置。"""
    return await ProjectService(session).update_test_account(project_id, account_id, data)


@router.delete(
    "/projects/{project_id}/test-accounts/{account_id}",
    response_model=ProjectConfigResponse,
)
async def delete_project_test_account(project_id: str, account_id: str, session: Session):
    """删除当前项目下指定的测试账号。"""
    return await ProjectService(session).delete_test_account(project_id, account_id)


@router.post(
    "/projects/{project_id}/test-accounts/{account_id}/activate",
    response_model=ProjectConfigResponse,
)
async def activate_project_test_account(project_id: str, account_id: str, session: Session):
    """切换当前项目启用的测试账号并清除旧运行态 Token。"""
    return await ProjectService(session).activate_test_account(project_id, account_id)


@router.post("/projects/{project_id}/solo-test-auth", response_model=SoloTestAuthResponse)
async def resolve_project_solo_test_auth(
    project_id: str, data: SoloTestAuthRequest, request: Request, session: Session
):
    """为工作台「单独测试」跳转解析当前项目的运行态鉴权头或测试账号登录体（仅限本机同源浏览器）。"""
    require_local_browser(request)
    return await ProjectService(session).resolve_solo_test_auth(project_id, data)


@router.post(
    "/projects/{project_id}/environments", response_model=EnvironmentResponse, status_code=201
)
async def create_environment(project_id: str, data: EnvironmentCreate, session: Session):
    """在项目下创建环境（自动生成第 1 版配置）。

    实现：路径里的 project_id 与请求体一起交给服务层；
    服务层先校验项目存在，再一次性写入环境行与 version=1 的配置行。
    """
    return await ProjectService(session).create_environment(project_id, data)


@router.get("/projects/{project_id}/environments", response_model=Page[EnvironmentResponse])
async def list_environments(
    project_id: str, session: Session, limit: Pagination = 50, offset: Offset = 0
):
    """分页列出某项目下的环境及其当前配置。

    实现：与项目列表同样的分页约定；服务层已把每个环境与它的当前版本组装好，
    这里只需要再套一层 ``Page`` 包装。
    """
    items, total = await ProjectService(session).list_environments(project_id, limit, offset)
    return Page[EnvironmentResponse](
        items=items, page=PageInfo(limit=limit, offset=offset, total=total)
    )


@router.get("/environments/{environment_id}", response_model=EnvironmentResponse)
async def get_environment(
    environment_id: str, session: Session, version: int | None = Query(None, ge=1)
):
    """查询环境配置，可选择查看某个历史版本。

    实现：``version`` 为可选查询参数且必须 ≥1；不传时服务层回落到
    ``current_version``，传了则精确取该版本（不存在返回 404）。
    """
    return await ProjectService(session).get_environment(environment_id, version)


@router.get("/environments/{environment_id}/versions", response_model=EnvironmentHistoryResponse)
async def environment_history(environment_id: str, session: Session):
    """返回环境的完整版本历史（追加式审计视图）。

    实现：服务层返回环境元信息 + 升序的全部版本列表；
    该接口不分页，因为版本数量受创建/更新频次约束，体量可控。
    """
    return await ProjectService(session).environment_history(environment_id)


@router.put("/environments/{environment_id}", response_model=EnvironmentResponse)
async def update_environment(environment_id: str, data: EnvironmentUpdate, session: Session):
    """更新环境配置——实为“追加新版本 + 前移指针”。

    实现：请求体里的 ``expected_version`` 作为乐观锁条件；
    版本不匹配或并发抢先时返回 409，前端需重新拉取最新版本再改。
    """
    return await ProjectService(session).update_environment(environment_id, data)


@router.post("/environments/{environment_id}/rollback", response_model=EnvironmentResponse)
async def rollback_environment(environment_id: str, data: EnvironmentRollback, session: Session):
    """将环境配置回滚到指定历史版本（追加新版本并前移指针，不改写既有版本记录）。"""
    return await ProjectService(session).rollback_environment(environment_id, data)

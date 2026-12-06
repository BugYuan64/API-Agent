"""HTTP endpoints for project overview cards, OpenAPI/source catalog imports, and version diffs."""

from __future__ import annotations

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from api_agent.agent.routes import generation_agent_for
from api_agent.infrastructure.api import ApiError, Page, PageInfo
from api_agent.infrastructure.database import session_for
from api_agent.projects.catalog_schemas import (
    CatalogDiffSummary,
    CatalogImportPreview,
    CatalogVersionDetail,
    CatalogVersionSummary,
    EndpointConfirmRequest,
    OpenApiImportCommitRequest,
    OpenApiImportPreviewRequest,
    PickDirectoryResponse,
    ProjectCardOverview,
    ProjectTargetUrlCreate,
    ProjectTargetUrlResponse,
    ProjectTargetUrlSelectionUpdate,
    ProjectTargetUrlUpdate,
    SourceImportCommitRequest,
    SourceImportPreviewRequest,
)
from api_agent.projects.catalog_service import ProjectCatalogService
from api_agent.tasks.project_document import pick_local_project_dir, require_local_browser

router = APIRouter(prefix="/api/projects", tags=["project catalogs"])
Session = Annotated[AsyncSession, Depends(session_for)]
_dir_picker_lock = asyncio.Lock()


async def _optional_generation_agent(request: Request, session: AsyncSession):
    """获取生成模型客户端；未配置时返回 None 以保持静态扫描与本地解析可用。"""
    try:
        return await generation_agent_for(request, session)
    except ApiError as error:
        if error.code != "model_not_configured":
            raise
        return None


@router.get("/overview", response_model=Page[ProjectCardOverview])
async def list_project_overviews(
    session: Session,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """返回首页项目卡片聚合列表（接口数、最近目录版本、待复核用例数与上次验收结论）。"""
    items, total = await ProjectCatalogService(session).list_project_overviews(limit, offset)
    return Page[ProjectCardOverview](
        items=items,
        page=PageInfo(limit=limit, offset=offset, total=total),
    )


@router.post("/import/openapi/preview", response_model=CatalogImportPreview)
async def preview_openapi_import(payload: OpenApiImportPreviewRequest, session: Session):
    """导入前预览 OpenAPI/Swagger 解析结果与版本差异，不落库。"""
    return await ProjectCatalogService(session).preview_openapi(payload)


@router.post("/import/openapi/commit", status_code=201)
async def commit_openapi_import(payload: OpenApiImportCommitRequest, session: Session):
    """确认生效 OpenAPI/Swagger 导入，创建新目录版本并标注受影响用例待复核。"""
    return await ProjectCatalogService(session).commit_openapi(payload)


@router.post("/import/source/pick-directory", response_model=PickDirectoryResponse)
async def pick_source_directory(request: Request):
    """打开本机原生目录选择器，仅供本机同源浏览器调用。"""
    require_local_browser(request)
    if _dir_picker_lock.locked():
        raise ApiError(409, "project_picker_active", "已有本机目录选择窗口处于打开状态")
    async with _dir_picker_lock:
        selected = await pick_local_project_dir()
    if selected is None:
        return PickDirectoryResponse(cancelled=True)
    return PickDirectoryResponse(
        cancelled=False,
        directory=str(selected),
        suggested_name=selected.name[:80] if selected.name else "源码项目",
    )


@router.post("/import/source/preview", response_model=CatalogImportPreview)
async def preview_source_import(
    payload: SourceImportPreviewRequest, request: Request, session: Session
):
    """扫描本机源码目录并预览路由候选、待核对项、安全线索与版本差异。"""
    require_local_browser(request)
    agent = (
        await _optional_generation_agent(request, session) if payload.enrich_with_agent else None
    )
    await session.rollback()
    settings = request.app.state.settings
    return await ProjectCatalogService(session).preview_source(
        payload,
        artifact_dir=settings.artifact_dir,
        extra_exclude_paths=[settings.database_path.parent],
        documents_manager=getattr(request.app.state, "documents", None),
        agent=agent,
    )


@router.post("/import/source/commit", status_code=201)
async def commit_source_import(
    payload: SourceImportCommitRequest, request: Request, session: Session
):
    """确认生效源码目录导入，追加新一版接口目录并标注受影响用例。"""
    require_local_browser(request)
    agent = (
        await _optional_generation_agent(request, session) if payload.enrich_with_agent else None
    )
    await session.rollback()
    settings = request.app.state.settings
    return await ProjectCatalogService(session).commit_source(
        payload,
        artifact_dir=settings.artifact_dir,
        extra_exclude_paths=[settings.database_path.parent],
        documents_manager=getattr(request.app.state, "documents", None),
        agent=agent,
    )


@router.get("/{project_id}/catalogs", response_model=list[CatalogVersionSummary])
async def list_project_catalogs(project_id: str, session: Session):
    """列出项目的全部接口目录版本（按版本号降序）。"""
    return await ProjectCatalogService(session).list_catalogs(project_id)


@router.get("/{project_id}/catalogs/latest", response_model=CatalogVersionDetail)
async def get_latest_project_catalog(project_id: str, session: Session):
    """读取项目最新生效的接口目录完整内容。"""
    return await ProjectCatalogService(session).get_catalog(project_id, version=None)


@router.get("/{project_id}/catalogs/diff", response_model=CatalogDiffSummary)
async def diff_project_catalogs(
    project_id: str,
    session: Session,
    from_version: int = Query(..., ge=1),
    to_version: int = Query(..., ge=1),
):
    """比较同一项目两版接口目录之间的契约差异与受影响用例数量。"""
    return await ProjectCatalogService(session).diff_versions(project_id, from_version, to_version)


@router.get("/{project_id}/catalogs/{version}", response_model=CatalogVersionDetail)
async def get_project_catalog_version(project_id: str, version: int, session: Session):
    """读取指定版本号的接口目录完整内容。"""
    return await ProjectCatalogService(session).get_catalog(project_id, version=version)


@router.delete("/{project_id}/catalogs/{version}", status_code=204)
async def delete_project_catalog_version(project_id: str, version: int, session: Session):
    """删除工作台已导入的指定版本接口文档，并清理不再使用的孤立服务目标。"""
    await ProjectCatalogService(session).delete_catalog(project_id, version=version)


@router.patch("/{project_id}/catalogs/{version}/confirm", response_model=CatalogVersionDetail)
async def confirm_catalog_endpoint(
    project_id: str,
    version: int,
    payload: EndpointConfirmRequest,
    session: Session,
):
    """核对并确认接口目录中的待核对条目（可更新摘要、分组与鉴权标记）。"""
    return await ProjectCatalogService(session).confirm_endpoint(project_id, version, payload)


# ---------- Multi-Service / Multi-Target URL Management ----------


@router.get("/{project_id}/targets", response_model=list[ProjectTargetUrlResponse])
async def list_project_targets(project_id: str, session: Session):
    """列出项目的全部服务与目标 URL 映射（含待绑定项与上次勾选态）。"""
    return await ProjectCatalogService(session).list_targets(project_id)


@router.post("/{project_id}/targets", response_model=ProjectTargetUrlResponse, status_code=201)
async def create_project_target(project_id: str, payload: ProjectTargetUrlCreate, session: Session):
    """为项目新增服务目标 URL（支持同服务多节点 URL 与多服务配置）。"""
    return await ProjectCatalogService(session).create_target(project_id, payload)


@router.put("/{project_id}/targets/selection", response_model=list[ProjectTargetUrlResponse])
async def update_project_target_selection(
    project_id: str, payload: ProjectTargetUrlSelectionUpdate, session: Session
):
    """保存当前项目勾选的目标 URL 列表，下次打开同一项目时自动恢复。"""
    return await ProjectCatalogService(session).update_target_selection(project_id, payload)


@router.patch("/{project_id}/targets/{target_id}", response_model=ProjectTargetUrlResponse)
async def update_project_target(
    project_id: str,
    target_id: str,
    payload: ProjectTargetUrlUpdate,
    session: Session,
):
    """绑定待绑定服务基址或更新目标 URL 的名称、地址与勾选状态。"""
    return await ProjectCatalogService(session).update_target(project_id, target_id, payload)


@router.delete("/{project_id}/targets/{target_id}", status_code=204)
async def delete_project_target(project_id: str, target_id: str, session: Session):
    """删除指定的项目目标 URL。"""
    await ProjectCatalogService(session).delete_target(project_id, target_id)

"""长期记忆 HTTP 路由层：覆盖项目级记忆与全站唯一全局记忆（``/api/memories*``）CRUD。

职责：
- 提供全站唯一全局记忆接口（GET/POST/PATCH/DELETE ``/api/memories*``），供系统设置页与全站助手共享；
- 保留项目级记忆查询/保存/编辑/删除接口，支持离线回看与手动沉淀；
- 不依赖大模型工具调用能力，换模型或未配置大模型时所有保存与管理功能均可独立工作。
主要依赖：GlobalMemoryService、ProjectMemoryService、database.session_for。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from api_agent.infrastructure.database import session_for
from api_agent.memory.global_service import GlobalMemoryService
from api_agent.memory.models import MemoryKind, MemoryStatus
from api_agent.memory.schemas import (
    GlobalMemoryCreate,
    GlobalMemoryListResponse,
    GlobalMemoryResponse,
    GlobalMemoryUpdate,
    ProjectMemoryFindingCreate,
    ProjectMemoryListResponse,
    ProjectMemoryPreferenceCreate,
    ProjectMemoryResponse,
    ProjectMemoryUpdate,
)
from api_agent.memory.service import ProjectMemoryService

router = APIRouter(prefix="/api", tags=["memory"])
Session = Annotated[AsyncSession, Depends(session_for)]


# ---------- Global Unique Agent Memories (Shared Across All Pages) ----------


@router.get("/memories", response_model=GlobalMemoryListResponse)
async def list_global_memories(
    session: Session,
    status: Annotated[MemoryStatus | None, Query()] = None,
    category: Annotated[str | None, Query(max_length=32)] = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
    include_archived: Annotated[bool, Query()] = True,
) -> GlobalMemoryListResponse:
    """列出全部全局唯一 Agent 长期记忆（供系统设置页查看与管理）。"""
    return await GlobalMemoryService(session).list_memories(
        status=status, category=category, q=q, include_archived=include_archived
    )


@router.post("/memories", response_model=GlobalMemoryResponse, status_code=201)
async def create_global_memory(
    payload: GlobalMemoryCreate,
    session: Session,
) -> GlobalMemoryResponse:
    """新建或按语义键覆盖更新一条全局唯一 Agent 记忆。"""
    return await GlobalMemoryService(session).save_memory(payload)


@router.put("/memories/{memory_id}", response_model=GlobalMemoryResponse)
async def update_global_memory(
    memory_id: str,
    payload: GlobalMemoryUpdate,
    session: Session,
) -> GlobalMemoryResponse:
    """修改单条全局记忆的标题、内容、标签或启停状态。"""
    return await GlobalMemoryService(session).update_memory(memory_id, payload)


@router.delete("/memories/{memory_id}", status_code=204)
async def delete_global_memory(
    memory_id: str,
    session: Session,
) -> Response:
    """删除单条全局唯一 Agent 记忆。"""
    await GlobalMemoryService(session).delete_memory(memory_id)
    return Response(status_code=204)


# ---------- Legacy Project-Scoped Memory Compatibility Routes ----------


@router.get("/projects/{project_id}/memories", response_model=ProjectMemoryListResponse)
async def list_project_memories(
    project_id: str,
    session: Session,
    kind: Annotated[MemoryKind | None, Query()] = None,
    status: Annotated[MemoryStatus | None, Query()] = None,
    endpoint_key: Annotated[str | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
    include_archived: Annotated[bool, Query()] = False,
) -> ProjectMemoryListResponse:
    """列出当前项目的长期记忆（测试偏好与历史验收发现），严格按项目隔离。"""
    return await ProjectMemoryService(session).list_memories(
        project_id,
        kind=kind,
        status=status,
        endpoint_key=endpoint_key,
        q=q,
        include_archived=include_archived,
    )


@router.get("/projects/{project_id}/memories/{memory_id}", response_model=ProjectMemoryResponse)
async def get_project_memory(
    project_id: str,
    memory_id: str,
    session: Session,
) -> ProjectMemoryResponse:
    """读取单条项目记忆详情（校验项目归属）。"""
    return await ProjectMemoryService(session).get_memory(project_id, memory_id)


@router.post(
    "/projects/{project_id}/memories/preferences",
    response_model=ProjectMemoryResponse,
    status_code=201,
)
async def save_project_preference_memory(
    project_id: str,
    payload: ProjectMemoryPreferenceCreate,
    session: Session,
) -> ProjectMemoryResponse:
    """保存或按语义键更新一条项目测试偏好（聊天旁「记住这条」独立入口）。"""
    return await ProjectMemoryService(session).save_preference(project_id, payload)


@router.post(
    "/projects/{project_id}/memories/findings",
    response_model=ProjectMemoryResponse,
    status_code=201,
)
async def save_project_finding_memory(
    project_id: str,
    payload: ProjectMemoryFindingCreate,
    session: Session,
) -> ProjectMemoryResponse:
    """收藏已完成验收运行的结构化发现（服务端回查真实证据并按证据引用去重）。"""
    return await ProjectMemoryService(session).save_finding(project_id, payload)


@router.put("/projects/{project_id}/memories/{memory_id}", response_model=ProjectMemoryResponse)
async def update_project_memory(
    project_id: str,
    memory_id: str,
    payload: ProjectMemoryUpdate,
    session: Session,
) -> ProjectMemoryResponse:
    """编辑项目记忆的内容、标题、语义键、适用范围或启停状态。"""
    return await ProjectMemoryService(session).update_memory(project_id, memory_id, payload)


@router.delete("/projects/{project_id}/memories/{memory_id}", status_code=204)
async def delete_project_memory(
    project_id: str,
    memory_id: str,
    session: Session,
) -> Response:
    """删除指定项目的单条长期记忆（删除后下一轮对话不再读取）。"""
    await ProjectMemoryService(session).delete_memory(project_id, memory_id)
    return Response(status_code=204)

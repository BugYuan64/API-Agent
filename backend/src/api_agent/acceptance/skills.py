"""System & Project Test Skill management and 小T prompt composition.

Boundary:
- 小T's fixed identity and core responsibilities live in ``XIAOT_IDENTITY_PROMPT``.
- Testing boundaries, coverage priorities, and follow-up retry conditions come from
  the active System Skill + bound Project Skills, which are frozen into every run
  and displayed in both the workbench run bar and exported Markdown acceptance reports.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any, Literal

from pydantic import Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from api_agent.acceptance.models import ProjectSkillBinding, TestSkill
from api_agent.infrastructure.api import ApiError, ApiInput, ApiModel, UtcDatetime, not_found
from api_agent.infrastructure.orm import new_id, utc_now
from api_agent.projects.models import Project

SkillScope = Literal["system", "project"]

DEFAULT_SYSTEM_SKILL_SLUG = "system-default-api-testing"

XIAOT_IDENTITY_PROMPT = (
    "你是 API-Agent 的测试执行智能体「小T」。\n"
    "职责边界：\n"
    "1. 基于冻结的接口目录、选中的多个目标 URL 与当前生效的"
    "系统 Skill / 项目 Skill 生成可执行测试用例并开展多轮补测；\n"
    "2. 对同一服务的多节点 URL 与不同服务的同名接口分别独立生成、"
    "执行并追踪断言证据，绝不混淆不同 URL 的观测结果；\n"
    "3. 严格遵守测试边界与只读预算约束，不篡改后端确定性裁定，不虚构未执行的检查结果。"
)

DEFAULT_SYSTEM_SKILL_CONTENT = (
    "# 系统默认 API 测试与验收 Skill\n\n"
    "## 测试边界\n"
    "- 默认仅执行只读验证与参数校验变异；写操作（POST/PUT/PATCH/DELETE 正向写入）"
    "仅在显式开启允许写入时执行。\n"
    "- 严格在已勾选的目标 URL 与接口作用域、请求预算内运行；凭据仅通过环境变量名引用，"
    "绝不硬编码或输出明文密钥。\n"
    "- 缺失前置条件、写操作未授权或未取得完整响应时，必须标记为「证据不足」或「跳过」，"
    "绝不误判为通过。\n"
    "- 协议边界：区分 HTTP JSON、SSE（`text/event-stream`）与 WebSocket"
    "（`x-protocol: websocket`），避免用 JSON 断言误判流式或握手端点。\n\n"
    "## 用例与样例生成边界\n"
    "- **正向契约**：依据契约 `example`/`default`/`enum`/`format`/`pattern`/`minLength` "
    "构造合法样例，验证预期 2xx 状态码、Content-Type 与核心字段存在性。\n"
    "- **路径参数边界**：数值型路径参数覆盖 `0`、负数（`-1`）、超界大值（`2147483648`）"
    "及非数字类型错误；字符串路径参数覆盖长度越界与非法枚举。\n"
    '- **查询参数边界**：覆盖必填缺失、空串 `""`、纯空白 `"   "`、类型错误'
    "（含整型传浮点 `1.5`）、`minimum - 1`/`maximum + 1`、`exclusiveMinimum`/`exclusiveMaximum`、"
    "`minLength - 1`/`maxLength + 1`、非法 `enum`/`format`/`pattern` "
    "及分页参数 `0`/`-1`/超大值边界。\n"
    '- **请求体边界**：覆盖空对象 `{}`、必填字段缺失 / `null` / `""` / `"   "`、'
    "字段类型错配、长度上下界（`minLength`/`maxLength`）、数值上下界、"
    "非法邮箱/日期/UUID/正则/枚举值、数组 `minItems`/`maxItems` 越界。\n"
    "- **异常处理与零泄露**：针对不存在资源或非法类型输入，强制扫描响应体是否泄露堆栈"
    "（Python/Java/Node）、SQL 错误或 Spring 内部类型转换异常（`java.lang.*`）。\n"
    "- **多节点隔离对比**：同一服务勾选多个目标 URL 时分别独立执行并保留各节点证据以便对比；"
    "跨文档多服务按独立服务键隔离映射。\n\n"
    "## 补测条件\n"
    "- 首轮（Round 0）出现失败的只读断言时，在预算内触发 Round 1 对照补测，验证是否稳定复现。\n"
    "- 首轮全部通过或预算耗尽时立即收尾并进入确定性汇总裁定。\n"
)

_SLUG_RE = re.compile(r"[^a-z0-9_-]+")


def _slugify(name: str, fallback: str = "skill") -> str:
    raw = _SLUG_RE.sub("-", name.strip().lower()).strip("-")
    return (raw or fallback)[:100]


def skill_sha256(content: str) -> str:
    """计算 Skill 正文内容摘要，用于冻结快照与版本对比。"""
    return hashlib.sha256((content or "").encode("utf-8")).hexdigest()[:16]


class TestSkillCreate(ApiInput):
    """创建系统 Skill 或导入项目 Skill 的输入载荷。"""

    scope: SkillScope = "system"
    project_id: str | None = None
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=500)
    content: str = Field(min_length=1, max_length=32_000)
    enabled: bool = True
    is_default: bool = False
    bind_immediately: bool = True


class TestSkillUpdate(ApiInput):
    """编辑既有系统 Skill 或项目 Skill。"""

    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=500)
    content: str | None = Field(default=None, min_length=1, max_length=32_000)
    enabled: bool | None = None
    is_default: bool | None = None


class ProjectSkillBindingUpdate(ApiInput):
    """更新指定项目绑定的生效 Skill（可保存多个，但同时最多仅允许 1 个 Skill 生效）。"""

    skill_ids: list[str] = Field(default_factory=list, max_length=30)


class TestSkillResponse(ApiModel):
    """测试 Skill 公开视图。"""

    id: str
    scope: SkillScope
    project_id: str | None = None
    slug: str
    name: str
    description: str
    content: str
    enabled: bool
    is_default: bool
    sha256: str = ""
    created_at: UtcDatetime
    updated_at: UtcDatetime


class ProjectSkillsOverview(ApiModel):
    """项目工作台顶部与 Skill 管理弹窗所需的完整 Skill 视图。"""

    project_id: str
    system_skills: list[TestSkillResponse] = Field(default_factory=list)
    project_skills: list[TestSkillResponse] = Field(default_factory=list)
    bound_skill_ids: list[str] = Field(default_factory=list)
    active_skills: list[TestSkillResponse] = Field(default_factory=list)


def _to_response(row: TestSkill) -> TestSkillResponse:
    return TestSkillResponse(
        id=row.id,
        scope="project" if row.scope == "project" else "system",
        project_id=row.project_id,
        slug=row.slug,
        name=row.name,
        description=row.description,
        content=row.content,
        enabled=bool(row.enabled),
        is_default=bool(row.is_default),
        sha256=skill_sha256(row.content),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def build_xiaot_prompt_bundle(active_skills: list[dict[str, Any]]) -> str:
    """将固定小T 身份提示词与生效系统/项目 Skill 正文拼装为完整指导上下文。"""
    sections = [XIAOT_IDENTITY_PROMPT]
    for sk in active_skills:
        scope_label = "系统 Skill" if sk.get("scope") == "system" else "项目 Skill"
        sections.append(
            f"\n--- 生效{scope_label}：{sk.get('name', '未命名 Skill')} ---\n"
            f"{str(sk.get('content') or '').strip()}"
        )
    return "\n".join(sections)


class TestSkillService:
    """系统 Skill 与项目 Skill 的持久化管理、默认初始化与运行期快照解析。"""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def ensure_default_system_skill(self) -> TestSkill:
        """幂等初始化内置系统默认测试 Skill，确保开箱即可用。"""
        existing = await self.session.scalar(
            select(TestSkill)
            .where(TestSkill.scope == "system", TestSkill.is_default.is_(True))
            .limit(1)
        )
        if existing is not None:
            return existing
        any_system = await self.session.scalar(
            select(TestSkill)
            .where(TestSkill.scope == "system")
            .order_by(TestSkill.created_at.asc())
            .limit(1)
        )
        if any_system is not None:
            any_system.is_default = True
            any_system.enabled = True
            await self.session.commit()
            return any_system

        now = utc_now()
        row = TestSkill(
            id=new_id(),
            scope="system",
            project_id=None,
            slug=DEFAULT_SYSTEM_SKILL_SLUG,
            name="系统默认 API 测试方法",
            description="定义小T 默认的测试边界、契约与负向覆盖要点及只读对照补测条件。",
            content=DEFAULT_SYSTEM_SKILL_CONTENT.strip(),
            enabled=True,
            is_default=True,
            created_at=now,
            updated_at=now,
        )
        self.session.add(row)
        await self.session.commit()
        await self.session.refresh(row)
        return row

    async def list_skills(
        self, *, scope: SkillScope | None = None, project_id: str | None = None
    ) -> list[TestSkillResponse]:
        """列出系统 Skill 或指定项目的专属 Skill。"""
        await self.ensure_default_system_skill()
        stmt = select(TestSkill)
        if scope is not None:
            stmt = stmt.where(TestSkill.scope == scope)
        if project_id is not None:
            stmt = stmt.where(TestSkill.project_id == project_id)
        stmt = stmt.order_by(
            TestSkill.scope.asc(),
            TestSkill.is_default.desc(),
            TestSkill.created_at.asc(),
        )
        rows = list((await self.session.scalars(stmt)).all())
        return [_to_response(r) for r in rows]

    async def create_skill(self, payload: TestSkillCreate) -> TestSkillResponse:
        """新建系统 Skill 或向指定项目导入项目 Skill（支持自动绑定）。"""
        await self.ensure_default_system_skill()
        if payload.scope == "project":
            if not payload.project_id:
                raise ApiError(400, "project_id_required", "项目 Skill 必须指定所属项目")
            proj = await self.session.get(Project, payload.project_id)
            if proj is None:
                raise not_found("Project")
        elif payload.is_default:
            await self.session.execute(
                update(TestSkill).where(TestSkill.scope == "system").values(is_default=False)
            )

        now = utc_now()
        row = TestSkill(
            id=new_id(),
            scope=payload.scope,
            project_id=payload.project_id if payload.scope == "project" else None,
            slug=_slugify(payload.name, fallback=payload.scope),
            name=payload.name.strip()[:160],
            description=payload.description.strip()[:500],
            content=payload.content.strip(),
            enabled=payload.enabled,
            is_default=bool(payload.is_default) if payload.scope == "system" else False,
            created_at=now,
            updated_at=now,
        )
        self.session.add(row)
        await self.session.flush()

        if payload.scope == "project" and payload.project_id and payload.bind_immediately:
            # 同时最多仅允许 1 个 Skill 生效：立即绑定时先替换掉该项目的旧绑定
            old_bindings = list(
                (
                    await self.session.scalars(
                        select(ProjectSkillBinding).where(
                            ProjectSkillBinding.project_id == payload.project_id
                        )
                    )
                ).all()
            )
            for old_b in old_bindings:
                await self.session.delete(old_b)
            await self.session.flush()
            self.session.add(
                ProjectSkillBinding(
                    id=new_id(),
                    project_id=payload.project_id,
                    skill_id=row.id,
                    created_at=now,
                )
            )
        await self.session.commit()
        await self.session.refresh(row)
        return _to_response(row)

    async def update_skill(self, skill_id: str, payload: TestSkillUpdate) -> TestSkillResponse:
        """更新测试 Skill 内容、名称、启用态或系统默认标记（保证始终存在启用的默认系统 Skill）。"""
        row = await self.session.get(TestSkill, skill_id)
        if row is None:
            raise not_found("TestSkill")

        if row.scope == "system":
            if payload.enabled is False and row.is_default:
                raise ApiError(
                    400,
                    "cannot_disable_default_system_skill",
                    "无法停用当前默认系统测试 Skill，请先将其他系统 Skill 设为默认",
                )
            if payload.is_default is False and row.is_default:
                other_sys = list(
                    (
                        await self.session.scalars(
                            select(TestSkill).where(
                                TestSkill.scope == "system",
                                TestSkill.id != row.id,
                                TestSkill.enabled.is_(True),
                            )
                        )
                    ).all()
                )
                if not other_sys:
                    raise ApiError(
                        400,
                        "cannot_unset_sole_default_system_skill",
                        "系统至少需保留一条启用的默认测试 Skill",
                    )

        if payload.name is not None:
            row.name = payload.name.strip()[:160]
        if payload.description is not None:
            row.description = payload.description.strip()[:500]
        if payload.content is not None:
            row.content = payload.content.strip()
        if payload.enabled is not None:
            row.enabled = payload.enabled
        if payload.is_default is True and row.scope == "system":
            await self.session.execute(
                update(TestSkill)
                .where(TestSkill.scope == "system", TestSkill.id != row.id)
                .values(is_default=False)
            )
            row.is_default = True
            row.enabled = True
        elif payload.is_default is False and row.scope == "system":
            row.is_default = False
            fallback = await self.session.scalar(
                select(TestSkill)
                .where(
                    TestSkill.scope == "system",
                    TestSkill.id != row.id,
                    TestSkill.enabled.is_(True),
                )
                .order_by(TestSkill.created_at.asc())
                .limit(1)
            )
            if fallback is not None:
                fallback.is_default = True
        row.updated_at = utc_now()
        await self.session.commit()
        await self.session.refresh(row)
        return _to_response(row)

    async def delete_skill(self, skill_id: str) -> None:
        """删除测试 Skill（禁止删除唯一的系统默认 Skill）。"""
        row = await self.session.get(TestSkill, skill_id)
        if row is None:
            raise not_found("TestSkill")
        if row.scope == "system":
            all_sys = list(
                (
                    await self.session.scalars(select(TestSkill).where(TestSkill.scope == "system"))
                ).all()
            )
            if len(all_sys) <= 1:
                raise ApiError(
                    400, "cannot_delete_sole_system_skill", "系统至少需保留一条默认测试 Skill"
                )
            was_default = row.is_default
            await self.session.delete(row)
            await self.session.flush()
            if was_default:
                remaining = [item for item in all_sys if item.id != row.id]
                if remaining:
                    remaining[0].is_default = True
                    remaining[0].enabled = True
            await self.session.commit()
            return

        await self.session.delete(row)
        await self.session.commit()

    async def get_project_skills_overview(self, project_id: str) -> ProjectSkillsOverview:
        """获取项目可见的系统 Skill、项目专属 Skill、显式绑定及当前生效集合。"""
        proj = await self.session.get(Project, project_id)
        if proj is None:
            raise not_found("Project")
        default_sys = await self.ensure_default_system_skill()

        sys_rows = list(
            (
                await self.session.scalars(
                    select(TestSkill)
                    .where(TestSkill.scope == "system")
                    .order_by(TestSkill.is_default.desc(), TestSkill.created_at.asc())
                )
            ).all()
        )
        proj_rows = list(
            (
                await self.session.scalars(
                    select(TestSkill)
                    .where(TestSkill.scope == "project", TestSkill.project_id == project_id)
                    .order_by(TestSkill.created_at.asc())
                )
            ).all()
        )
        bindings = list(
            (
                await self.session.scalars(
                    select(ProjectSkillBinding).where(ProjectSkillBinding.project_id == project_id)
                )
            ).all()
        )
        bound_ids = [b.skill_id for b in bindings]
        by_id = {r.id: r for r in [*proj_rows, *sys_rows]}

        # 可保存多个 Skill，但同时最多仅允许 1 个 Skill 生效
        active_row: TestSkill | None = None
        for sid in bound_ids:
            cand = by_id.get(sid)
            if cand is not None and cand.enabled:
                active_row = cand
                break

        if active_row is None and not bound_ids:
            active_row = next((r for r in sys_rows if r.enabled and r.is_default), None)
            if active_row is None and default_sys.enabled:
                active_row = default_sys

        active_rows = [active_row] if active_row is not None else []
        effective_bound_ids = [active_row.id] if (active_row is not None and bound_ids) else []

        return ProjectSkillsOverview(
            project_id=project_id,
            system_skills=[_to_response(r) for r in sys_rows],
            project_skills=[_to_response(r) for r in proj_rows],
            bound_skill_ids=effective_bound_ids,
            active_skills=[_to_response(r) for r in active_rows],
        )

    async def update_project_skill_bindings(
        self, project_id: str, payload: ProjectSkillBindingUpdate
    ) -> ProjectSkillsOverview:
        """替换指定项目的生效 Skill 绑定：可保存多个 Skill，但同时最多仅允许 1 个生效。"""
        proj = await self.session.get(Project, project_id)
        if proj is None:
            raise not_found("Project")
        await self.ensure_default_system_skill()

        unique_ids = [sid for sid in dict.fromkeys(payload.skill_ids) if str(sid).strip()]
        if len(unique_ids) > 1:
            raise ApiError(
                400,
                "single_active_skill_only",
                "为保持测试行为约束明确，同时最多只能有 1 个 Skill 生效",
            )

        valid_ids: list[str] = []
        if unique_ids:
            rows = list(
                (
                    await self.session.scalars(
                        select(TestSkill).where(TestSkill.id.in_(unique_ids))
                    )
                ).all()
            )
            for row in rows:
                if row.scope == "system" or row.project_id == project_id:
                    valid_ids.append(row.id)

        existing = list(
            (
                await self.session.scalars(
                    select(ProjectSkillBinding).where(ProjectSkillBinding.project_id == project_id)
                )
            ).all()
        )
        for b in existing:
            await self.session.delete(b)
        await self.session.flush()

        now = utc_now()
        for sid in valid_ids[:1]:
            self.session.add(
                ProjectSkillBinding(
                    id=new_id(),
                    project_id=project_id,
                    skill_id=sid,
                    created_at=now,
                )
            )
        await self.session.commit()
        return await self.get_project_skills_overview(project_id)

    async def resolve_active_skills_snapshot(
        self, project_id: str, skill_ids: list[str] | None = None
    ) -> list[dict[str, Any]]:
        """冻结启动时刻唯一生效的 Skill 快照（0 或 1 条），供执行与报告落盘。"""
        overview = await self.get_project_skills_overview(project_id)
        if skill_ids is not None:
            unique_ids = [sid for sid in dict.fromkeys(skill_ids) if str(sid).strip()]
            if len(unique_ids) > 1:
                raise ApiError(
                    400,
                    "single_active_skill_only",
                    "为保持测试行为约束明确，同时最多只能有 1 个 Skill 生效",
                )
            allowed = {
                s.id: s for s in [*overview.system_skills, *overview.project_skills] if s.enabled
            }
            chosen = [allowed[sid] for sid in unique_ids if sid in allowed][:1]
        else:
            chosen = overview.active_skills[:1]

        return [
            {
                "id": sk.id,
                "scope": sk.scope,
                "slug": sk.slug,
                "name": sk.name,
                "description": sk.description,
                "content": sk.content,
                "sha256": sk.sha256,
            }
            for sk in chosen
        ]

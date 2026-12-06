"""项目管理、版本化运行环境与项目级测试账号配置事务服务。

职责：封装项目与环境版本 CRUD/回滚、项目级写权限与多测试账号管理、运行态 Token 生命周期，
以及工作台「单独测试」按接口目录与服务来源的鉴权解析逻辑。
主要依赖：ProjectRepository、ProjectCatalogService、infrastructure.api 错误映射。
边界：除本机同源单独测试解析接口外，所有对外摘要均严禁返回明文密码与真实 Token。
"""

from copy import deepcopy
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api_agent.infrastructure.api import ApiError, conflict, not_found
from api_agent.infrastructure.orm import new_id, utc_now
from api_agent.projects.models import Environment, EnvironmentVersion, Project, ProjectConfig
from api_agent.projects.repository import ProjectRepository
from api_agent.projects.schemas import (
    EnvironmentCreate,
    EnvironmentHistoryResponse,
    EnvironmentResponse,
    EnvironmentRollback,
    EnvironmentUpdate,
    EnvironmentVersionResponse,
    ProjectConfigResponse,
    ProjectConfigUpdate,
    ProjectCreate,
    ProjectResponse,
    ProjectTestAccountInput,
    ProjectTestAccountSummary,
    ProjectTestAccountUpdate,
    ProjectUpdate,
    SoloTestAuthRequest,
    SoloTestAuthResponse,
)


class ProjectService:
    """项目与环境管理的业务用例层。

    作用：承载事务边界（何时 commit/rollback）、唯一性冲突翻译和响应组装，
    让路由只做参数注入、仓储只做 SQL。
    实现：构造时同时持有 session 与 repository；所有写操作显式提交，
    并把数据库的 IntegrityError 翻译成带稳定错误码的 409。
    """

    def __init__(self, session: AsyncSession):
        """绑定请求级会话并创建配套仓储。

        实现：仓储与会话共享同一连接，因此 service 内的多次查询
        都在同一个事务上下文里，提交/回滚能够一次性覆盖全部改动。
        """
        self.session = session
        self.repository = ProjectRepository(session)

    async def create_project(self, data: ProjectCreate) -> ProjectResponse:
        """新建项目，重名时返回 409。

        实现：直接构造 ORM 对象 add 后 commit；不预先 SELECT 查重，
        而是依赖 ``projects.name`` 的唯一索引，捕获 ``IntegrityError`` 后
        rollback 并抛 ``project_exists``——这样在并发下也不会出现竞态漏洞。
        """
        project = Project(name=data.name, description=data.description)
        self.session.add(project)
        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            raise conflict("project_exists", "A project with this name already exists") from None
        return ProjectResponse.model_validate(project)

    async def get_project(self, project_id: str) -> ProjectResponse:
        """按 ID 取项目，缺失时抛 404。

        实现：交给仓储查询，判空后抛 ``not_found``；
        ``model_validate`` 借助 ApiModel 的 ``from_attributes=True`` 直接从 ORM 对象读字段。
        """
        project = await self.repository.get_project(project_id)
        if project is None:
            raise not_found("Project")
        return ProjectResponse.model_validate(project)

    async def list_projects(self, limit: int, offset: int):
        """分页查询项目列表，原样返回 ``(当页对象, 总数)``。

        实现：直接透传给仓储，不做额外包装；由路由层负责包成 ``Page`` 响应。
        """
        return await self.repository.list_projects(limit, offset)

    async def update_project(self, project_id: str, data: ProjectUpdate) -> ProjectResponse:
        """更新项目名称或说明；缺失返回 404，重名返回 409。"""
        project = await self.repository.get_project(project_id)
        if project is None:
            raise not_found("Project")
        if data.name is not None:
            project.name = data.name
        if data.description is not None:
            project.description = data.description
        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            raise conflict("project_exists", "A project with this name already exists") from None
        await self.session.refresh(project)
        return ProjectResponse.model_validate(project)

    async def delete_project(self, project_id: str) -> None:
        """删除项目及其下属环境与环境版本（历史执行/控制台/长连接记录外键自动置空）。"""
        project = await self.repository.get_project(project_id)
        if project is None:
            raise not_found("Project")
        env_ids = await self.repository.list_project_environment_ids(project_id)
        if env_ids:
            await self.session.execute(
                delete(EnvironmentVersion).where(EnvironmentVersion.environment_id.in_(env_ids))
            )
            await self.session.execute(delete(Environment).where(Environment.id.in_(env_ids)))
        await self.session.delete(project)
        await self.session.commit()

    async def create_environment(self, project_id: str, data: EnvironmentCreate):
        """在指定项目下创建环境，并同时写入它的第 1 版配置。

        实现：先校验项目存在（不存在 404）；然后手动给环境和版本都预先赋 ``new_id()``，
        这样版本行能直接引用环境 ID，两条记录可以放在同一个 ``add_all`` 里一次提交；
        ``data.model_dump(exclude={"name"})`` 把 origin/allowed_methods 等配置字段
        整体铺进版本行，避免逐字段复制。重名时由唯一约束报错，翻译成 ``environment_exists``。
        """
        if await self.repository.get_project(project_id) is None:
            raise not_found("Project")
        environment = Environment(project_id=project_id, name=data.name)
        environment.id = new_id()
        version = EnvironmentVersion(
            id=new_id(),
            environment_id=environment.id,
            version=1,
            created_at=utc_now(),
            **data.model_dump(exclude={"name"}),
        )
        self.session.add_all([environment, version])
        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            raise conflict(
                "environment_exists", "An environment with this name already exists in the project"
            ) from None
        return self.environment_response(environment, version)

    async def update_environment(self, environment_id: str, data: EnvironmentUpdate):
        """追加一个新版本，并用乐观锁保证并发安全。

        作用：环境配置是“只追加不修改”的，更新等于在 ``environment_versions``
        里插入 version+1，同时把指针 ``environments.current_version`` 前移。
        实现：三步——
        ① 读当前版本，与客户端给的 ``expected_version`` 比对，不一致直接 409；
        ② 用带 ``where current_version == expected_version`` 的 UPDATE 做原子推进，
           通过 ``rowcount`` 判定是否被其他请求抢先（并发下只有一方能成功）；
        ③ 插入新版本行并提交，再 ``refresh`` 环境对象拿到最新的 current_version。
        """
        environment = await self.repository.get_environment(environment_id)
        if environment is None:
            raise not_found("Environment")
        if environment.current_version != data.expected_version:
            raise conflict(
                "environment_version_conflict",
                f"Expected environment version {data.expected_version}, "
                f"current version is {environment.current_version}",
            )
        next_version = environment.current_version + 1
        result = await self.session.execute(
            update(Environment)
            .where(
                Environment.id == environment_id,
                Environment.current_version == data.expected_version,
            )
            .values(current_version=next_version)
        )
        if result.rowcount != 1:
            await self.session.rollback()
            raise conflict(
                "environment_version_conflict", "Environment version changed concurrently"
            )
        version = EnvironmentVersion(
            environment_id=environment_id,
            version=next_version,
            created_at=utc_now(),
            **data.model_dump(exclude={"expected_version"}),
        )
        self.session.add(version)
        await self.session.commit()
        await self.session.refresh(environment)
        return self.environment_response(environment, version)

    async def rollback_environment(
        self, environment_id: str, data: EnvironmentRollback
    ) -> EnvironmentResponse:
        """将环境配置回滚到指定历史版本：以追加新版本的方式复制历史快照，保留审计历史。"""
        environment = await self.repository.get_environment(environment_id)
        if environment is None:
            raise not_found("Environment")
        if environment.current_version != data.expected_version:
            raise conflict(
                "environment_version_conflict",
                f"Expected environment version {data.expected_version}, "
                f"current version is {environment.current_version}",
            )
        target = await self.repository.get_version(environment_id, data.target_version)
        if target is None:
            raise not_found("Environment version")
        next_version = environment.current_version + 1
        result = await self.session.execute(
            update(Environment)
            .where(
                Environment.id == environment_id,
                Environment.current_version == data.expected_version,
            )
            .values(current_version=next_version)
        )
        if result.rowcount != 1:
            await self.session.rollback()
            raise conflict(
                "environment_version_conflict", "Environment version changed concurrently"
            )
        version = EnvironmentVersion(
            environment_id=environment_id,
            version=next_version,
            origin=target.origin,
            allowed_methods=list(target.allowed_methods),
            path_templates=list(target.path_templates),
            auth_ref=deepcopy(target.auth_ref),
            replay_policy=deepcopy(target.replay_policy),
            sensitive_field_rules=list(target.sensitive_field_rules),
            created_at=utc_now(),
        )
        self.session.add(version)
        await self.session.commit()
        await self.session.refresh(environment)
        return self.environment_response(environment, version)

    async def get_environment(self, environment_id: str, version: int | None = None):
        """取环境当前配置，或指定历史版本。

        实现：``version`` 为 None 时取 ``environment.current_version``，
        否则按传入版本号查；版本行不存在（含传入不存在的版本号）统一抛
        ``Environment version`` 的 404。
        """
        environment = await self.repository.get_environment(environment_id)
        if environment is None:
            raise not_found("Environment")
        config = await self.repository.get_version(
            environment_id, version or environment.current_version
        )
        if config is None:
            raise not_found("Environment version")
        return self.environment_response(environment, config)

    async def list_environments(self, project_id: str, limit: int, offset: int):
        """分页列出某项目的环境，并带上各自的当前版本配置。

        实现：先确认项目存在（否则 404，避免“空列表”与“项目不存在”混淆），
        再用仓储返回的 ``{环境ID: 当前版本行}`` 映射逐个组装响应，
        返回 ``(响应列表, 总数)`` 供路由层分页。
        """
        if await self.repository.get_project(project_id) is None:
            raise not_found("Project")
        environments, versions, total = await self.repository.list_environments(
            project_id, limit, offset
        )
        items = [self.environment_response(item, versions[item.id]) for item in environments]
        return items, total

    async def environment_history(self, environment_id: str) -> EnvironmentHistoryResponse:
        """返回环境信息及其全部版本历史。

        实现：取环境主记录判空后，用 ``list_versions`` 拿到升序版本列表，
        一次性组装成带 ``versions`` 数组的历史响应（版本行本身不做裁剪，
        由 ``EnvironmentVersionResponse`` 定义对外的字段白名单）。
        """
        environment = await self.repository.get_environment(environment_id)
        if environment is None:
            raise not_found("Environment")
        versions = await self.repository.list_versions(environment_id)
        return EnvironmentHistoryResponse(
            id=environment.id,
            project_id=environment.project_id,
            name=environment.name,
            current_version=environment.current_version,
            created_at=environment.created_at,
            versions=[EnvironmentVersionResponse.model_validate(item) for item in versions],
        )

    @staticmethod
    def environment_response(environment, version) -> EnvironmentResponse:
        """把“环境指针 + 某个版本配置”拼成对外响应对象。

        作用：HTTP 层的 EnvironmentResponse 是“环境 + config”二合一的扁平结构，
        而数据库里两者分表存放，这里做一次组装。
        实现：显式列出环境侧字段，``config`` 用 ``model_validate`` 从版本行转换；
        设为静态方法是因为它不依赖 session 或仓储，纯映射逻辑。
        """
        return EnvironmentResponse(
            id=environment.id,
            project_id=environment.project_id,
            name=environment.name,
            current_version=environment.current_version,
            created_at=environment.created_at,
            config=EnvironmentVersionResponse.model_validate(version),
        )

    # ---------- Project-Level Persistent Config & Test Accounts ----------

    @staticmethod
    def _normalize_account_prefix(header_name: str, raw_prefix: Any) -> str:
        if raw_prefix is None:
            return "Bearer " if header_name.lower() == "authorization" else ""
        prefix_str = str(raw_prefix)
        if prefix_str.strip().lower() == "bearer":
            return "Bearer " if header_name.lower() == "authorization" else ""
        return prefix_str

    @staticmethod
    def _infer_account_source(raw: dict[str, Any]) -> str:
        explicit = str(raw.get("source") or "").strip().lower()
        if explicit in {"user", "agent"}:
            return explicit
        ident = str(raw.get("identifier") or "").lower()
        note = str(raw.get("note") or "").lower()
        if (
            "autotest" in ident
            or "agent" in ident
            or "自动注册" in note
            or "agent" in note
            or "重建项目级测试账号" in note
        ):
            return "agent"
        return "user"

    @classmethod
    def _clean_account_entry(cls, raw: dict[str, Any], *, fallback_id: str) -> dict[str, Any]:
        raw_header = str(raw.get("token_header_name") or "Authorization").strip() or "Authorization"
        resolved_prefix = cls._normalize_account_prefix(raw_header, raw.get("token_prefix"))
        acct_id = str(raw.get("id") or "").strip() or fallback_id
        extra = raw.get("extra_fields")
        return {
            "id": acct_id,
            "source": cls._infer_account_source(raw),
            "identifier_field": str(raw.get("identifier_field") or "email").strip() or "email",
            "identifier": str(raw.get("identifier") or "").strip(),
            "password": raw.get("password"),
            "extra_fields": dict(extra) if isinstance(extra, dict) else {},
            "login_endpoint_key": raw.get("login_endpoint_key") or None,
            "register_endpoint_key": raw.get("register_endpoint_key") or None,
            "token_header_name": raw_header,
            "token_prefix": resolved_prefix,
            "token_pointer": raw.get("token_pointer") or None,
            "status": str(raw.get("status") or "unverified"),
            "note": str(raw.get("note") or ""),
            "created_at": raw.get("created_at"),
            "updated_at": raw.get("updated_at"),
        }

    @classmethod
    def _extract_accounts_store(
        cls, raw: dict[str, Any] | None
    ) -> tuple[list[dict[str, Any]], str | None]:
        """兼容读取单账号旧格式与多账号列表格式，返回 ``(accounts, active_account_id)``。"""
        if not isinstance(raw, dict):
            return [], None
        raw_list = raw.get("accounts")
        if isinstance(raw_list, list):
            accounts: list[dict[str, Any]] = []
            seen_ids: set[str] = set()
            for idx, item in enumerate(raw_list):
                if not isinstance(item, dict):
                    continue
                if not (
                    str(item.get("identifier") or "").strip()
                    or str(item.get("login_endpoint_key") or "").strip()
                ):
                    continue
                entry = cls._clean_account_entry(item, fallback_id=f"acct-{idx + 1}")
                if entry["id"] in seen_ids:
                    entry["id"] = f"{entry['id']}-{idx + 1}"
                seen_ids.add(entry["id"])
                accounts.append(entry)
            if not accounts:
                return [], None
            active_id = str(raw.get("active_account_id") or "").strip()
            if not any(a["id"] == active_id for a in accounts):
                active_id = accounts[0]["id"]
            return accounts, active_id

        if (
            str(raw.get("identifier") or "").strip()
            or str(raw.get("login_endpoint_key") or "").strip()
        ):
            entry = cls._clean_account_entry(raw, fallback_id="default-acct")
            return [entry], entry["id"]
        return [], None

    @classmethod
    def _pack_accounts_store(
        cls, accounts: list[dict[str, Any]], active_id: str | None
    ) -> dict[str, Any] | None:
        """打包多账号列表并将当前启用账号字段镜像至顶层，保持对旧读取路径 100% 兼容。"""
        if not accounts:
            return None
        cleaned = [
            cls._clean_account_entry(a, fallback_id=f"acct-{idx + 1}")
            for idx, a in enumerate(accounts)
        ]
        active = next((a for a in cleaned if a["id"] == active_id), None) or cleaned[0]
        return {
            **active,
            "active_account_id": active["id"],
            "accounts": cleaned,
        }

    @classmethod
    def _summarize_account(
        cls, entry: dict[str, Any], *, is_active: bool, has_token: bool
    ) -> ProjectTestAccountSummary:
        return ProjectTestAccountSummary(
            id=str(entry.get("id") or ""),
            source="agent" if entry.get("source") == "agent" else "user",
            is_active=is_active,
            identifier_field=str(entry.get("identifier_field") or "email"),
            identifier=str(entry.get("identifier") or ""),
            has_password=bool(str(entry.get("password") or "")),
            login_endpoint_key=entry.get("login_endpoint_key"),
            register_endpoint_key=entry.get("register_endpoint_key"),
            token_header_name=str(entry.get("token_header_name") or "Authorization"),
            token_prefix=cls._normalize_account_prefix(
                str(entry.get("token_header_name") or "Authorization"),
                entry.get("token_prefix"),
            ),
            token_pointer=entry.get("token_pointer"),
            status=str(entry.get("status") or "unverified"),
            has_active_token=bool(is_active and has_token),
            note=str(entry.get("note") or ""),
            created_at=entry.get("created_at"),
            updated_at=entry.get("updated_at"),
        )

    @classmethod
    def _serialize_project_config(
        cls, project_id: str, row: ProjectConfig | None
    ) -> ProjectConfigResponse:
        if row is None:
            return ProjectConfigResponse(
                project_id=project_id,
                allow_writes=False,
                test_account=None,
                test_accounts=[],
                has_runtime_token=False,
                workbench_selection={},
                updated_at=None,
            )
        raw_acct = row.test_account_json if isinstance(row.test_account_json, dict) else None
        raw_auth = row.runtime_auth_json if isinstance(row.runtime_auth_json, dict) else None
        has_token = bool(raw_auth and str(raw_auth.get("token") or "").strip())
        accounts, active_id = cls._extract_accounts_store(raw_acct)
        summaries = [
            cls._summarize_account(a, is_active=(a["id"] == active_id), has_token=has_token)
            for a in accounts
        ]
        active_summary = next((s for s in summaries if s.is_active), None) or (
            summaries[0] if summaries else None
        )
        wb_sel = (
            dict(row.workbench_selection_json)
            if isinstance(row.workbench_selection_json, dict)
            else {}
        )
        return ProjectConfigResponse(
            project_id=project_id,
            allow_writes=bool(row.allow_writes),
            test_account=active_summary,
            test_accounts=summaries,
            has_runtime_token=has_token,
            workbench_selection=wb_sel,
            updated_at=row.updated_at,
        )

    async def get_raw_project_config(self, project_id: str) -> ProjectConfig | None:
        """读取项目级原始配置行（供后端执行引擎内部使用，严禁直接返回前端）。"""
        return await self.session.scalar(
            select(ProjectConfig).where(ProjectConfig.project_id == project_id)
        )

    async def _get_or_create_config(self, project_id: str) -> ProjectConfig:
        if await self.repository.get_project(project_id) is None:
            raise not_found("Project")
        row = await self.get_raw_project_config(project_id)
        if row is not None:
            return row
        now = utc_now()
        row = ProjectConfig(
            id=new_id(),
            project_id=project_id,
            allow_writes=False,
            test_account_json=None,
            runtime_auth_json=None,
            workbench_selection_json={},
            created_at=now,
            updated_at=now,
        )
        self.session.add(row)
        try:
            await self.session.flush()
        except IntegrityError:
            await self.session.rollback()
            existing = await self.get_raw_project_config(project_id)
            if existing is None:
                raise
            return existing
        return row

    async def get_project_config(self, project_id: str) -> ProjectConfigResponse:
        """查询项目级持久化配置（脱敏摘要，含全部测试账号列表）。"""
        if await self.repository.get_project(project_id) is None:
            raise not_found("Project")
        row = await self.get_raw_project_config(project_id)
        return self._serialize_project_config(project_id, row)

    async def update_project_config(
        self, project_id: str, data: ProjectConfigUpdate
    ) -> ProjectConfigResponse:
        """更新项目级配置（允许写入开关、测试账号列表 upsert、工作台勾选状态）。"""
        row = await self._get_or_create_config(project_id)
        now = utc_now()
        now_iso = now.isoformat()
        if data.allow_writes is not None:
            row.allow_writes = bool(data.allow_writes)
        if data.clear_test_account:
            row.test_account_json = None
            row.runtime_auth_json = None
        elif data.test_account is not None:
            accounts, active_id = self._extract_accounts_store(
                row.test_account_json if isinstance(row.test_account_json, dict) else None
            )
            incoming = data.test_account.model_dump(mode="json")
            set_active = bool(incoming.pop("set_active", True))
            in_id = str(incoming.get("id") or "").strip()
            in_field = str(incoming.get("identifier_field") or "email").strip().lower()
            in_ident = str(incoming.get("identifier") or "").strip().lower()

            match_idx: int | None = None
            for idx, existing in enumerate(accounts):
                if in_id and existing["id"] == in_id:
                    match_idx = idx
                    break
                if (
                    in_ident
                    and existing["identifier"].strip().lower() == in_ident
                    and existing["identifier_field"].strip().lower() == in_field
                ):
                    match_idx = idx
                    break

            creds_changed = False
            if match_idx is not None:
                existing = accounts[match_idx]
                if incoming.get("password") is None and existing.get("password"):
                    incoming["password"] = existing["password"]
                incoming["id"] = existing["id"]
                incoming["created_at"] = existing.get("created_at") or now_iso
                incoming["updated_at"] = now_iso
                cleaned_entry = self._clean_account_entry(incoming, fallback_id=existing["id"])
                creds_changed = any(
                    cleaned_entry.get(k) != existing.get(k)
                    for k in (
                        "identifier",
                        "identifier_field",
                        "password",
                        "login_endpoint_key",
                        "token_header_name",
                        "token_prefix",
                    )
                )
                if creds_changed and incoming.get("status") == "unverified":
                    cleaned_entry["status"] = "unverified"
                accounts[match_idx] = cleaned_entry
                target_id = existing["id"]
            else:
                new_acct_id = in_id or new_id()
                incoming["id"] = new_acct_id
                incoming["created_at"] = now_iso
                incoming["updated_at"] = now_iso
                accounts.append(self._clean_account_entry(incoming, fallback_id=new_acct_id))
                target_id = new_acct_id

            next_active_id = target_id if (set_active or not active_id) else active_id
            if next_active_id != active_id or (creds_changed and next_active_id == target_id):
                row.runtime_auth_json = None
            row.test_account_json = self._pack_accounts_store(accounts, next_active_id)
        if data.workbench_selection is not None:
            current_sel = (
                dict(row.workbench_selection_json)
                if isinstance(row.workbench_selection_json, dict)
                else {}
            )
            current_sel.update(data.workbench_selection)
            row.workbench_selection_json = current_sel
        row.updated_at = now
        await self.session.commit()
        await self.session.refresh(row)
        return self._serialize_project_config(project_id, row)

    async def create_test_account(
        self, project_id: str, data: ProjectTestAccountInput
    ) -> ProjectConfigResponse:
        """新增一条项目级测试账号（支持用户提供或 Agent 创建，重名返回 409）。"""
        row = await self._get_or_create_config(project_id)
        accounts, active_id = self._extract_accounts_store(
            row.test_account_json if isinstance(row.test_account_json, dict) else None
        )
        in_ident = data.identifier.strip()
        if not in_ident:
            raise ApiError(422, "identifier_required", "测试账号不能为空")
        in_field = data.identifier_field.strip().lower()
        for existing in accounts:
            if (
                existing["identifier"].strip().lower() == in_ident.lower()
                and existing["identifier_field"].strip().lower() == in_field
            ):
                raise conflict("test_account_exists", "该测试账号已存在，请直接编辑现有账号")

        now = utc_now()
        now_iso = now.isoformat()
        incoming = data.model_dump(mode="json")
        set_active = bool(incoming.pop("set_active", True))
        acct_id = str(incoming.get("id") or "").strip() or new_id()
        incoming["id"] = acct_id
        incoming["created_at"] = now_iso
        incoming["updated_at"] = now_iso
        accounts.append(self._clean_account_entry(incoming, fallback_id=acct_id))
        next_active_id = acct_id if (set_active or not active_id) else active_id
        if next_active_id != active_id:
            row.runtime_auth_json = None
        row.test_account_json = self._pack_accounts_store(accounts, next_active_id)
        row.updated_at = now
        await self.session.commit()
        await self.session.refresh(row)
        return self._serialize_project_config(project_id, row)

    async def update_test_account(
        self, project_id: str, account_id: str, data: ProjectTestAccountUpdate
    ) -> ProjectConfigResponse:
        """修改指定项目级测试账号；未提供新密码时保留已存密码，凭据变更时清理失效 Token。"""
        row = await self._get_or_create_config(project_id)
        accounts, active_id = self._extract_accounts_store(
            row.test_account_json if isinstance(row.test_account_json, dict) else None
        )
        idx = next((i for i, a in enumerate(accounts) if a["id"] == account_id), None)
        if idx is None:
            raise not_found("TestAccount")

        existing = dict(accounts[idx])
        patch = data.model_dump(mode="json", exclude_unset=True)
        set_active = patch.pop("set_active", None)
        creds_changed = False

        if ("identifier" in patch and patch["identifier"] is not None) or (
            "identifier_field" in patch and patch["identifier_field"] is not None
        ):
            new_ident = (
                str(patch["identifier"]).strip()
                if "identifier" in patch and patch["identifier"] is not None
                else existing["identifier"].strip()
            )
            new_field = (
                str(patch["identifier_field"]).strip()
                if "identifier_field" in patch and patch["identifier_field"] is not None
                else existing["identifier_field"].strip()
            )
            for other_idx, other in enumerate(accounts):
                if other_idx == idx:
                    continue
                if (
                    other["identifier"].strip().lower() == new_ident.lower()
                    and other["identifier_field"].strip().lower() == new_field.lower()
                ):
                    raise conflict("test_account_exists", "目标测试账号与已有账号重复")
            if new_ident != existing["identifier"]:
                creds_changed = True
            existing["identifier"] = new_ident
            if new_field != existing["identifier_field"]:
                creds_changed = True
            existing["identifier_field"] = new_field

        if "password" in patch and patch["password"] is not None:
            if str(patch["password"]) != "":
                if patch["password"] != existing.get("password"):
                    creds_changed = True
                existing["password"] = patch["password"]

        for field_name in (
            "source",
            "extra_fields",
            "login_endpoint_key",
            "register_endpoint_key",
            "token_header_name",
            "token_prefix",
            "token_pointer",
            "status",
            "note",
        ):
            if field_name in patch:
                if field_name in {
                    "login_endpoint_key",
                    "token_header_name",
                    "token_prefix",
                } and patch[field_name] != existing.get(field_name):
                    creds_changed = True
                existing[field_name] = patch[field_name]

        if creds_changed and "status" not in patch:
            existing["status"] = "unverified"

        now = utc_now()
        existing["updated_at"] = now.isoformat()
        accounts[idx] = self._clean_account_entry(existing, fallback_id=account_id)
        next_active_id = account_id if set_active is True else active_id
        if (creds_changed and next_active_id == account_id) or next_active_id != active_id:
            row.runtime_auth_json = None
        row.test_account_json = self._pack_accounts_store(accounts, next_active_id)
        row.updated_at = now
        await self.session.commit()
        await self.session.refresh(row)
        return self._serialize_project_config(project_id, row)

    async def delete_test_account(self, project_id: str, account_id: str) -> ProjectConfigResponse:
        """删除指定测试账号；若删除的是当前启用账号，同步清空旧运行态 Token 并切至其余账号。"""
        row = await self._get_or_create_config(project_id)
        accounts, active_id = self._extract_accounts_store(
            row.test_account_json if isinstance(row.test_account_json, dict) else None
        )
        remaining = [a for a in accounts if a["id"] != account_id]
        if len(remaining) == len(accounts):
            raise not_found("TestAccount")

        if active_id == account_id:
            row.runtime_auth_json = None
            next_active_id = remaining[0]["id"] if remaining else None
        else:
            next_active_id = active_id
        row.test_account_json = self._pack_accounts_store(remaining, next_active_id)
        row.updated_at = utc_now()
        await self.session.commit()
        await self.session.refresh(row)
        return self._serialize_project_config(project_id, row)

    async def activate_test_account(
        self, project_id: str, account_id: str
    ) -> ProjectConfigResponse:
        """切换当前启用的测试账号，同时清空上一个账号的旧运行态 Token。"""
        row = await self._get_or_create_config(project_id)
        accounts, active_id = self._extract_accounts_store(
            row.test_account_json if isinstance(row.test_account_json, dict) else None
        )
        if not any(a["id"] == account_id for a in accounts):
            raise not_found("TestAccount")
        if active_id != account_id:
            row.runtime_auth_json = None
        row.test_account_json = self._pack_accounts_store(accounts, account_id)
        row.updated_at = utc_now()
        await self.session.commit()
        await self.session.refresh(row)
        return self._serialize_project_config(project_id, row)

    async def resolve_solo_test_auth(
        self, project_id: str, req: SoloTestAuthRequest
    ) -> SoloTestAuthResponse:
        """为工作台「单独测试」按服务/鉴权边界解析运行态请求头或登录体凭据。"""
        if await self.repository.get_project(project_id) is None:
            raise not_found("Project")
        row = await self.get_raw_project_config(project_id)
        if row is None:
            return SoloTestAuthResponse(injected=False)

        from api_agent.acceptance.workbench_collab import (
            _build_login_body,
            _endpoint_requires_auth,
            _is_login_endpoint,
            _is_register_endpoint,
        )
        from api_agent.projects.catalog_service import ProjectCatalogService

        ep_obj = None
        try:
            catalog = await ProjectCatalogService(self.session).get_catalog(project_id, None)
            ep_obj = next((ep for ep in catalog.endpoints if ep.key == req.endpoint_key), None)
        except Exception:  # noqa: BLE001 - 无目录时退回路径/服务名匹配
            ep_obj = None

        accounts, active_id = self._extract_accounts_store(
            row.test_account_json if isinstance(row.test_account_json, dict) else None
        )
        active_acct = next((a for a in accounts if a["id"] == active_id), None) or (
            accounts[0] if accounts else None
        )

        # 1. 登录接口正向用例：用已保存测试账号替换占位符，避免 demo@example.com 必挂
        if (
            active_acct is not None
            and active_acct.get("identifier")
            and active_acct.get("password")
            and req.category == "functional"
            and ep_obj is not None
            and (
                req.endpoint_key == str(active_acct.get("login_endpoint_key") or "")
                or _is_login_endpoint(ep_obj)
            )
        ):
            return SoloTestAuthResponse(
                injected=True,
                body_override=_build_login_body(ep_obj, active_acct),
                source="test_account",
                note="已自动填入当前项目启用的测试账号登录参数",
            )

        # 2. 需要鉴权的业务/WS 接口：按服务与来源严格作用域带入当前项目运行态 Token 头
        raw_auth = row.runtime_auth_json if isinstance(row.runtime_auth_json, dict) else None
        if not raw_auth or req.category == "auth":
            return SoloTestAuthResponse(injected=False)

        r_token = str(raw_auth.get("token") or "").strip()
        r_header = str(raw_auth.get("header_name") or "Authorization").strip()
        if not r_token or not r_header:
            return SoloTestAuthResponse(injected=False)

        parsed = urlsplit(req.base_url.strip()) if req.base_url.strip() else None
        req_origin = f"{parsed.scheme}://{parsed.netloc}" if parsed and parsed.netloc else ""
        r_service = str(raw_auth.get("service_key") or "").strip()
        r_origin = str(raw_auth.get("source_origin") or "").strip()
        same_service = (
            not r_service
            or r_service == "default"
            or req.service_key == r_service
            or (bool(r_origin) and bool(req_origin) and req_origin == r_origin)
        )
        if not same_service:
            return SoloTestAuthResponse(injected=False)

        # 安全边界：仅对目录中存在的受保护接口注入运行态凭据，拒绝未知 endpoint_key 探取 Token。
        if ep_obj is None:
            return SoloTestAuthResponse(injected=False)
        if _is_login_endpoint(ep_obj) or _is_register_endpoint(ep_obj):
            return SoloTestAuthResponse(injected=False)
        ep_req_auth, _ep_h, _ep_p = _endpoint_requires_auth(ep_obj)
        if not ep_req_auth and ep_obj.method != "WEBSOCKET":
            return SoloTestAuthResponse(injected=False)

        clean_prefix = self._normalize_account_prefix(r_header, raw_auth.get("prefix"))
        return SoloTestAuthResponse(
            injected=True,
            headers={r_header: f"{clean_prefix}{r_token}"},
            source="runtime_auth",
            note=f"已自动带入本项目当前登录态请求头（{r_header}）",
        )

    async def save_project_runtime_auth(
        self,
        project_id: str,
        runtime_auth: dict | None,
        *,
        account_status: str | None = None,
    ) -> ProjectConfigResponse:
        """写入或清空项目级动态获取的 JWT/Token 运行态凭据。"""
        row = await self._get_or_create_config(project_id)
        row.runtime_auth_json = deepcopy(runtime_auth) if runtime_auth else None
        if account_status and isinstance(row.test_account_json, dict):
            accounts, active_id = self._extract_accounts_store(row.test_account_json)
            if accounts:
                for acct in accounts:
                    if acct["id"] == active_id:
                        acct["status"] = account_status
                        acct["updated_at"] = utc_now().isoformat()
                        break
                row.test_account_json = self._pack_accounts_store(accounts, active_id)
            else:
                updated_acct = dict(row.test_account_json)
                updated_acct["status"] = account_status
                row.test_account_json = updated_acct
        row.updated_at = utc_now()
        await self.session.commit()
        await self.session.refresh(row)
        return self._serialize_project_config(project_id, row)

"""Transactional service for project catalog imports, version diffs, and homepage overviews."""

from __future__ import annotations

import asyncio
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import case, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api_agent.acceptance.models import (
    AcceptanceRun,
    ProjectCase,
    ProjectScenario,
)
from api_agent.infrastructure.api import ApiError, conflict, not_found
from api_agent.infrastructure.orm import new_id, utc_now
from api_agent.projects.catalog_models import ProjectCatalogVersion, ProjectTargetUrl
from api_agent.projects.catalog_parser import (
    _normalize_service_key,
    diff_catalogs,
    discover_openapi_services,
    discover_source_services,
    endpoint_key,
    parse_openapi_catalog,
    parse_source_snapshot_catalog,
)
from api_agent.projects.catalog_schemas import (
    CatalogDiffSummary,
    CatalogEndpoint,
    CatalogImportPreview,
    CatalogVersionDetail,
    CatalogVersionSummary,
    EndpointConfirmRequest,
    OpenApiImportCommitRequest,
    OpenApiImportPreviewRequest,
    ProjectCardOverview,
    ProjectTargetUrlCreate,
    ProjectTargetUrlResponse,
    ProjectTargetUrlSelectionUpdate,
    ProjectTargetUrlUpdate,
    SourceImportCommitRequest,
    SourceImportPreviewRequest,
    normalize_target_base_url,
)
from api_agent.projects.models import Environment, EnvironmentVersion, Project
from api_agent.projects.schemas import EnvironmentCreate
from api_agent.projects.service import ProjectService
from api_agent.projects.source import SourceScanError, scan_directory


class ProjectCatalogService:
    """项目接口目录导入、版本演进、影响面标注与首页卡片汇总服务。"""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def _latest_catalog_row(self, project_id: str) -> ProjectCatalogVersion | None:
        return await self.session.scalar(
            select(ProjectCatalogVersion)
            .where(ProjectCatalogVersion.project_id == project_id)
            .order_by(ProjectCatalogVersion.version.desc())
            .limit(1)
        )

    async def _count_impacted(self, project_id: str, impacted_keys: list[str]) -> tuple[int, int]:
        """统计受接口变更影响的已保存用例与业务场景数。"""
        if not impacted_keys:
            return 0, 0
        key_set = set(impacted_keys)
        case_count = (
            await self.session.scalar(
                select(func.count())
                .select_from(ProjectCase)
                .where(
                    ProjectCase.project_id == project_id,
                    ProjectCase.endpoint_key.in_(impacted_keys),
                )
            )
            or 0
        )
        scenarios = (
            await self.session.scalars(
                select(ProjectScenario).where(ProjectScenario.project_id == project_id)
            )
        ).all()
        scenario_count = sum(
            1
            for sc in scenarios
            if any(step.get("endpoint_key") in key_set for step in (sc.steps or []))
        )
        return int(case_count), int(scenario_count)

    async def preview_openapi(self, payload: OpenApiImportPreviewRequest) -> CatalogImportPreview:
        """解析 OpenAPI/Swagger 并计算与项目最新版本的差异预览，不写库。"""
        try:
            title, server_url, endpoints, warnings, digest = parse_openapi_catalog(
                payload.content, filename=payload.filename
            )
        except ValueError as error:
            raise ApiError(
                400,
                "invalid_openapi_document",
                f"无法解析 OpenAPI/Swagger 文档，请检查 JSON/YAML 格式与 paths 定义（{error}）",
            ) from None

        prev_endpoints: list[CatalogEndpoint] = []
        from_version: int | None = None
        suggested_name = title[:80] or "API 项目"
        if payload.project_id:
            project = await self.session.get(Project, payload.project_id)
            if project is None:
                raise not_found("Project")
            suggested_name = project.name
            latest = await self._latest_catalog_row(payload.project_id)
            if latest is not None:
                from_version = latest.version
                prev_endpoints = [
                    CatalogEndpoint.model_validate(item) for item in (latest.endpoints or [])
                ]

        diff = diff_catalogs(
            prev_endpoints,
            endpoints,
            from_version=from_version,
            to_version=(from_version or 0) + 1,
        )
        if payload.project_id and diff.impacted_endpoint_keys:
            c_cnt, s_cnt = await self._count_impacted(
                payload.project_id, diff.impacted_endpoint_keys
            )
            diff.impacted_case_count = c_cnt
            diff.impacted_scenario_count = s_cnt

        discovered_services = discover_openapi_services(payload.content, title, endpoints)
        return CatalogImportPreview(
            project_id=payload.project_id,
            suggested_project_name=suggested_name,
            source_type="openapi",
            source_label=payload.filename,
            source_sha256=digest,
            title=title,
            server_url=server_url,
            endpoint_count=len(endpoints),
            pending_review_count=sum(ep.review_status == "needs_review" for ep in endpoints),
            endpoints=endpoints,
            discovered_services=discovered_services,
            diff=diff,
            warnings=warnings,
        )

    async def preview_source(
        self,
        payload: SourceImportPreviewRequest,
        *,
        artifact_dir: Path,
        extra_exclude_paths: list[Path] | None = None,
        documents_manager: Any = None,
        agent: Any = None,
    ) -> CatalogImportPreview:
        """只读扫描本机源码目录，提取路由候选与安全线索，并可选调用 Agent 补全参数语义。"""
        directory = Path(payload.directory).expanduser()
        if not directory.is_absolute():
            raise ApiError(400, "absolute_directory_required", "请选择或填写本机项目绝对路径")
        exclude_paths = [artifact_dir, *(extra_exclude_paths or ())]
        try:
            snapshot = await asyncio.to_thread(
                scan_directory, directory, exclude_paths=exclude_paths
            )
        except (SourceScanError, OSError, ValueError):
            raise ApiError(
                400,
                "source_unreadable",
                "无法读取所选项目目录，请确认路径存在且可读（不支持符号链接根目录）",
            ) from None

        if not snapshot.files:
            raise ApiError(400, "source_empty", "目录中没有可分析的源代码文件")

        enriched_record = None
        enrichment_warnings: list[str] = []
        if payload.enrich_with_agent:
            if documents_manager is not None and agent is not None and agent.client is not None:
                try:
                    async with asyncio.timeout(180):
                        enriched_record = await documents_manager.analyze(
                            directory.name, snapshot.model_dump(mode="json"), agent
                        )
                except TimeoutError:
                    enrichment_warnings.append(
                        "Agent 源码参数补全超时，已保留静态路由候选供人工核对。"
                    )
                except Exception:
                    enrichment_warnings.append(
                        "Agent 源码参数补全未完成，已回退为静态扫描路由候选。"
                    )
            else:
                enrichment_warnings.append(
                    "未配置可用大模型服务，已使用静态 AST/正则扫描生成路由候选。"
                )

        endpoints, warnings, security_findings = parse_source_snapshot_catalog(
            directory.name, snapshot, enriched_record=enriched_record
        )
        warnings = list(dict.fromkeys([*warnings, *enrichment_warnings]))

        prev_endpoints: list[CatalogEndpoint] = []
        from_version: int | None = None
        suggested_name = (directory.name or "源码项目")[:80]
        if payload.project_id:
            project = await self.session.get(Project, payload.project_id)
            if project is None:
                raise not_found("Project")
            suggested_name = project.name
            latest = await self._latest_catalog_row(payload.project_id)
            if latest is not None:
                from_version = latest.version
                prev_endpoints = [
                    CatalogEndpoint.model_validate(item) for item in (latest.endpoints or [])
                ]

        diff = diff_catalogs(
            prev_endpoints,
            endpoints,
            from_version=from_version,
            to_version=(from_version or 0) + 1,
        )
        if payload.project_id and diff.impacted_endpoint_keys:
            c_cnt, s_cnt = await self._count_impacted(
                payload.project_id, diff.impacted_endpoint_keys
            )
            diff.impacted_case_count = c_cnt
            diff.impacted_scenario_count = s_cnt

        discovered_services = discover_source_services(suggested_name, endpoints, snapshot=snapshot)
        return CatalogImportPreview(
            project_id=payload.project_id,
            suggested_project_name=suggested_name,
            source_type="source_scan",
            source_label=directory.name or "source-directory",
            source_sha256=snapshot.sha256,
            title=f"{directory.name} 源码接口目录",
            server_url=None,
            endpoint_count=len(endpoints),
            pending_review_count=sum(ep.review_status == "needs_review" for ep in endpoints),
            endpoints=endpoints,
            discovered_services=discovered_services,
            diff=diff,
            warnings=warnings,
            security_findings=security_findings,
            scan_stats={
                "total_files": snapshot.total_files,
                "scanned_files": snapshot.scanned_files,
                "excluded_files": snapshot.excluded_files,
                "complete": snapshot.complete,
                "agent_enriched": enriched_record is not None,
            },
        )

    async def _commit_preview(
        self,
        preview: CatalogImportPreview,
        *,
        project_id: str | None,
        project_name: str | None,
        project_description: str,
        confirmed_endpoint_keys: list[str],
        default_origin: str | None,
        default_environment_name: str,
        merge_with_existing: bool = False,
    ) -> dict[str, Any]:
        """落盘项目（如需）、追加新一版接口目录、同步默认环境并标注受影响用例待复核。"""
        confirmed_set = set(confirmed_endpoint_keys)
        endpoints: list[CatalogEndpoint] = []
        for ep in preview.endpoints:
            if ep.key in confirmed_set and ep.review_status == "needs_review":
                ep = ep.model_copy(update={"review_status": "confirmed"})
            endpoints.append(ep)

        if project_id:
            project = await self.session.get(Project, project_id)
            if project is None:
                raise not_found("Project")
        else:
            project = Project(
                id=new_id(),
                name=(project_name or preview.suggested_project_name)[:80],
                description=project_description[:500],
            )
            self.session.add(project)
            try:
                await self.session.flush()
            except IntegrityError:
                await self.session.rollback()
                raise conflict(
                    "project_exists", "同名项目已存在，请选择已有项目导入新版本或更换项目名"
                ) from None

        latest = await self._latest_catalog_row(project.id)
        next_version = (latest.version + 1) if latest is not None else 1

        # Load existing project targets early so multi-document merge can isolate disjoint backends
        existing_targets = list(
            (
                await self.session.scalars(
                    select(ProjectTargetUrl)
                    .where(ProjectTargetUrl.project_id == project.id)
                    .order_by(ProjectTargetUrl.sort_order.asc(), ProjectTargetUrl.created_at.asc())
                )
            ).all()
        )
        discovered_list = list(preview.discovered_services or [])

        # Recompute diff accurately against committed latest row
        prev_endpoints = (
            [CatalogEndpoint.model_validate(item) for item in (latest.endpoints or [])]
            if latest is not None
            else []
        )
        if merge_with_existing and prev_endpoints:
            # When merging two standard OpenAPI docs (no x-services) whose servers are disjoint
            # (e.g. Java backend :8081 + Python RAG :8002), auto-assign a distinct service_key
            # so each target URL strictly maps to its own service's endpoints.
            existing_default_urls = {
                (t.base_url or "").strip()
                for t in existing_targets
                if t.service_key == "default" and (t.base_url or "").strip()
            }
            incoming_keys = {ep.service_key or "default" for ep in endpoints}
            incoming_default_svc = next(
                (s for s in discovered_list if s.service_key == "default"), None
            )
            incoming_default_urls = {
                (t.base_url or "").strip()
                for t in (incoming_default_svc.targets if incoming_default_svc else [])
                if (t.base_url or "").strip()
            }
            if (
                incoming_keys == {"default"}
                and existing_default_urls
                and incoming_default_urls
                and existing_default_urls.isdisjoint(incoming_default_urls)
            ):
                existing_svc_keys = {ep.service_key or "default" for ep in prev_endpoints} | {
                    t.service_key for t in existing_targets
                }
                stem_slug = _normalize_service_key(
                    PurePosixPath(preview.source_label or "").stem
                    or preview.title
                    or f"service-{next_version}"
                )
                if stem_slug == "default" or stem_slug in existing_svc_keys:
                    stem_slug = f"service-{next_version}"
                new_svc_name = (preview.title or preview.source_label or stem_slug)[:160]
                endpoints = [
                    ep.model_copy(update={"service_key": stem_slug, "service_name": new_svc_name})
                    for ep in endpoints
                ]
                discovered_list = [
                    (
                        svc.model_copy(
                            update={"service_key": stem_slug, "service_name": new_svc_name}
                        )
                        if svc.service_key == "default"
                        else svc
                    )
                    for svc in discovered_list
                ]

            merged_map: dict[str, CatalogEndpoint] = {ep.key: ep for ep in prev_endpoints}
            for ep in endpoints:
                existing_ep = merged_map.get(ep.key)
                if existing_ep is not None and existing_ep.service_key != ep.service_key:
                    ep = ep.model_copy(
                        update={"key": endpoint_key(ep.method, ep.path, service_key=ep.service_key)}
                    )
                merged_map[ep.key] = ep
            endpoints = list(merged_map.values())
        diff = diff_catalogs(
            prev_endpoints,
            endpoints,
            from_version=latest.version if latest else None,
            to_version=next_version,
        )

        # Flag bound cases and scenarios impacted by changed/removed endpoints
        impacted_cases = 0
        impacted_scenarios = 0
        if diff.impacted_endpoint_keys:
            change_reason_by_key = {
                item.key: "；".join(item.changes[:3])
                for item in diff.items
                if item.change_type in {"changed", "removed"}
            }
            cases = (
                await self.session.scalars(
                    select(ProjectCase).where(
                        ProjectCase.project_id == project.id,
                        ProjectCase.endpoint_key.in_(diff.impacted_endpoint_keys),
                    )
                )
            ).all()
            for case in cases:
                reason = change_reason_by_key.get(case.endpoint_key, "对应接口契约已更新")
                case.needs_review = True
                case.review_reason = f"接口目录更新至 v{next_version}：{reason}"[:500]
                case.updated_at = utc_now()
                impacted_cases += 1

            key_set = set(diff.impacted_endpoint_keys)
            scenarios = (
                await self.session.scalars(
                    select(ProjectScenario).where(ProjectScenario.project_id == project.id)
                )
            ).all()
            for sc in scenarios:
                hit_keys = [
                    step.get("endpoint_key")
                    for step in (sc.steps or [])
                    if step.get("endpoint_key") in key_set
                ]
                if hit_keys:
                    sc.needs_review = True
                    sc.review_reason = (
                        f"接口目录更新至 v{next_version}："
                        f"步骤涉及已变更接口 {', '.join(hit_keys[:3])}"
                    )[:500]
                    sc.updated_at = utc_now()
                    impacted_scenarios += 1

        diff.impacted_case_count = impacted_cases
        diff.impacted_scenario_count = impacted_scenarios

        catalog_row = ProjectCatalogVersion(
            id=new_id(),
            project_id=project.id,
            version=next_version,
            source_type=preview.source_type,
            source_label=preview.source_label[:255],
            source_sha256=preview.source_sha256,
            title=preview.title[:160],
            server_url=preview.server_url,
            endpoint_count=len(endpoints),
            pending_review_count=sum(ep.review_status == "needs_review" for ep in endpoints),
            endpoints=[ep.model_dump(mode="json") for ep in endpoints],
            diff_summary=diff.model_dump(mode="json"),
            warnings=list(preview.warnings),
            security_findings=[item.model_dump(mode="json") for item in preview.security_findings],
            raw_meta=dict(preview.scan_stats),
        )
        self.session.add(catalog_row)

        # Create a default environment if project has none yet and an origin is available
        env_count = (
            await self.session.scalar(
                select(func.count())
                .select_from(Environment)
                .where(Environment.project_id == project.id)
            )
            or 0
        )
        chosen_origin = (default_origin or preview.server_url or "").strip()
        if env_count == 0 and chosen_origin:
            methods = sorted({ep.method for ep in endpoints if ep.method != "WEBSOCKET"}) or ["GET"]
            paths = list(
                dict.fromkeys(
                    ep.path for ep in endpoints if ep.method != "WEBSOCKET" and ep.path != "/"
                )
            )[:100]
            if not paths:
                paths = list(dict.fromkeys(ep.path for ep in endpoints if ep.path != "/"))[
                    :100
                ] or ["/api"]
            try:
                env_input = EnvironmentCreate(
                    name=default_environment_name,
                    origin=chosen_origin,
                    allowed_methods=methods,
                    path_templates=paths,
                )
                env = Environment(id=new_id(), project_id=project.id, name=env_input.name)
                env_ver = EnvironmentVersion(
                    id=new_id(),
                    environment_id=env.id,
                    version=1,
                    created_at=utc_now(),
                    **env_input.model_dump(exclude={"name"}),
                )
                self.session.add_all([env, env_ver])
            except ValueError:
                # Invalid optional origin hint should not block catalog import
                pass

        # Sync multi-service target URLs: preserve existing bindings/selections;
        # services without runtime URLs become "待绑定" (base_url=None); first import unchecked.
        existing_by_service_url = {
            (t.service_key, (t.base_url or "").strip()): t for t in existing_targets
        }
        services_with_rows = {t.service_key for t in existing_targets}
        next_sort = len(existing_targets)

        normalized_default_origin: str | None = None
        if chosen_origin:
            try:
                normalized_default_origin = normalize_target_base_url(chosen_origin)
            except ValueError:
                normalized_default_origin = None

        if not discovered_list:
            from api_agent.projects.catalog_schemas import (
                DiscoveredService,
                DiscoveredServiceTarget,
            )

            discovered_list = [
                DiscoveredService(
                    service_key="default",
                    service_name=project.name or "默认服务",
                    endpoint_count=len(endpoints),
                    targets=(
                        [
                            DiscoveredServiceTarget(
                                label=default_environment_name,
                                base_url=normalized_default_origin,
                            )
                        ]
                        if normalized_default_origin
                        else []
                    ),
                )
            ]

        now_ts = utc_now()
        for svc in discovered_list:
            svc_targets = list(svc.targets or [])
            if (
                not svc_targets
                and normalized_default_origin
                and (len(discovered_list) == 1 or svc.service_key == "default")
            ):
                from api_agent.projects.catalog_schemas import DiscoveredServiceTarget

                svc_targets = [
                    DiscoveredServiceTarget(
                        label=default_environment_name or "默认节点",
                        base_url=normalized_default_origin,
                    )
                ]

            if svc_targets:
                for t_idx, cand in enumerate(svc_targets):
                    url_clean = (cand.base_url or "").strip() or None
                    pair = (svc.service_key, url_clean or "")
                    if pair in existing_by_service_url:
                        continue
                    row = ProjectTargetUrl(
                        id=new_id(),
                        project_id=project.id,
                        service_key=svc.service_key[:120],
                        service_name=svc.service_name[:160],
                        label=(cand.label or f"节点 {t_idx + 1}")[:160],
                        base_url=url_clean,
                        selected=False,
                        sort_order=next_sort,
                        created_at=now_ts,
                        updated_at=now_ts,
                    )
                    self.session.add(row)
                    existing_by_service_url[pair] = row
                    services_with_rows.add(svc.service_key)
                    next_sort += 1
            elif svc.service_key not in services_with_rows:
                # Discovered service has endpoints but lacks a runtime URL -> 待绑定
                row = ProjectTargetUrl(
                    id=new_id(),
                    project_id=project.id,
                    service_key=svc.service_key[:120],
                    service_name=svc.service_name[:160],
                    label=f"{svc.service_name} · 待绑定"[:160],
                    base_url=None,
                    selected=False,
                    sort_order=next_sort,
                    created_at=now_ts,
                    updated_at=now_ts,
                )
                self.session.add(row)
                services_with_rows.add(svc.service_key)
                next_sort += 1

        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            raise conflict(
                "catalog_version_conflict",
                "同一项目发生并发目录导入冲突，请刷新后重试",
            ) from None
        await self.session.refresh(project)
        await self.session.refresh(catalog_row)
        targets_resp = await self.list_targets(project.id)

        return {
            "project": {
                "id": project.id,
                "name": project.name,
                "description": project.description,
                "created_at": project.created_at,
            },
            "catalog": CatalogVersionDetail.model_validate(catalog_row).model_dump(mode="json"),
            "diff": diff.model_dump(mode="json"),
            "targets": [t.model_dump(mode="json") for t in targets_resp],
        }

    async def commit_openapi(self, payload: OpenApiImportCommitRequest) -> dict[str, Any]:
        """确认并保存 OpenAPI/Swagger 导入结果。"""
        preview = await self.preview_openapi(
            OpenApiImportPreviewRequest(
                project_id=payload.project_id,
                filename=payload.filename,
                content=payload.content,
            )
        )
        return await self._commit_preview(
            preview,
            project_id=payload.project_id,
            project_name=payload.project_name,
            project_description=payload.project_description,
            confirmed_endpoint_keys=payload.confirmed_endpoint_keys,
            default_origin=payload.default_origin,
            default_environment_name=payload.default_environment_name,
            merge_with_existing=payload.merge_with_existing,
        )

    async def commit_source(
        self,
        payload: SourceImportCommitRequest,
        *,
        artifact_dir: Path,
        extra_exclude_paths: list[Path] | None = None,
        documents_manager: Any = None,
        agent: Any = None,
    ) -> dict[str, Any]:
        """确认并保存源码扫描导入结果。"""
        preview = await self.preview_source(
            SourceImportPreviewRequest(
                project_id=payload.project_id,
                directory=payload.directory,
                enrich_with_agent=payload.enrich_with_agent,
            ),
            artifact_dir=artifact_dir,
            extra_exclude_paths=extra_exclude_paths,
            documents_manager=documents_manager,
            agent=agent,
        )
        return await self._commit_preview(
            preview,
            project_id=payload.project_id,
            project_name=payload.project_name,
            project_description=payload.project_description,
            confirmed_endpoint_keys=payload.confirmed_endpoint_keys,
            default_origin=payload.default_origin,
            default_environment_name=payload.default_environment_name,
            merge_with_existing=payload.merge_with_existing,
        )

    async def list_catalogs(self, project_id: str) -> list[CatalogVersionSummary]:
        """按版本号降序列出项目的所有接口目录版本摘要。"""
        await ProjectService(self.session).get_project(project_id)
        rows = (
            await self.session.scalars(
                select(ProjectCatalogVersion)
                .where(ProjectCatalogVersion.project_id == project_id)
                .order_by(ProjectCatalogVersion.version.desc())
            )
        ).all()
        return [CatalogVersionSummary.model_validate(row) for row in rows]

    async def get_catalog(
        self, project_id: str, version: int | None = None
    ) -> CatalogVersionDetail:
        """读取项目指定版本（默认最新版本）的完整接口目录。"""
        await ProjectService(self.session).get_project(project_id)
        if version is None:
            row = await self._latest_catalog_row(project_id)
        else:
            row = await self.session.scalar(
                select(ProjectCatalogVersion).where(
                    ProjectCatalogVersion.project_id == project_id,
                    ProjectCatalogVersion.version == version,
                )
            )
        if row is None:
            raise not_found("CatalogVersion")
        return CatalogVersionDetail.model_validate(row)

    async def delete_catalog(self, project_id: str, version: int) -> None:
        """删除项目下指定版本的已导入接口文档，并同步裁剪合并快照与孤立服务目标。

        边界：
        - 历史测试报告（``AcceptanceRun``）、用例与场景仅将 ``catalog_version_id`` 置空，
          绝不破坏既有测试历史记录；
        - 若删除的是早期独立文档且后续存在合并版本（且无其它剩余版本同名），
          同步移除后续版本中仅来源于该文档的接口条目；
        - 清理不再存在于剩余最新目录中的孤立 ``ProjectTargetUrl``。
        """
        await ProjectService(self.session).get_project(project_id)
        all_rows = list(
            (
                await self.session.scalars(
                    select(ProjectCatalogVersion)
                    .where(ProjectCatalogVersion.project_id == project_id)
                    .order_by(ProjectCatalogVersion.version.asc())
                )
            ).all()
        )
        target_row = next((r for r in all_rows if r.version == version), None)
        if target_row is None:
            raise not_found("CatalogVersion")

        await self.session.execute(
            update(ProjectCase)
            .where(ProjectCase.catalog_version_id == target_row.id)
            .values(catalog_version_id=None)
        )
        await self.session.execute(
            update(ProjectScenario)
            .where(ProjectScenario.catalog_version_id == target_row.id)
            .values(catalog_version_id=None)
        )
        await self.session.execute(
            update(AcceptanceRun)
            .where(AcceptanceRun.catalog_version_id == target_row.id)
            .values(catalog_version_id=None)
        )

        other_rows = [r for r in all_rows if r.id != target_row.id]
        deleted_label = (target_row.source_label or "").strip()
        if deleted_label and not any(
            (r.source_label or "").strip() == deleted_label for r in other_rows
        ):
            for later_row in other_rows:
                if later_row.version <= target_row.version:
                    continue
                if (later_row.source_label or "").strip() == deleted_label:
                    continue
                orig_eps = list(later_row.endpoints or [])
                kept_eps = [
                    ep
                    for ep in orig_eps
                    if not (
                        isinstance(ep.get("source_files"), list)
                        and ep["source_files"]
                        and {str(f).strip() for f in ep["source_files"] if str(f).strip()}
                        == {deleted_label}
                    )
                ]
                if len(kept_eps) != len(orig_eps):
                    later_row.endpoints = kept_eps
                    later_row.endpoint_count = len(kept_eps)
                    later_row.pending_review_count = sum(
                        1 for ep in kept_eps if ep.get("review_status") == "needs_review"
                    )

        await self.session.delete(target_row)

        remaining_latest = max(other_rows, key=lambda r: r.version) if other_rows else None
        surviving_services: set[str] = (
            {str(ep.get("service_key") or "default") for ep in (remaining_latest.endpoints or [])}
            if remaining_latest is not None
            else set()
        )
        target_urls = list(
            (
                await self.session.scalars(
                    select(ProjectTargetUrl).where(ProjectTargetUrl.project_id == project_id)
                )
            ).all()
        )
        for t_row in target_urls:
            if not surviving_services or t_row.service_key not in surviving_services:
                await self.session.delete(t_row)

        await self.session.commit()

    async def diff_versions(
        self, project_id: str, from_version: int, to_version: int
    ) -> CatalogDiffSummary:
        """计算同一项目任意两版接口目录的实时差异与受影响用例数量。"""
        prev_cat = await self.get_catalog(project_id, from_version)
        curr_cat = await self.get_catalog(project_id, to_version)
        diff = diff_catalogs(
            prev_cat.endpoints,
            curr_cat.endpoints,
            from_version=from_version,
            to_version=to_version,
        )
        if diff.impacted_endpoint_keys:
            c_cnt, s_cnt = await self._count_impacted(project_id, diff.impacted_endpoint_keys)
            diff.impacted_case_count = c_cnt
            diff.impacted_scenario_count = s_cnt
        return diff

    async def confirm_endpoint(
        self, project_id: str, version: int, payload: EndpointConfirmRequest
    ) -> CatalogVersionDetail:
        """在指定目录版本内人工核对并确认待确认接口。"""
        await ProjectService(self.session).get_project(project_id)
        row = await self.session.scalar(
            select(ProjectCatalogVersion).where(
                ProjectCatalogVersion.project_id == project_id,
                ProjectCatalogVersion.version == version,
            )
        )
        if row is None:
            raise not_found("CatalogVersion")
        updated = False
        endpoints = []
        for item in row.endpoints or []:
            entry = dict(item)
            if entry.get("key") == payload.endpoint_key:
                entry["review_status"] = payload.review_status
                if payload.summary is not None:
                    entry["summary"] = payload.summary
                if payload.tag is not None:
                    entry["tag"] = payload.tag
                    tags = list(entry.get("tags") or [])
                    if payload.tag not in tags:
                        tags.insert(0, payload.tag)
                    entry["tags"] = tags
                if payload.auth_required is not None:
                    entry["auth_required"] = payload.auth_required
                updated = True
            endpoints.append(entry)
        if not updated:
            raise not_found("CatalogEndpoint")
        row.endpoints = endpoints
        row.pending_review_count = sum(
            ep.get("review_status") == "needs_review" for ep in endpoints
        )
        await self.session.commit()
        await self.session.refresh(row)
        return CatalogVersionDetail.model_validate(row)

    async def list_project_overviews(
        self, limit: int = 50, offset: int = 0
    ) -> tuple[list[ProjectCardOverview], int]:
        """聚合首页项目卡片所需的接口数、最近目录版本、用例数与上次验收结论。"""
        projects = (
            await self.session.scalars(
                select(Project)
                .order_by(Project.created_at.desc(), Project.id)
                .limit(limit)
                .offset(offset)
            )
        ).all()
        total = int(await self.session.scalar(select(func.count()).select_from(Project)) or 0)
        if not projects:
            return [], total

        project_ids = [p.id for p in projects]

        # Latest catalog per project (column projection avoids loading large endpoints JSON blobs)
        all_catalogs = (
            await self.session.execute(
                select(
                    ProjectCatalogVersion.project_id,
                    ProjectCatalogVersion.version,
                    ProjectCatalogVersion.endpoint_count,
                    ProjectCatalogVersion.pending_review_count,
                    ProjectCatalogVersion.title,
                    ProjectCatalogVersion.source_type,
                    ProjectCatalogVersion.created_at,
                )
                .where(ProjectCatalogVersion.project_id.in_(project_ids))
                .order_by(ProjectCatalogVersion.project_id, ProjectCatalogVersion.version.desc())
            )
        ).all()
        latest_cat_by_project: dict[str, Any] = {}
        for row in all_catalogs:
            if row.project_id not in latest_cat_by_project:
                latest_cat_by_project[row.project_id] = row

        # Environment counts
        env_rows = (
            await self.session.execute(
                select(Environment.project_id, func.count())
                .where(Environment.project_id.in_(project_ids))
                .group_by(Environment.project_id)
            )
        ).all()
        env_counts = {pid: int(cnt) for pid, cnt in env_rows}

        # Case counts (total, approved, needs_review) via SQL aggregation
        case_rows = (
            await self.session.execute(
                select(
                    ProjectCase.project_id,
                    func.count(),
                    func.sum(case((ProjectCase.approval_status == "approved", 1), else_=0)),
                    func.sum(case((ProjectCase.needs_review.is_(True), 1), else_=0)),
                )
                .where(ProjectCase.project_id.in_(project_ids))
                .group_by(ProjectCase.project_id)
            )
        ).all()
        case_stats: dict[str, list[int]] = {
            pid: [int(tot or 0), int(app_cnt or 0), int(rev_cnt or 0)]
            for pid, tot, app_cnt, rev_cnt in case_rows
        }

        # Scenario counts
        sc_rows = (
            await self.session.execute(
                select(ProjectScenario.project_id, func.count())
                .where(ProjectScenario.project_id.in_(project_ids))
                .group_by(ProjectScenario.project_id)
            )
        ).all()
        sc_counts = {pid: int(cnt) for pid, cnt in sc_rows}

        # Acceptance runs summary per project (scalar columns only; skips frozen_config/events JSON)
        run_rows = (
            await self.session.execute(
                select(
                    AcceptanceRun.project_id,
                    AcceptanceRun.id,
                    AcceptanceRun.status,
                    AcceptanceRun.verdict,
                    AcceptanceRun.created_at,
                    AcceptanceRun.ended_at,
                )
                .where(AcceptanceRun.project_id.in_(project_ids))
                .order_by(AcceptanceRun.created_at.desc(), AcceptanceRun.id.desc())
            )
        ).all()
        run_count_by_project: dict[str, int] = {}
        latest_run_by_project: dict[str, Any] = {}
        for run in run_rows:
            run_count_by_project[run.project_id] = run_count_by_project.get(run.project_id, 0) + 1
            if run.project_id not in latest_run_by_project:
                latest_run_by_project[run.project_id] = run

        # Target URL counts per project (scalar columns only)
        target_rows = (
            await self.session.execute(
                select(ProjectTargetUrl.project_id, ProjectTargetUrl.base_url).where(
                    ProjectTargetUrl.project_id.in_(project_ids)
                )
            )
        ).all()
        target_stats: dict[str, list[int]] = {pid: [0, 0] for pid in project_ids}
        for pid, base_url in target_rows:
            bucket = target_stats[pid]
            bucket[0] += 1
            if not (base_url or "").strip():
                bucket[1] += 1

        overviews: list[ProjectCardOverview] = []
        for proj in projects:
            cat = latest_cat_by_project.get(proj.id)
            last_run = latest_run_by_project.get(proj.id)
            c_total, c_approved, c_review = case_stats.get(proj.id, [0, 0, 0])
            t_total, t_unbound = target_stats.get(proj.id, [0, 0])
            verdict = "none"
            if last_run is not None:
                if last_run.status in {"queued", "running"}:
                    verdict = "running"
                else:
                    verdict = last_run.verdict or "pending"
            overviews.append(
                ProjectCardOverview(
                    id=proj.id,
                    name=proj.name,
                    description=proj.description,
                    created_at=proj.created_at,
                    endpoint_count=cat.endpoint_count if cat else 0,
                    pending_endpoints_count=cat.pending_review_count if cat else 0,
                    latest_catalog_version=cat.version if cat else None,
                    latest_catalog_title=cat.title if cat else "",
                    latest_source_type=cat.source_type if cat else None,
                    latest_imported_at=cat.created_at if cat else None,
                    environments_count=env_counts.get(proj.id, 0),
                    cases_count=c_total,
                    approved_cases_count=c_approved,
                    needs_review_cases_count=c_review,
                    scenarios_count=sc_counts.get(proj.id, 0),
                    acceptance_runs_count=run_count_by_project.get(proj.id, 0),
                    last_acceptance_run_id=last_run.id if last_run else None,
                    last_acceptance_verdict=verdict,
                    last_acceptance_status=last_run.status if last_run else None,
                    last_acceptance_at=(
                        (last_run.ended_at or last_run.created_at) if last_run else None
                    ),
                    target_urls_count=t_total,
                    unbound_targets_count=t_unbound,
                )
            )
        return overviews, total

    def _count_endpoints_for_service(
        self, endpoints: list[dict[str, Any]], service_key: str
    ) -> int:
        if not endpoints:
            return 0
        exact = sum(1 for ep in endpoints if (ep.get("service_key") or "default") == service_key)
        if exact > 0:
            return exact
        distinct = {ep.get("service_key") or "default" for ep in endpoints}
        if len(distinct) == 1 and "default" in distinct:
            return len(endpoints)
        return 0

    def _serialize_target(
        self, row: ProjectTargetUrl, endpoints: list[dict[str, Any]]
    ) -> ProjectTargetUrlResponse:
        url = (row.base_url or "").strip() or None
        return ProjectTargetUrlResponse(
            id=row.id,
            project_id=row.project_id,
            service_key=row.service_key,
            service_name=row.service_name,
            label=row.label,
            base_url=url,
            bound=bool(url),
            selected=bool(row.selected and url),
            auth_ref=row.auth_ref,
            sort_order=row.sort_order,
            endpoint_count=self._count_endpoints_for_service(endpoints, row.service_key),
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    async def list_targets(self, project_id: str) -> list[ProjectTargetUrlResponse]:
        """列出项目下的全部服务目标 URL（若旧项目仅有 Environment 则自动补齐映射）。"""
        project = await ProjectService(self.session).get_project(project_id)
        latest = await self._latest_catalog_row(project_id)
        endpoints = list(latest.endpoints or []) if latest is not None else []
        rows = list(
            (
                await self.session.scalars(
                    select(ProjectTargetUrl)
                    .where(ProjectTargetUrl.project_id == project_id)
                    .order_by(ProjectTargetUrl.sort_order.asc(), ProjectTargetUrl.created_at.asc())
                )
            ).all()
        )
        if not rows and endpoints:
            # Seamlessly backfill from existing Environment rows or catalog services
            envs = list(
                (
                    await self.session.scalars(
                        select(Environment)
                        .where(Environment.project_id == project_id)
                        .order_by(Environment.created_at.asc())
                    )
                ).all()
            )
            now_ts = utc_now()
            created_any = False
            for idx, env in enumerate(envs):
                ver = await self.session.scalar(
                    select(EnvironmentVersion)
                    .where(
                        EnvironmentVersion.environment_id == env.id,
                        EnvironmentVersion.version == env.current_version,
                    )
                    .limit(1)
                )
                origin = (ver.origin if ver else "") or None
                t_row = ProjectTargetUrl(
                    id=new_id(),
                    project_id=project_id,
                    service_key="default",
                    service_name=project.name[:160],
                    label=env.name[:160],
                    base_url=origin,
                    selected=False,
                    auth_ref=ver.auth_ref if ver else None,
                    sort_order=idx,
                    created_at=now_ts,
                    updated_at=now_ts,
                )
                self.session.add(t_row)
                rows.append(t_row)
                created_any = True
            if not created_any and endpoints:
                seen_svcs: dict[str, str] = {}
                for ep in endpoints:
                    sk = str(ep.get("service_key") or "default")
                    sn = str(ep.get("service_name") or project.name or "默认服务")
                    seen_svcs.setdefault(sk, sn)
                for idx, (sk, sn) in enumerate(seen_svcs.items()):
                    t_row = ProjectTargetUrl(
                        id=new_id(),
                        project_id=project_id,
                        service_key=sk[:120],
                        service_name=sn[:160],
                        label=f"{sn} · 待绑定"[:160],
                        base_url=None,
                        selected=False,
                        sort_order=idx,
                        created_at=now_ts,
                        updated_at=now_ts,
                    )
                    self.session.add(t_row)
                    rows.append(t_row)
                    created_any = True
            if created_any:
                await self.session.commit()
        return [self._serialize_target(r, endpoints) for r in rows]

    async def create_target(
        self, project_id: str, payload: ProjectTargetUrlCreate
    ) -> ProjectTargetUrlResponse:
        """为项目添加一条服务目标 URL（支持同服务添加多个节点 URL 或新服务）。"""
        await ProjectService(self.session).get_project(project_id)
        latest = await self._latest_catalog_row(project_id)
        endpoints = list(latest.endpoints or []) if latest is not None else []
        existing_count = int(
            await self.session.scalar(
                select(func.count())
                .select_from(ProjectTargetUrl)
                .where(ProjectTargetUrl.project_id == project_id)
            )
            or 0
        )
        now_ts = utc_now()
        url = (payload.base_url or "").strip() or None
        row = ProjectTargetUrl(
            id=new_id(),
            project_id=project_id,
            service_key=payload.service_key.strip()[:120],
            service_name=payload.service_name.strip()[:160],
            label=payload.label.strip()[:160],
            base_url=url,
            selected=bool(payload.selected and url),
            auth_ref=payload.auth_ref.model_dump(mode="json") if payload.auth_ref else None,
            sort_order=existing_count,
            created_at=now_ts,
            updated_at=now_ts,
        )
        self.session.add(row)
        await self.session.commit()
        await self.session.refresh(row)
        return self._serialize_target(row, endpoints)

    async def update_target(
        self, project_id: str, target_id: str, payload: ProjectTargetUrlUpdate
    ) -> ProjectTargetUrlResponse:
        """绑定待绑定 URL、更新节点信息或切换勾选态。"""
        await ProjectService(self.session).get_project(project_id)
        row = await self.session.get(ProjectTargetUrl, target_id)
        if row is None or row.project_id != project_id:
            raise not_found("ProjectTargetUrl")
        if payload.service_key is not None:
            row.service_key = payload.service_key.strip()[:120]
        if payload.service_name is not None:
            row.service_name = payload.service_name.strip()[:160]
        if payload.label is not None:
            row.label = payload.label.strip()[:160]
        if payload.clear_base_url:
            row.base_url = None
            row.selected = False
        elif payload.base_url is not None:
            row.base_url = payload.base_url
            if row.label.endswith("· 待绑定"):
                row.label = f"{row.service_name} · 节点 1"[:160]
        if payload.auth_ref is not None:
            row.auth_ref = payload.auth_ref.model_dump(mode="json")
        if payload.selected is not None:
            if payload.selected and not (row.base_url or "").strip():
                raise ApiError(400, "target_url_unbound", "请先绑定运行基址后再勾选该目标 URL")
            row.selected = payload.selected
        row.updated_at = utc_now()
        await self.session.commit()
        await self.session.refresh(row)
        latest = await self._latest_catalog_row(project_id)
        endpoints = list(latest.endpoints or []) if latest is not None else []
        return self._serialize_target(row, endpoints)

    async def delete_target(self, project_id: str, target_id: str) -> None:
        """删除项目下指定目标 URL。"""
        await ProjectService(self.session).get_project(project_id)
        row = await self.session.get(ProjectTargetUrl, target_id)
        if row is None or row.project_id != project_id:
            raise not_found("ProjectTargetUrl")
        await self.session.delete(row)
        await self.session.commit()

    async def update_target_selection(
        self, project_id: str, payload: ProjectTargetUrlSelectionUpdate
    ) -> list[ProjectTargetUrlResponse]:
        """持久化项目工作台当前勾选的目标 URL 集合（未绑定 URL 不会被勾选）。"""
        await ProjectService(self.session).get_project(project_id)
        rows = list(
            (
                await self.session.scalars(
                    select(ProjectTargetUrl)
                    .where(ProjectTargetUrl.project_id == project_id)
                    .order_by(ProjectTargetUrl.sort_order.asc(), ProjectTargetUrl.created_at.asc())
                )
            ).all()
        )
        chosen = set(payload.selected_target_ids)
        now_ts = utc_now()
        for row in rows:
            is_bound = bool((row.base_url or "").strip())
            next_sel = is_bound and row.id in chosen
            if row.selected != next_sel:
                row.selected = next_sel
                row.updated_at = now_ts
        await self.session.commit()
        latest = await self._latest_catalog_row(project_id)
        endpoints = list(latest.endpoints or []) if latest is not None else []
        return [self._serialize_target(r, endpoints) for r in rows]

"""Pydantic contracts for API catalogs, multi-service target URLs, diffs, and project cards."""

from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, JsonValue, field_validator, model_validator

from api_agent.infrastructure.api import ApiInput, ApiModel, UtcDatetime
from api_agent.projects.schemas import AuthReference

CatalogSourceType = Literal["openapi", "source_scan", "merged"]
ReviewStatus = Literal["confirmed", "needs_review"]
CatalogMethod = Literal["GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE", "WEBSOCKET"]


def normalize_target_base_url(value: str | None) -> str | None:
    """校验并规范化目标服务基址（支持 http/https 与前缀路径，拒绝凭据/查询串/片段）。"""
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    try:
        parsed = urlsplit(cleaned)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        raise ValueError("must contain a valid HTTP(S) base URL") from None
    if parsed.netloc.endswith(":"):
        raise ValueError("must contain a valid HTTP(S) base URL")
    if (
        parsed.scheme not in {"http", "https"}
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in cleaned)
        or port == 0
    ):
        raise ValueError(
            "must be a valid HTTP(S) base URL without credentials, query, fragment, or controls"
        )
    path = parsed.path.rstrip("/")
    netloc = parsed.netloc
    return f"{parsed.scheme}://{netloc}{path}"


class CatalogParameter(ApiModel):
    """统一的接口参数定义（路径、查询、请求头或 Cookie）。"""

    name: str
    location: Literal["path", "query", "header", "cookie"]
    required: bool = False
    param_type: str = "string"
    description: str = ""
    example: JsonValue = None
    schema_definition: dict[str, JsonValue] = Field(default_factory=dict)


class CatalogResponseSpec(ApiModel):
    """统一的接口响应定义（状态码、媒体类型、Schema 与样例）。"""

    status: str = "200"
    description: str = ""
    content_type: str = "application/json"
    body_schema: dict[str, JsonValue] = Field(default_factory=dict)
    example: JsonValue = None


class CatalogEndpoint(ApiModel):
    """文档解析与源码扫描共用的一条规范接口目录记录。"""

    key: str
    method: CatalogMethod
    path: str
    service_key: str = "default"
    service_name: str = "默认服务"
    tag: str = "默认分组"
    tags: list[str] = Field(default_factory=list)
    summary: str = ""
    description: str = ""
    operation_id: str = ""
    protocol: Literal["http", "sse", "websocket"] = "http"
    parameters: list[CatalogParameter] = Field(default_factory=list)
    request_body_required: bool = False
    request_content_type: str = "application/json"
    request_schema: dict[str, JsonValue] = Field(default_factory=dict)
    request_example: JsonValue = None
    responses: list[CatalogResponseSpec] = Field(default_factory=list)
    auth_required: bool = False
    auth_schemes: list[str] = Field(default_factory=list)
    source_origin: CatalogSourceType = "openapi"
    source_files: list[str] = Field(default_factory=list)
    framework: str = ""
    review_status: ReviewStatus = "confirmed"
    warnings: list[str] = Field(default_factory=list)


class CatalogDiffItem(ApiModel):
    """版本差异中的单条接口变更记录。"""

    key: str
    method: str
    path: str
    tag: str = "默认分组"
    summary: str = ""
    change_type: Literal["added", "changed", "removed", "conflict", "needs_review"]
    breaking: bool = False
    changes: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class CatalogDiffSummary(ApiModel):
    """两版接口目录之间的结构化差异汇总。"""

    from_version: int | None = None
    to_version: int | None = None
    added_count: int = 0
    changed_count: int = 0
    removed_count: int = 0
    unchanged_count: int = 0
    conflict_count: int = 0
    needs_review_count: int = 0
    breaking_count: int = 0
    impacted_endpoint_keys: list[str] = Field(default_factory=list)
    impacted_case_count: int = 0
    impacted_scenario_count: int = 0
    items: list[CatalogDiffItem] = Field(default_factory=list)


class SecurityFinding(ApiModel):
    """源码静态安全防护检查项（脱敏相对路径与规则验证结论）。"""

    rule_id: str
    rule_name: str
    status: Literal["verified", "warning", "failed"]
    file: str = ""
    line: int | None = None
    detail: str


class DiscoveredServiceTarget(ApiModel):
    """导入解析阶段识别出的服务与候选目标基址条目。"""

    label: str = "默认节点"
    base_url: str | None = None


class DiscoveredService(ApiModel):
    """导入解析阶段识别出的逻辑服务（允许缺少运行基址以展示为「待绑定」）。"""

    service_key: str = "default"
    service_name: str = "默认服务"
    endpoint_count: int = 0
    targets: list[DiscoveredServiceTarget] = Field(default_factory=list)


class CatalogImportPreview(ApiModel):
    """导入确认前返回的完整预览结果（不写入数据库）。"""

    project_id: str | None = None
    suggested_project_name: str
    source_type: CatalogSourceType
    source_label: str
    source_sha256: str
    title: str
    server_url: str | None = None
    endpoint_count: int
    pending_review_count: int
    endpoints: list[CatalogEndpoint]
    discovered_services: list[DiscoveredService] = Field(default_factory=list)
    diff: CatalogDiffSummary
    warnings: list[str] = Field(default_factory=list)
    security_findings: list[SecurityFinding] = Field(default_factory=list)
    scan_stats: dict[str, JsonValue] = Field(default_factory=dict)


class OpenApiImportPreviewRequest(ApiInput):
    """OpenAPI / Swagger JSON 或 YAML 导入预览输入。"""

    project_id: str | None = None
    filename: str = Field(default="openapi.yaml", max_length=255)
    content: str = Field(min_length=1, max_length=2_000_000)


class OpenApiImportCommitRequest(OpenApiImportPreviewRequest):
    """确认生效 OpenAPI / Swagger 导入：可新建项目或追加到既有项目新版本。"""

    project_name: str | None = Field(default=None, min_length=1, max_length=80)
    project_description: str = Field(default="", max_length=500)
    confirmed_endpoint_keys: list[str] = Field(default_factory=list, max_length=1000)
    default_origin: str | None = Field(default=None, max_length=255)
    default_environment_name: str = Field(default="默认测试环境", min_length=1, max_length=80)
    merge_with_existing: bool = False

    @model_validator(mode="after")
    def require_target_project(self):
        """必须指定既有项目 ID 或提供新建项目名称。"""
        if not self.project_id and not self.project_name:
            raise ValueError("either project_id or project_name is required")
        return self


class SourceImportPreviewRequest(ApiInput):
    """本机项目目录扫描预览输入。"""

    project_id: str | None = None
    directory: str = Field(min_length=1, max_length=4096)
    enrich_with_agent: bool = False

    @field_validator("directory")
    @classmethod
    def check_directory(cls, value: str) -> str:
        """拒绝空字符与控制字符，具体路径合法性由扫描器校验。"""
        if any(ord(ch) < 32 for ch in value):
            raise ValueError("invalid_directory_path")
        return value


class SourceImportCommitRequest(SourceImportPreviewRequest):
    """确认生效源码扫描导入，生成新一版接口目录并标记受影响用例待复核。"""

    project_name: str | None = Field(default=None, min_length=1, max_length=80)
    project_description: str = Field(default="", max_length=500)
    confirmed_endpoint_keys: list[str] = Field(default_factory=list, max_length=1000)
    default_origin: str | None = Field(default=None, max_length=255)
    default_environment_name: str = Field(default="本地测试环境", min_length=1, max_length=80)
    merge_with_existing: bool = False

    @model_validator(mode="after")
    def require_target_project(self):
        """必须指定既有项目 ID 或提供新建项目名称。"""
        if not self.project_id and not self.project_name:
            raise ValueError("either project_id or project_name is required")
        return self


class EndpointConfirmRequest(ApiInput):
    """人工核对并确认待确认接口（可同步修正路径、标签、摘要或鉴权标记）。"""

    endpoint_key: str = Field(min_length=1, max_length=320)
    review_status: ReviewStatus = "confirmed"
    summary: str | None = Field(default=None, max_length=500)
    tag: str | None = Field(default=None, max_length=80)
    auth_required: bool | None = None


class CatalogVersionSummary(ApiModel):
    """接口目录版本摘要，供版本选择器与历史列表展示。"""

    id: str
    project_id: str
    version: int
    source_type: CatalogSourceType
    source_label: str
    source_sha256: str
    title: str
    server_url: str | None = None
    endpoint_count: int
    pending_review_count: int
    diff_summary: dict[str, JsonValue] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    created_at: UtcDatetime


class CatalogVersionDetail(CatalogVersionSummary):
    """接口目录版本完整详情，包含规范化接口清单与源码安全检查项。"""

    endpoints: list[CatalogEndpoint] = Field(default_factory=list)
    security_findings: list[SecurityFinding] = Field(default_factory=list)
    raw_meta: dict[str, JsonValue] = Field(default_factory=dict)


class PickDirectoryResponse(ApiModel):
    """本机目录选择器返回结果（用户取消时 cancelled=True）。"""

    cancelled: bool = False
    directory: str | None = None
    suggested_name: str | None = None


class ProjectCardOverview(ApiModel):
    """首页项目卡片所需的聚合摘要。"""

    id: str
    name: str
    description: str
    created_at: UtcDatetime
    endpoint_count: int = 0
    pending_endpoints_count: int = 0
    latest_catalog_version: int | None = None
    latest_catalog_title: str = ""
    latest_source_type: str | None = None
    latest_imported_at: UtcDatetime | None = None
    environments_count: int = 0
    cases_count: int = 0
    approved_cases_count: int = 0
    needs_review_cases_count: int = 0
    scenarios_count: int = 0
    acceptance_runs_count: int = 0
    last_acceptance_run_id: str | None = None
    last_acceptance_verdict: str = "none"
    last_acceptance_status: str | None = None
    last_acceptance_at: UtcDatetime | None = None
    target_urls_count: int = 0
    unbound_targets_count: int = 0


class ProjectTargetUrlCreate(ApiInput):
    """为项目新增一条服务目标 URL（支持同服务多节点或不同服务，允许空地址创建待绑定项）。"""

    service_key: str = Field(default="default", min_length=1, max_length=120)
    service_name: str = Field(default="默认服务", min_length=1, max_length=160)
    label: str = Field(default="节点 1", min_length=1, max_length=160)
    base_url: str | None = Field(default=None, max_length=500)
    selected: bool = False
    auth_ref: AuthReference | None = None

    @field_validator("base_url")
    @classmethod
    def check_base_url(cls, value: str | None) -> str | None:
        """校验并规范化目标服务基址（仅允许 http/https，去除尾斜杠与查询串）。"""
        return normalize_target_base_url(value)


class ProjectTargetUrlUpdate(ApiInput):
    """绑定待绑定 URL、更新节点名称/基址或调整勾选状态。"""

    service_key: str | None = Field(default=None, min_length=1, max_length=120)
    service_name: str | None = Field(default=None, min_length=1, max_length=160)
    label: str | None = Field(default=None, min_length=1, max_length=160)
    base_url: str | None = Field(default=None, max_length=500)
    clear_base_url: bool = False
    selected: bool | None = None
    auth_ref: AuthReference | None = None

    @field_validator("base_url")
    @classmethod
    def check_base_url(cls, value: str | None) -> str | None:
        """校验并规范化目标服务基址（仅允许 http/https，去除尾斜杠与查询串）。"""
        return normalize_target_base_url(value)


class ProjectTargetUrlSelectionUpdate(ApiInput):
    """批量保存项目工作台当前勾选的目标 URL ID 列表（下次打开自动恢复）。"""

    selected_target_ids: list[str] = Field(default_factory=list, max_length=100)


class ProjectTargetUrlResponse(ApiModel):
    """项目内目标 URL 公开视图（含绑定状态与匹配接口数）。"""

    id: str
    project_id: str
    service_key: str
    service_name: str
    label: str
    base_url: str | None = None
    bound: bool = False
    selected: bool = False
    auth_ref: dict[str, JsonValue] | None = None
    sort_order: int = 0
    endpoint_count: int = 0
    created_at: UtcDatetime
    updated_at: UtcDatetime

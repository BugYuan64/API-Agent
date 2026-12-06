"""Pydantic schemas for project cases, scenarios, try-run, test profiles, and acceptance runs."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, JsonValue, field_validator, model_validator

from api_agent.execution.schemas import Assertion, VariableExtract
from api_agent.infrastructure.api import ApiInput, ApiModel, UtcDatetime
from api_agent.projects.catalog_schemas import CatalogMethod
from api_agent.projects.schemas import ENVIRONMENT_VARIABLE

TestCategory = Literal[
    "functional",
    "validation",
    "exception",
    "auth",
    "security",
    "idempotency",
    "workflow",
    "performance",
    "dependency_fault",
    "compatibility",
]

ALL_TEST_CATEGORIES: tuple[TestCategory, ...] = (
    "functional",
    "validation",
    "exception",
    "auth",
    "security",
    "idempotency",
    "workflow",
    "performance",
    "dependency_fault",
    "compatibility",
)

TEST_CATEGORY_META: dict[TestCategory, dict[str, str]] = {
    "functional": {
        "label": "功能",
        "evidence": "HTTP 状态、响应结构、业务字段及写后回读/只读库验证",
    },
    "validation": {
        "label": "参数校验",
        "evidence": "缺参、null、空字符串、类型错误与边界值的字段级错误响应",
    },
    "exception": {
        "label": "异常处理",
        "evidence": "约定异常状态码/错误码格式与零堆栈/内部错误泄露检测",
    },
    "auth": {
        "label": "鉴权与权限",
        "evidence": "未登录、过期会话与多角色数据归属授权矩阵核验",
    },
    "security": {
        "label": "安全",
        "evidence": "源码参数绑定/输出编码防护检查与脱敏/限流固定回归",
    },
    "idempotency": {
        "label": "幂等与并发",
        "evidence": "隔离数据上的重复提交/并发竞争与最终业务状态一致性",
    },
    "workflow": {
        "label": "业务流程",
        "evidence": "多步骤变量提取与传递、隔离会话及前置失败影响标注",
    },
    "performance": {
        "label": "性能",
        "evidence": "分档并发实测 P95/P99、吞吐、错误率、稳态漂移与最高达标档位",
    },
    "dependency_fault": {
        "label": "依赖故障",
        "evidence": "受控依赖替身延迟/超时/错误下的重试次数与降级结果",
    },
    "compatibility": {
        "label": "兼容与回归",
        "evidence": "旧版契约差异检测与基线已批准用例在新版本复跑",
    },
}

ApprovalStatus = Literal["draft", "approved", "archived"]
CaseBasis = Literal["manual", "contract", "inferred"]
VerdictStatus = Literal["pending", "passed", "failed", "insufficient_evidence"]


class CaseRequestSpec(ApiInput):
    """单条项目用例或场景步骤的可执行请求规格（兼容 HTTP RequestCase 与 WebSocket 长连接探针）。"""

    method: CatalogMethod
    protocol: Literal["http", "sse", "websocket"] = "http"
    path: str = Field(min_length=1, max_length=500)
    query: dict[str, str] = Field(default_factory=dict, max_length=40)
    headers: dict[str, str] = Field(default_factory=dict, max_length=20)
    body: JsonValue = None
    messages: list[str] = Field(default_factory=list, max_length=20)
    subprotocols: list[str] = Field(default_factory=list, max_length=5)
    expect_handshake_status: int | None = Field(default=None, ge=100, le=599)
    ws_max_duration_ms: int = Field(default=2500, ge=500, le=30_000)
    assertions: list[Assertion] = Field(default_factory=list, max_length=25)
    extract: list[VariableExtract] = Field(default_factory=list, max_length=15)
    depends_on: list[str] = Field(default_factory=list, max_length=15)
    always_run: bool = False
    auth_mode: Literal["inherit_env", "none", "profile"] = "inherit_env"
    auth_profile_name: str | None = Field(default=None, max_length=80)
    check_no_stacktrace: bool = False
    expected_error_fields: list[str] = Field(default_factory=list, max_length=20)
    concurrency: int = Field(default=1, ge=1, le=20)
    repeat_count: int = Field(default=1, ge=1, le=10)
    readback_path: str | None = Field(default=None, max_length=500)
    readback_pointer: str | None = Field(default=None, max_length=250)
    readback_expected: JsonValue = None

    @field_validator("path")
    @classmethod
    def check_path(cls, value: str) -> str:
        """校验用例路径必须是以 ``/`` 开头的相对路径，拒绝控制字符或跨主机 URL。"""
        if not value.startswith("/") or value.startswith("//") or any(ord(ch) < 32 for ch in value):
            raise ValueError("path must be a relative path starting with /")
        return value

    @field_validator("readback_path")
    @classmethod
    def check_readback_path(cls, value: str | None) -> str | None:
        """校验可选回读路径必须以单个 ``/`` 开头且不含空白或控制字符，防止主机混淆 SSRF。"""
        if value is None or value == "":
            return None
        if (
            not value.startswith("/")
            or value.startswith("//")
            or any(ch.isspace() or ord(ch) < 32 for ch in value)
        ):
            raise ValueError("readback_path must be a relative path starting with /")
        return value


class ProjectCaseCreate(ApiInput):
    """创建归属于项目接口的测试用例（自动生成 v1 快照）。"""

    endpoint_key: str = Field(min_length=3, max_length=320)
    catalog_version_id: str | None = None
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=2000)
    category: TestCategory = "functional"
    approval_status: ApprovalStatus = "approved"
    basis: CaseBasis = "manual"
    rationale: str = Field(default="", max_length=2000)
    source_quote: str | None = Field(default=None, max_length=1000)
    request_spec: CaseRequestSpec
    tags: list[str] = Field(default_factory=list, max_length=20)


class ProjectCaseUpdate(ApiInput):
    """编辑测试用例：每次有效修改递增版本号并追加历史快照，不改写旧验收报告。"""

    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    category: TestCategory | None = None
    approval_status: ApprovalStatus | None = None
    rationale: str | None = Field(default=None, max_length=2000)
    needs_review: bool | None = None
    review_reason: str | None = Field(default=None, max_length=500)
    request_spec: CaseRequestSpec | None = None
    tags: list[str] | None = Field(default=None, max_length=20)


class CaseApproveRequest(ApiInput):
    """审核用例草稿或确认已变更用例完成复核。"""

    approval_status: ApprovalStatus = "approved"
    clear_needs_review: bool = True


class ProjectCaseResponse(ApiModel):
    """项目用例公开视图（脱敏，不含任何明文环境凭据）。"""

    id: str
    project_id: str
    catalog_version_id: str | None = None
    endpoint_key: str
    name: str
    description: str
    category: TestCategory
    approval_status: ApprovalStatus
    basis: CaseBasis
    rationale: str
    source_quote: str | None = None
    version: int
    needs_review: bool
    review_reason: str
    request_spec: dict[str, JsonValue]
    tags: list[str]
    created_at: UtcDatetime
    updated_at: UtcDatetime


class ProjectCaseVersionResponse(ApiModel):
    """用例的不可变历史版本记录。"""

    id: str
    case_id: str
    version: int
    name: str
    category: TestCategory
    approval_status: ApprovalStatus
    basis: CaseBasis
    rationale: str
    request_spec: dict[str, JsonValue]
    created_at: UtcDatetime


class ScenarioStepSpec(ApiInput):
    """业务场景中的单个编排步骤，支持引用前序步骤提取的变量。"""

    step_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    name: str = Field(min_length=1, max_length=160)
    endpoint_key: str = Field(min_length=3, max_length=320)
    request_spec: CaseRequestSpec


class ProjectScenarioCreate(ApiInput):
    """创建多步骤业务场景。"""

    catalog_version_id: str | None = None
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=2000)
    categories: list[TestCategory] = Field(default_factory=lambda: ["workflow"], max_length=10)
    variables: dict[str, str | int | float | bool] = Field(default_factory=dict, max_length=30)
    steps: list[ScenarioStepSpec] = Field(min_length=1, max_length=30)


class ProjectScenarioUpdate(ApiInput):
    """更新业务场景并追加不可变历史版本。"""

    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    categories: list[TestCategory] | None = Field(default=None, max_length=10)
    needs_review: bool | None = None
    review_reason: str | None = Field(default=None, max_length=500)
    variables: dict[str, str | int | float | bool] | None = Field(default=None, max_length=30)
    steps: list[ScenarioStepSpec] | None = Field(default=None, min_length=1, max_length=30)


class ProjectScenarioResponse(ApiModel):
    """业务场景公开详情。"""

    id: str
    project_id: str
    catalog_version_id: str | None = None
    name: str
    description: str
    categories: list[str]
    version: int
    needs_review: bool
    review_reason: str
    variables: dict[str, JsonValue]
    steps: list[dict[str, JsonValue]]
    created_at: UtcDatetime
    updated_at: UtcDatetime


class ProjectScenarioVersionResponse(ApiModel):
    """业务场景的不可变历史版本快照。"""

    id: str
    scenario_id: str
    version: int
    name: str
    categories: list[str]
    variables: dict[str, JsonValue]
    steps: list[dict[str, JsonValue]]
    created_at: UtcDatetime


class DraftGenerateRequest(ApiInput):
    """为指定接口生成确定性测试数据及可选 Agent 业务用例草稿。"""

    catalog_version: int | None = Field(default=None, ge=1)
    endpoint_keys: list[str] = Field(min_length=1, max_length=20)
    categories: list[TestCategory] = Field(
        default_factory=lambda: ["functional", "validation", "exception"],
        min_length=1,
        max_length=10,
    )
    use_agent: bool = True
    save_as_drafts: bool = True


class DraftGenerateResponse(ApiModel):
    """数据与用例草稿生成结果（含确定性数据矩阵与已保存/待确认草稿）。"""

    used_agent: bool = False
    warnings: list[str] = Field(default_factory=list)
    data_samples: dict[str, dict[str, JsonValue]] = Field(default_factory=dict)
    drafts: list[ProjectCaseResponse] = Field(default_factory=list)


class TryRunRequest(ApiInput):
    """工作台即时试跑输入：支持单个接口请求或完整业务场景，不污染正式验收报告。"""

    mode: Literal["endpoint", "scenario"] = "endpoint"
    environment_id: str | None = None
    origin_override: str | None = Field(default=None, max_length=255)
    engine: Literal["native", "postman"] = "native"
    timeout_ms: int = Field(default=15_000, ge=100, le=120_000)
    request_spec: CaseRequestSpec | None = None
    scenario_id: str | None = None
    scenario_steps: list[ScenarioStepSpec] | None = None
    variables: dict[str, str | int | float | bool] = Field(default_factory=dict, max_length=30)
    runtime_headers: dict[str, str] = Field(default_factory=dict, max_length=10)

    @model_validator(mode="after")
    def validate_mode(self):
        """校验单点试跑与场景试跑各自必需的入参字段。"""
        if self.mode == "endpoint" and self.request_spec is None:
            raise ValueError("request_spec is required when mode='endpoint'")
        if self.mode == "scenario" and not self.scenario_id and not self.scenario_steps:
            raise ValueError("scenario_id or scenario_steps is required when mode='scenario'")
        return self


class TryRunResponse(ApiModel):
    """试跑即时响应（含原样响应、断言判定、提取变量及异常泄露检测提示）。"""

    mode: Literal["endpoint", "scenario"]
    status: str
    origin: str
    engine: str
    duration_ms: float
    executions: list[dict[str, JsonValue]]
    stacktrace_leaks: list[str] = Field(default_factory=list)
    error_kind: str | None = None


class AuthMatrixRole(ApiInput):
    """鉴权矩阵中的一个测试身份（仅引用环境变量名或显式声明无凭据/过期凭据）。"""

    name: str = Field(min_length=1, max_length=64)
    role_kind: Literal["unauthenticated", "expired", "role_a", "role_b", "custom"] = "role_a"
    auth_kind: Literal["none", "bearer", "header", "api_key"] = "bearer"
    env_var: str | None = Field(default=None, max_length=120)
    header_name: str | None = Field(default=None, max_length=100)
    expected_status: int = Field(default=200, ge=100, le=599)
    ownership_note: str = Field(default="", max_length=300)

    @field_validator("env_var")
    @classmethod
    def check_env_var(cls, value: str | None) -> str | None:
        """仅允许填写合法环境变量名，严禁在配置中直接写入凭据值。"""
        if value is not None and value != "" and not ENVIRONMENT_VARIABLE.fullmatch(value):
            raise ValueError("env_var must be a valid environment variable name")
        return value or None


class DbValidatorSpec(ApiInput):
    """预配置的只读数据库/回读验证器（严格只允许 SELECT 只读 SQL 或只读 HTTP 查询）。"""

    name: str = Field(min_length=1, max_length=120)
    endpoint_key: str = Field(default="*", max_length=320)
    kind: Literal["sqlite_readonly", "http_readback"] = "http_readback"
    sqlite_path: str | None = Field(default=None, max_length=1000)
    query_sql: str | None = Field(default=None, max_length=1000)
    readback_path: str | None = Field(default=None, max_length=500)
    pointer: str = Field(default="", max_length=250)
    expected_value: JsonValue = None

    @field_validator("readback_path")
    @classmethod
    def check_readback_path(cls, value: str | None) -> str | None:
        """校验回读路径为单个 ``/`` 开头的相对路径，防止主机拼接混淆。"""
        if value is None or value == "":
            return None
        if (
            not value.startswith("/")
            or value.startswith("//")
            or any(ch.isspace() or ord(ch) < 32 for ch in value)
        ):
            raise ValueError("readback_path must be a relative path starting with /")
        return value


class FaultStubSpec(ApiInput):
    """依赖故障替身场景配置（模拟延迟、超时或上游错误并核对重试/降级）。"""

    name: str = Field(min_length=1, max_length=120)
    endpoint_key: str = Field(min_length=3, max_length=320)
    fault_type: Literal["delay", "timeout", "http_error"] = "delay"
    inject_headers: dict[str, str] = Field(default_factory=dict, max_length=10)
    expected_status: int = Field(default=503, ge=100, le=599)
    max_latency_ms: float = Field(default=5000.0, ge=50, le=60_000)
    expected_degraded_pointer: str | None = Field(default=None, max_length=250)
    expected_degraded_value: JsonValue = None
    expected_retry_count: int | None = Field(default=None, ge=0, le=10)


class PerfConfigSpec(ApiInput):
    """性能与首访基线配置。"""

    tiers: list[int] = Field(default_factory=lambda: [2, 5, 10], min_length=1, max_length=6)
    requests_per_tier: int = Field(default=12, ge=2, le=200)
    max_p95_ms: float = Field(default=800.0, ge=10, le=60_000)
    max_p99_ms: float = Field(default=1500.0, ge=10, le=60_000)
    max_error_rate: float = Field(default=0.05, ge=0.0, le=1.0)
    min_rps: float = Field(default=1.0, ge=0.1, le=100_000)
    browser_check_url: str | None = Field(default=None, max_length=500)


class SecurityRulesSpec(ApiInput):
    """安全防护回归规则配置。"""

    forbidden_response_fields: list[str] = Field(
        default_factory=lambda: ["password", "passwordHash", "secret", "privateKey"],
        max_length=30,
    )
    rate_limit_endpoint_key: str | None = Field(default=None, max_length=320)
    rate_limit_burst: int = Field(default=6, ge=2, le=30)
    expect_rate_limit_status: int = Field(default=429, ge=200, le=599)


class ProjectTestProfileUpdate(ApiInput):
    """更新项目在指定环境下的扩展测试配置（鉴权矩阵、只读库验证器、依赖替身、性能与安全）。"""

    environment_id: str | None = None
    auth_matrix: list[AuthMatrixRole] = Field(default_factory=list, max_length=12)
    db_validators: list[DbValidatorSpec] = Field(default_factory=list, max_length=20)
    fault_stubs: list[FaultStubSpec] = Field(default_factory=list, max_length=20)
    perf_config: PerfConfigSpec = Field(default_factory=PerfConfigSpec)
    security_rules: SecurityRulesSpec = Field(default_factory=SecurityRulesSpec)


class ProjectTestProfileResponse(ApiModel):
    """项目扩展测试配置公开视图。"""

    id: str | None = None
    project_id: str
    environment_id: str | None = None
    auth_matrix: list[dict[str, JsonValue]] = Field(default_factory=list)
    db_validators: list[dict[str, JsonValue]] = Field(default_factory=list)
    fault_stubs: list[dict[str, JsonValue]] = Field(default_factory=list)
    perf_config: dict[str, JsonValue] = Field(default_factory=dict)
    security_rules: dict[str, JsonValue] = Field(default_factory=dict)
    updated_at: UtcDatetime | None = None


class AcceptancePassCriteria(ApiInput):
    """验收任务的冻结通过条件与性能/错误率阈值。"""

    require_all_required_categories: bool = True
    max_failed_assertions: int = Field(default=0, ge=0, le=1000)
    max_p95_ms: float = Field(default=800.0, ge=10, le=60_000)
    max_p99_ms: float = Field(default=1500.0, ge=10, le=60_000)
    max_error_rate: float = Field(default=0.05, ge=0.0, le=1.0)
    forbid_stacktrace_leak: bool = True


class AcceptanceBudget(ApiInput):
    """多轮自动补测预算与安全开关。"""

    max_rounds: int = Field(default=3, ge=1, le=10)
    max_target_requests: int = Field(default=60, ge=1, le=500)
    max_model_calls: int = Field(default=6, ge=0, le=30)
    wall_time_seconds: float = Field(default=180.0, ge=5.0, le=900.0)
    allow_mutating_followups: bool = False
    enable_agent_followups: bool = True


class AcceptanceRunCreate(ApiInput):
    """新建冻结验收或项目多 URL 批量测试任务的完整入参。"""

    name: str = Field(default="", max_length=180)
    catalog_version: int | None = Field(default=None, ge=1)
    baseline_catalog_version: int | None = Field(default=None, ge=1)
    environment_id: str | None = None
    target_url_ids: list[str] = Field(default_factory=list, max_length=50)
    skill_ids: list[str] | None = Field(default=None, max_length=30)
    auto_generate_cases: bool = True
    endpoint_keys: list[str] = Field(default_factory=list, max_length=100)
    selected_endpoints_by_url: dict[str, list[str]] = Field(default_factory=dict)
    user_instruction: str = Field(default="", max_length=2000)
    subagent_report: dict[str, JsonValue] | None = None
    case_ids: list[str] = Field(default_factory=list, max_length=200)
    scenario_ids: list[str] = Field(default_factory=list, max_length=50)
    categories: list[TestCategory] = Field(
        default_factory=lambda: ["functional", "validation", "exception"],
        min_length=1,
        max_length=10,
    )
    required_categories: list[TestCategory] = Field(
        default_factory=lambda: ["functional"],
        max_length=10,
    )
    engine: Literal["native", "postman"] = "native"
    pass_criteria: AcceptancePassCriteria = Field(default_factory=AcceptancePassCriteria)
    budget: AcceptanceBudget = Field(default_factory=AcceptanceBudget)
    perf_override: PerfConfigSpec | None = None
    allow_writes: bool = False

    @model_validator(mode="after")
    def require_environment_or_targets(self):
        """确保验收运行至少指定一个目标 URL 节点或已配置的运行环境。"""
        if not self.environment_id and not self.target_url_ids:
            raise ValueError("either target_url_ids or environment_id is required")
        return self


class AcceptanceRerunRequest(ApiInput):
    """以既有验收配置在相同或最新目录版本上复跑回归。"""

    catalog_version: int | None = Field(default=None, ge=1)
    environment_id: str | None = None
    target_url_ids: list[str] | None = Field(default=None, max_length=50)
    name: str = Field(default="", max_length=180)


class AcceptanceEvidenceResponse(ApiModel):
    """单条可追溯断言证据（精确关联目标 URL、服务、接口、用例版本与轮次）。"""

    id: str
    run_id: str
    round_index: int
    evidence_key: str
    target_url_id: str | None = None
    target_url: str = ""
    service_key: str = ""
    service_name: str = ""
    target_label: str = ""
    target_type: str
    target_key: str
    category: str
    case_id: str
    case_version: int
    case_name: str
    assertion_index: int | None = None
    kind: str
    pointer: str
    expected: JsonValue = None
    actual: JsonValue = None
    actual_present: bool
    actual_type: str | None = None
    passed: bool | None = None
    http_status: int | None = None
    latency_ms: float | None = None
    error_kind: str | None = None
    message: str
    created_at: UtcDatetime


class AcceptanceRoundResponse(ApiModel):
    """单轮执行快照与诊断补测记录。"""

    id: str
    run_id: str
    round_index: int
    kind: str
    trigger_reason: str
    target_expectation: str
    status: str
    plan_snapshot: dict[str, JsonValue]
    executions: list[dict[str, JsonValue]]
    diagnosis: dict[str, JsonValue] | None = None
    adaptation: dict[str, JsonValue] | None = None
    duration_ms: float
    created_at: UtcDatetime


class AcceptanceRunSummary(ApiModel):
    """验收任务列表摘要（支持跨项目历史栏展示与逐 URL/Skill 概览）。"""

    id: str
    project_id: str
    project_name: str = ""
    name: str
    catalog_version: int
    baseline_catalog_version: int | None = None
    environment_id: str | None = None
    environment_name: str
    environment_version: int
    engine: str
    status: str
    verdict: str
    stop_reason: str | None = None
    categories: list[str]
    required_categories: list[str]
    summary_metrics: dict[str, JsonValue]
    url_summaries: list[dict[str, JsonValue]] = Field(default_factory=list)
    applied_skills: list[dict[str, JsonValue]] = Field(default_factory=list)
    duration_ms: float
    created_at: UtcDatetime
    started_at: UtcDatetime | None = None
    ended_at: UtcDatetime | None = None


class AcceptanceRunDetail(AcceptanceRunSummary):
    """完整验收报告（含冻结配置、覆盖矩阵、缺失证据、轮次轨迹与 Agent 解读）。"""

    frozen_config: dict[str, JsonValue]
    coverage_matrix: list[dict[str, JsonValue]]
    missing_evidence: list[dict[str, JsonValue]]
    performance_report: dict[str, JsonValue] | None = None
    compatibility_report: dict[str, JsonValue] | None = None
    security_report: dict[str, JsonValue] | None = None
    commentary: dict[str, JsonValue] | None = None
    budget_usage: dict[str, JsonValue]
    events: list[dict[str, JsonValue]]
    rounds: list[AcceptanceRoundResponse] = Field(default_factory=list)
    evidence: list[AcceptanceEvidenceResponse] = Field(default_factory=list)

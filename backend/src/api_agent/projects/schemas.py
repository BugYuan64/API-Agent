"""项目与环境管理接口数据契约（Pydantic 校验模型）。

职责：定义项目、运行环境（含版本与回滚）、项目级测试账号配置及工作台「单独测试」本机鉴权预填的输入输出模型。
边界：环境鉴权配置仅接受环境变量名引用；测试账号列表/摘要响应绝不回传明文密码与真实 Token；
单独测试鉴权响应（SoloTestAuthResponse）仅限本机同源浏览器单次内存预填使用，绝不落盘历史。
"""

import re
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator

from api_agent.infrastructure.api import ApiInput, ApiModel, UtcDatetime
from api_agent.infrastructure.targets import HEADER_NAME, RESERVED_HEADERS

HTTP_METHODS = {"GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"}
PATH_TEMPLATE = re.compile(
    r"^/(?:[A-Za-z0-9._~-]+|\{[A-Za-z_][A-Za-z0-9_]*\})"
    r"(?:/(?:[A-Za-z0-9._~-]+|\{[A-Za-z_][A-Za-z0-9_]*\}))*/?$"
)
ENVIRONMENT_VARIABLE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
SENSITIVE_POINTER = re.compile(r"^/(?:[^/~]|~[01])+(?:/(?:[^/~]|~[01])*)*$")


class ProjectCreate(ApiInput):
    """创建项目的名称与说明；限制长度，沿用管理输入的未知字段拒绝规则。"""

    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)


class ProjectUpdate(ApiInput):
    """更新项目名称或说明；至少提供一个待修改字段，沿用未知字段拒绝规则。"""

    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def require_field(self):
        """禁止空更新载荷，避免无意义的写操作。"""
        if self.name is None and self.description is None:
            raise ValueError("at least one of name or description must be provided")
        return self


class ProjectResponse(ApiModel):
    """项目公开元信息，不包含环境凭据或运行证据。"""

    id: str
    name: str
    description: str
    created_at: UtcDatetime


class AuthReference(ApiInput):
    """指向凭据的“引用”，只存变量名，绝不存凭据值。

    作用：让环境配置能声明“用哪个环境变量做鉴权”，而不把 token 写进数据库或响应。
    实现：``kind`` 决定注入方式（bearer / api_key / header），``env_var`` 是变量名，
    ``header_name`` 是自定义头名；三者由下面三个校验函数约束成合法组合。
    """

    kind: Literal["bearer", "api_key", "header"]
    env_var: str
    header_name: str | None = None

    @field_validator("env_var")
    @classmethod
    def validate_env_var(cls, value: str) -> str:
        """校验 ``env_var`` 只能是环境变量名。

        实现：用 ``[A-Za-z_][A-Za-z0-9_]*`` 全匹配；
        这样可以挡住把 ``sk-xxx`` 这种真实密钥误填进来的情况（含连字符、长度过长都会失败）。
        """
        if not ENVIRONMENT_VARIABLE.fullmatch(value):
            raise ValueError("must name an environment variable, not contain a credential value")
        return value

    @field_validator("header_name")
    @classmethod
    def validate_header(cls, value: str | None) -> str | None:
        """校验自定义头名符合 RFC 7230 的 token 字符集。

        实现：用 ``[!#$%&'*+.^_`|~0-9A-Za-z-]+`` 全匹配；
        None 直接放过（bearer 场景不需要头名）。
        """
        if value is not None and not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", value):
            raise ValueError("must be a valid HTTP header name")
        return value

    @model_validator(mode="after")
    def validate_kind(self):
        """校验 ``kind`` 与 ``header_name`` 的组合是否自洽。

        实现：在字段级校验之后统一检查三条规则——
        bearer 固定用 Authorization，传 header_name 视为矛盾；
        api_key/header 必须有 header_name；
        任何情况下都不允许覆盖 ``Host``（否则会改变请求目标）。
        """
        if self.kind == "bearer" and self.header_name is not None:
            raise ValueError("bearer authentication uses Authorization and takes no header_name")
        if self.kind != "bearer" and self.header_name is None:
            raise ValueError("api_key and header authentication require header_name")
        if self.header_name and self.header_name.lower() == "host":
            raise ValueError("host cannot be overridden by target authentication")
        return self


class ReplayPolicy(ApiInput):
    """失败后是否允许重放请求的策略开关。

    作用：真实请求可能产生副作用（如创建订单），默认应当禁止重放，
    需要显式开启才允许；非幂等方法还要额外再加一层开关（见 ``validate_replay``）。
    实现：两个布尔开关，默认都为 False，即最保守的配置。
    """

    allow_replay: bool = False
    allow_non_idempotent: bool = False


class EnvironmentInput(ApiInput):
    """环境配置的公共字段与校验（创建和更新都复用它）。

    作用：把“这个环境允许打哪些 origin / 方法 / 路径，用哪个凭据引用”这套
    白名单规则集中在一处，创建与更新走同一套约束。
    实现：字段级校验函数各自负责 origin 形态、方法集合、路径模板、敏感字段指针；
    模型级校验负责跨字段的依赖关系（如 allow_non_idempotent 依赖 allow_replay）。
    """

    origin: str
    allowed_methods: list[str] = Field(min_length=1, max_length=7)
    path_templates: list[str] = Field(min_length=1, max_length=100)
    auth_ref: AuthReference | None = None
    replay_policy: ReplayPolicy = Field(default_factory=ReplayPolicy)
    sensitive_field_rules: list[str] = Field(default_factory=list, max_length=100)

    @field_validator("origin")
    @classmethod
    def validate_origin(cls, value: str) -> str:
        """校验 origin 是纯 HTTP(S) 源，并去掉末尾斜杠。

        实现：``urlsplit`` 解析后逐项排除——非 http/https、无主机名、
        含账号密码、带路径/查询串/片段、含空白或控制字符、端口为 0。
        最后 ``rstrip("/")`` 统一形态，避免 ``http://x`` 与 ``http://x/`` 被当成两个源。
        """
        try:
            parsed = urlsplit(value)
            hostname = parsed.hostname
            port = parsed.port
        except ValueError:
            raise ValueError("must contain a valid HTTP(S) origin and port") from None
        if (
            parsed.scheme not in {"http", "https"}
            or not hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
            or any(char.isspace() or ord(char) < 32 for char in value)
            or port == 0
        ):
            raise ValueError(
                "must be an HTTP(S) origin without credentials, path, query or fragment"
            )
        return value.rstrip("/")

    @field_validator("allowed_methods")
    @classmethod
    def validate_methods(cls, values: list[str]) -> list[str]:
        """把 HTTP 方法统一大写、去重校验并排序。

        实现：先 ``upper()`` 归一化（避免 get/GET 被当作两种），
        再检查全部属于 ``HTTP_METHODS`` 且无重复，最后排序——
        排序让同一份配置无论书写顺序如何都得到相同输出，便于比较与断言。
        """
        methods = [value.upper() for value in values]
        if any(value not in HTTP_METHODS for value in methods) or len(set(methods)) != len(methods):
            raise ValueError("must contain unique supported HTTP methods")
        return sorted(methods)

    @field_validator("path_templates")
    @classmethod
    def validate_paths(cls, values: list[str]) -> list[str]:
        """校验路径模板：必须绝对、不含查询串和通配符、且不重复。

        实现：去重检查后，逐个用 ``PATH_TEMPLATE`` 全匹配；
        该正则只允许 ``/段/段`` 形式，段内可以是字面量或 ``{变量名}``，
        天然排除 ``*``、``?``、``..`` 等可能扩大访问面的写法；长度上限 500 防滥用。
        """
        if len(set(values)) != len(values):
            raise ValueError("must not contain duplicate path templates")
        for value in values:
            if not PATH_TEMPLATE.fullmatch(value) or len(value) > 500:
                raise ValueError("must be absolute path templates without query or wildcards")
        return values

    @field_validator("sensitive_field_rules")
    @classmethod
    def validate_sensitive_rules(cls, values: list[str]) -> list[str]:
        """校验敏感字段规则是合法的 JSON Pointer。

        实现：先去重，再用 ``SENSITIVE_POINTER`` 全匹配——
        只允许 ``/`` 分隔的段，段内 ``~`` 后只能跟 ``0``/``1``（JSON Pointer 的转义规则），
        这样规则能被严格地作用在具体字段上，不会退化成模糊匹配。
        """
        if len(set(values)) != len(values):
            raise ValueError("must not contain duplicate field rules")
        for value in values:
            if not SENSITIVE_POINTER.fullmatch(value) or len(value) > 500:
                raise ValueError("must be JSON Pointer paths to sensitive response/request fields")
        return values

    @model_validator(mode="after")
    def validate_replay(self):
        """保证“允许重放非幂等方法”不会脱离“允许重放”单独开启。

        实现：跨字段依赖检查，``allow_non_idempotent`` 必须伴随 ``allow_replay=True``；
        否则等于放开了最危险的一档权限却没有任何前置开关。
        """
        if self.replay_policy.allow_non_idempotent and not self.replay_policy.allow_replay:
            raise ValueError("allow_non_idempotent requires allow_replay")
        return self


class EnvironmentCreate(EnvironmentInput):
    """创建命名环境及第一版配置；目标、鉴权引用与重放边界沿用父类校验。"""

    name: str = Field(min_length=1, max_length=80)


class EnvironmentUpdate(EnvironmentInput):
    """追加配置版本的输入；expected_version 用于乐观锁，拒绝并发覆盖。"""

    expected_version: int = Field(ge=1)


class EnvironmentRollback(ApiInput):
    """回滚环境配置到指定历史版本（以追加新版本的方式保留完整审计轨迹）。"""

    target_version: int = Field(ge=1)
    expected_version: int = Field(ge=1)


class EnvironmentVersionResponse(ApiModel):
    """不可变环境版本快照，仅公开凭据引用而非 token。"""

    id: str
    environment_id: str
    version: int
    origin: str
    allowed_methods: list[str]
    path_templates: list[str]
    auth_ref: AuthReference | None
    replay_policy: ReplayPolicy
    sensitive_field_rules: list[str]
    created_at: UtcDatetime


class EnvironmentResponse(ApiModel):
    """环境身份、当前版本号及对应配置，用于编辑和版本冲突检查。"""

    id: str
    project_id: str
    name: str
    current_version: int
    created_at: UtcDatetime
    config: EnvironmentVersionResponse


class EnvironmentHistoryResponse(ApiModel):
    """按版本顺序返回只读历史，不代表历史目标请求可直接重放。"""

    id: str
    project_id: str
    name: str
    current_version: int
    created_at: UtcDatetime
    versions: list[EnvironmentVersionResponse]


class ProjectTestAccountInput(ApiInput):
    """项目级测试账号配置输入（密码与 Token 绝不在响应中明文回显）。"""

    id: str | None = Field(default=None, max_length=64)
    source: Literal["user", "agent"] = "user"
    identifier_field: str = Field(default="email", min_length=1, max_length=60)
    identifier: str = Field(default="", max_length=200)
    password: str | None = Field(default=None, max_length=200)
    extra_fields: dict[str, Any] = Field(default_factory=dict)
    login_endpoint_key: str | None = Field(default=None, max_length=320)
    register_endpoint_key: str | None = Field(default=None, max_length=320)
    token_header_name: str = Field(default="Authorization", max_length=80)
    token_prefix: str = Field(default="", max_length=32)
    token_pointer: str | None = Field(default=None, max_length=160)
    status: Literal["valid", "invalid", "unverified"] = "unverified"
    note: str = Field(default="", max_length=300)
    set_active: bool = True

    @field_validator("token_header_name")
    @classmethod
    def _validate_token_header_name(cls, value: str) -> str:
        """校验鉴权头名符合 RFC 7230 Token 规范且不属于保留传输头，防止请求头注入。"""
        cleaned = value.strip() or "Authorization"
        if not HEADER_NAME.fullmatch(cleaned):
            raise ValueError("token_header_name must be a valid HTTP header name")
        if cleaned.lower() in RESERVED_HEADERS:
            raise ValueError(f"token_header_name cannot use reserved header: {cleaned}")
        return cleaned

    @field_validator("token_prefix")
    @classmethod
    def _validate_token_prefix(cls, value: str) -> str:
        """禁止鉴权前缀包含 CR/LF 等控制字符，防止 HTTP 头拆分。"""
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise ValueError("token_prefix cannot contain control characters")
        return value

    @model_validator(mode="after")
    def _normalize_token_prefix(self) -> "ProjectTestAccountInput":
        """还原被 ApiInput 去空白裁剪掉的 Bearer 尾随空格，并保证空前缀不被误改为 Bearer。"""
        if self.token_prefix.lower() == "bearer":
            self.token_prefix = "Bearer "
        return self


class ProjectTestAccountUpdate(ApiInput):
    """修改单条项目级测试账号输入（未传密码时保留已存密码）。"""

    source: Literal["user", "agent"] | None = None
    identifier_field: str | None = Field(default=None, min_length=1, max_length=60)
    identifier: str | None = Field(default=None, min_length=1, max_length=200)
    password: str | None = Field(default=None, max_length=200)
    extra_fields: dict[str, Any] | None = None
    login_endpoint_key: str | None = Field(default=None, max_length=320)
    register_endpoint_key: str | None = Field(default=None, max_length=320)
    token_header_name: str | None = Field(default=None, max_length=80)
    token_prefix: str | None = Field(default=None, max_length=32)
    token_pointer: str | None = Field(default=None, max_length=160)
    status: Literal["valid", "invalid", "unverified"] | None = None
    note: str | None = Field(default=None, max_length=300)
    set_active: bool | None = None

    @field_validator("token_header_name")
    @classmethod
    def _validate_token_header_name(cls, value: str | None) -> str | None:
        """校验修改后的鉴权头名合法且不命中保留传输头。"""
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return "Authorization"
        if not HEADER_NAME.fullmatch(cleaned):
            raise ValueError("token_header_name must be a valid HTTP header name")
        if cleaned.lower() in RESERVED_HEADERS:
            raise ValueError(f"token_header_name cannot use reserved header: {cleaned}")
        return cleaned

    @field_validator("token_prefix")
    @classmethod
    def _validate_token_prefix(cls, value: str | None) -> str | None:
        """禁止修改后的鉴权前缀包含控制字符。"""
        if value is None:
            return None
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise ValueError("token_prefix cannot contain control characters")
        return value

    @model_validator(mode="after")
    def _normalize_token_prefix(self) -> "ProjectTestAccountUpdate":
        if self.token_prefix is not None and self.token_prefix.lower() == "bearer":
            self.token_prefix = "Bearer "
        return self


class ProjectTestAccountSummary(ApiModel):
    """对外公开的项目级测试账号脱敏摘要（严禁回传明文密码与真实 Token）。"""

    id: str = ""
    source: Literal["user", "agent"] = "user"
    is_active: bool = False
    identifier_field: str = "email"
    identifier: str = ""
    has_password: bool = False
    login_endpoint_key: str | None = None
    register_endpoint_key: str | None = None
    token_header_name: str = "Authorization"
    token_prefix: str = ""
    token_pointer: str | None = None
    status: str = "unverified"
    has_active_token: bool = False
    note: str = ""
    created_at: str | None = None
    updated_at: str | None = None


class ProjectConfigUpdate(ApiInput):
    """更新项目级持久化配置（允许写入开关、测试账号、接口勾选缓存）。"""

    allow_writes: bool | None = None
    test_account: ProjectTestAccountInput | None = None
    clear_test_account: bool = False
    workbench_selection: dict[str, Any] | None = None


class ProjectConfigResponse(ApiModel):
    """项目级持久化配置响应（脱敏后安全返回）。"""

    project_id: str
    allow_writes: bool = False
    test_account: ProjectTestAccountSummary | None = None
    test_accounts: list[ProjectTestAccountSummary] = Field(default_factory=list)
    has_runtime_token: bool = False
    workbench_selection: dict[str, Any] = Field(default_factory=dict)
    updated_at: UtcDatetime | None = None


class SoloTestAuthRequest(ApiInput):
    """工作台单独测试跳转前解析运行态鉴权头或登录体凭据的输入载荷。"""

    service_key: str = Field(default="default", max_length=120)
    base_url: str = Field(default="", max_length=500)
    endpoint_key: str = Field(min_length=1, max_length=320)
    category: str = Field(default="functional", max_length=64)


class SoloTestAuthResponse(ApiModel):
    """供本地工作台单次单独测试跳转使用的内存态鉴权预填载荷（绝不落盘历史明文）。"""

    injected: bool = False
    headers: dict[str, str] = Field(default_factory=dict)
    body_override: dict[str, Any] | None = None
    source: str | None = None
    note: str = ""

"""严格按页面作用域隔离的 AI 助手工具注册表与统一调度器。

职责：声明并分发全站 5 个作用域（console/websocket/tasks/model_testing/workbench）允许调用的工具，
负责参数校验、同源临时密钥边界检查、统一异常捕获脱敏，以及工具执行后最新测试快照与前端表单补丁同步。
主要依赖：acceptance.multi_agent、acceptance.workbench_collab、console/streams/tasks/llm.tools。
边界：绝不允许越权调用非本作用域工具；未捕获的 ApiError 统一转为结构化错误对象，
避免中断整轮助手会话。
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from api_agent.acceptance.multi_agent import (
    WORKBENCH_TOOL_DEFINITIONS,
    retry_failed_workbench_endpoints,
    run_workbench_collaborative_test,
)
from api_agent.acceptance.runner import AcceptanceRunManager
from api_agent.acceptance.workbench_collab import (
    acquire_project_auth_token_tool,
    inspect_workbench_test_plan,
    save_project_test_account_tool,
    set_project_allow_writes_tool,
    update_workbench_selection_tool,
)
from api_agent.agent.service import AgentService
from api_agent.assistant.models import VALID_PAGE_SCOPES, PageScope
from api_agent.console.runner import ConsoleRunManager
from api_agent.console.tools import (
    CONSOLE_TOOL_DEFINITIONS,
    fill_console_request_form,
    read_console_sub_case,
    run_console_ai_suite,
)
from api_agent.infrastructure.api import ApiError
from api_agent.infrastructure.config import Settings
from api_agent.infrastructure.database import Database
from api_agent.infrastructure.live import invoke_callback
from api_agent.infrastructure.privacy import Context
from api_agent.infrastructure.targets import TargetError
from api_agent.llm.schemas import ToolDefinition
from api_agent.llm.testing_manager import ModelTestingConfigError, ModelTestManager
from api_agent.llm.tools import (
    MODEL_TESTING_TOOL_DEFINITIONS,
    discover_model_testing_models,
    fill_model_testing_form,
    read_model_testing_sub_case,
    run_model_testing_ai_suite,
)
from api_agent.memory.global_service import GLOBAL_MEMORY_TOOL_DEFINITIONS, GlobalMemoryManager
from api_agent.streams.runner import StreamSuiteRunner
from api_agent.streams.tools import (
    WEBSOCKET_TOOL_DEFINITIONS,
    fill_websocket_form,
    read_websocket_sub_case,
    run_websocket_ai_suite,
)
from api_agent.tasks.chat import READ_CURRENT_TEST_TOOL, build_current_test_tool_payload
from api_agent.tasks.schemas import Catalog
from api_agent.tasks.service import TaskManager
from api_agent.tasks.tools import (
    TASKS_TOOL_DEFINITIONS,
    read_task_sub_case,
    run_tasks_ai_suite,
)

logger = logging.getLogger("api_agent")

SUITE_STARTING_TOOLS: frozenset[str] = frozenset(
    {
        "run_console_ai_suite",
        "run_websocket_ai_suite",
        "run_tasks_ai_suite",
        "run_model_testing_ai_suite",
        "run_workbench_collaborative_test",
        "retry_failed_workbench_endpoints",
    }
)

_GLOBAL_MEMORY_TOOL_NAMES: frozenset[str] = frozenset({"save_user_memory", "delete_user_memory"})

SCOPE_TOOL_WHITELIST: dict[PageScope, frozenset[str]] = {
    "console": frozenset(
        {
            "read_current_test_result",
            "run_console_ai_suite",
            "read_console_sub_case",
            "fill_http_request_form",
            *_GLOBAL_MEMORY_TOOL_NAMES,
        }
    ),
    "websocket": frozenset(
        {
            "read_current_test_result",
            "run_websocket_ai_suite",
            "read_websocket_sub_case",
            "fill_websocket_form",
            *_GLOBAL_MEMORY_TOOL_NAMES,
        }
    ),
    "tasks": frozenset(
        {
            "read_current_test_result",
            "run_tasks_ai_suite",
            "read_task_sub_case",
            *_GLOBAL_MEMORY_TOOL_NAMES,
        }
    ),
    "model_testing": frozenset(
        {
            "read_current_test_result",
            "discover_model_testing_models",
            "run_model_testing_ai_suite",
            "read_model_testing_sub_case",
            "fill_model_testing_form",
            *_GLOBAL_MEMORY_TOOL_NAMES,
        }
    ),
    "workbench": frozenset(
        {
            "read_current_test_result",
            "inspect_workbench_test_plan",
            "update_workbench_selection",
            "set_project_allow_writes",
            "save_project_test_account",
            "acquire_project_auth_token",
            "run_workbench_collaborative_test",
            "retry_failed_workbench_endpoints",
            *_GLOBAL_MEMORY_TOOL_NAMES,
        }
    ),
}

_SCOPE_TOOL_DEFINITIONS: dict[PageScope, tuple[ToolDefinition, ...]] = {
    "console": (READ_CURRENT_TEST_TOOL, *CONSOLE_TOOL_DEFINITIONS, *GLOBAL_MEMORY_TOOL_DEFINITIONS),
    "websocket": (
        READ_CURRENT_TEST_TOOL,
        *WEBSOCKET_TOOL_DEFINITIONS,
        *GLOBAL_MEMORY_TOOL_DEFINITIONS,
    ),
    "tasks": (READ_CURRENT_TEST_TOOL, *TASKS_TOOL_DEFINITIONS, *GLOBAL_MEMORY_TOOL_DEFINITIONS),
    "model_testing": (
        READ_CURRENT_TEST_TOOL,
        *MODEL_TESTING_TOOL_DEFINITIONS,
        *GLOBAL_MEMORY_TOOL_DEFINITIONS,
    ),
    "workbench": (
        READ_CURRENT_TEST_TOOL,
        *WORKBENCH_TOOL_DEFINITIONS,
        *GLOBAL_MEMORY_TOOL_DEFINITIONS,
    ),
}


@dataclass(frozen=True)
class RegisteredToolSpec:
    """单个受控工具的元数据声明（含是否启动新测试任务标记）。"""

    name: str
    definition: ToolDefinition
    starts_new_run: bool = False


@dataclass
class ToolExecutionContext:
    """单次助手后台运行期间传给工具分发器的执行上下文（不落库）。"""

    scope: PageScope
    run_id: str
    agent: AgentService
    generation_agent: AgentService | None = None
    current_test: dict[str, Any] | None = None
    history_id: str | None = None
    task_id: str | None = None
    settings_context: dict[str, Any] | None = None
    base_catalog: dict[str, Any] | None = None
    ephemeral_api_key: str | None = None
    ephemeral_workbench_creds: dict[str, str] | None = None
    project_memory_hints: str = ""
    latest_user_message: str = ""
    on_run_bound: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None
    on_case_done: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None
    on_status: Callable[[str, str], Awaitable[None] | None] | None = None
    on_endpoint_progress: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None
    on_case_result: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None
    on_form_patch: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None
    session_factory: Callable[[], Any] | None = None
    active_child_run_id: str | None = None
    active_child_scope: PageScope | None = None
    bound_ephemeral_origin: str | None = None

    def clear_ephemeral_secrets(self) -> None:
        """立刻清空上下文中暂存的内存态临时凭证。"""
        self.ephemeral_api_key = None
        if self.ephemeral_workbench_creds is not None:
            self.ephemeral_workbench_creds.clear()
            self.ephemeral_workbench_creds = None
        self.bound_ephemeral_origin = None


def _coerce_optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _extract_bound_base_url(mapping: Any) -> str | None:
    """从上下文映射中提取已绑定的基址（兼容 snake_case 与 camelCase）。"""
    if not isinstance(mapping, dict):
        return None
    candidate = mapping.get("base_url") or mapping.get("baseUrl")
    if isinstance(candidate, str) and candidate.strip():
        return candidate.strip()
    return None


def _scrub_error_message(message: str, ctx: ToolExecutionContext) -> str:
    """脱敏工具异常消息中的已知秘密与临时密钥；支持离线无 Agent 场景。"""
    if not message:
        return ""
    cleaned = ctx.agent.context.text(message) if ctx.agent is not None else Context().text(message)
    if ctx.ephemeral_api_key and len(ctx.ephemeral_api_key) >= 4:
        cleaned = cleaned.replace(ctx.ephemeral_api_key, "[REDACTED]")
    return cleaned[:400]


def _merge_model_testing_settings(
    args: dict[str, Any],
    settings_context: dict[str, Any] | None,
    *,
    include_cooldown: bool,
) -> dict[str, Any]:
    """合并模型测试页上下文默认值（仅补缺，不覆盖工具显式参数，绝不写入密钥）。"""
    merged = dict(args)
    if not isinstance(settings_context, dict):
        return merged

    if not merged.get("base_url"):
        fallback_url = settings_context.get("base_url") or settings_context.get("baseUrl")
        if isinstance(fallback_url, str) and fallback_url.strip():
            merged["base_url"] = fallback_url.strip()

    if not merged.get("protocol"):
        fallback_proto = settings_context.get("protocol")
        if isinstance(fallback_proto, str) and fallback_proto.strip():
            merged["protocol"] = fallback_proto.strip()

    if "use_saved_key" not in merged:
        raw_saved = settings_context.get("use_saved_key")
        if raw_saved is None:
            raw_saved = settings_context.get("useSavedKey")
        if isinstance(raw_saved, bool):
            merged["use_saved_key"] = raw_saved

    if include_cooldown and merged.get("cooldown_ms") is None:
        raw_cd = settings_context.get("cooldown_ms")
        if raw_cd is None:
            raw_cd = settings_context.get("cooldownMs")
        if raw_cd is not None:
            merged["cooldown_ms"] = raw_cd

    return merged


class AssistantToolRegistry:
    """强制页面作用域白名单隔离的 AI 助手工具注册表与调度器。"""

    def __init__(
        self,
        *,
        database: Database,
        settings: Settings,
        console_runs: ConsoleRunManager,
        stream_suites: StreamSuiteRunner,
        tasks: TaskManager,
        model_tests: ModelTestManager,
        acceptance_runs: AcceptanceRunManager | None = None,
    ) -> None:
        self.database = database
        self.settings = settings
        self.console_runs = console_runs
        self.stream_suites = stream_suites
        self.tasks = tasks
        self.model_tests = model_tests
        self.acceptance_runs = acceptance_runs

        self._specs_by_scope: dict[PageScope, list[RegisteredToolSpec]] = {}
        for scope, definitions in _SCOPE_TOOL_DEFINITIONS.items():
            allowed = SCOPE_TOOL_WHITELIST[scope]
            specs: list[RegisteredToolSpec] = []
            for definition in definitions:
                name = definition.function.name
                if name not in allowed:
                    continue
                specs.append(
                    RegisteredToolSpec(
                        name=name,
                        definition=definition,
                        starts_new_run=name in SUITE_STARTING_TOOLS,
                    )
                )
            self._specs_by_scope[scope] = specs

    def tools_for_scope(self, scope: PageScope) -> list[ToolDefinition]:
        """仅返回目标页面作用域白名单内的工具定义列表。"""
        if scope not in VALID_PAGE_SCOPES:
            raise ValueError(f"Unsupported assistant scope: {scope!r}")
        return [spec.definition for spec in self._specs_by_scope[scope]]

    def is_allowed(self, scope: PageScope, tool_name: str) -> bool:
        """校验 ``tool_name`` 是否属于 ``scope`` 的显式白名单。"""
        allowed = SCOPE_TOOL_WHITELIST.get(scope)
        return allowed is not None and tool_name in allowed

    def starts_new_run(self, tool_name: str) -> bool:
        """判断该工具是否会启动新的域测试运行并触发历史绑定/分叉。"""
        return tool_name in SUITE_STARTING_TOOLS

    async def cancel_child_run(self, scope: PageScope, child_run_id: str) -> None:
        """将助手取消信号安全传播到当前正在运行的域子测试任务。"""
        clean_id = str(child_run_id or "").strip()
        if not clean_id:
            return
        try:
            if scope == "console":
                await self.console_runs.cancel(clean_id)
            elif scope == "websocket":
                await self.stream_suites.cancel(clean_id)
            elif scope == "tasks":
                await self.tasks.cancel(clean_id)
            elif scope == "model_testing":
                await self.model_tests.cancel(clean_id)
            elif scope == "workbench" and self.acceptance_runs is not None:
                await self.acceptance_runs.cancel(clean_id)
        except Exception:  # noqa: BLE001 - 子任务可能已终态或已被清理
            logger.debug(
                "Child run cancellation ignored for scope=%s child_run_id=%s",
                scope,
                clean_id,
                exc_info=True,
            )

    def _resolve_task_record(self, ctx: ToolExecutionContext) -> dict[str, Any] | None:
        target_task_id = ctx.task_id or (ctx.history_id if ctx.scope == "tasks" else None)
        if not target_task_id:
            return None
        try:
            return self.tasks.get_task(target_task_id)
        except (FileNotFoundError, ValueError):
            return None

    async def dispatch(
        self,
        scope: PageScope,
        tool_name: str,
        arguments: dict[str, Any],
        ctx: ToolExecutionContext,
    ) -> dict[str, Any]:
        """执行二次白名单鉴权并将受控工具路由至对应领域处理器。"""
        # 二次防线：无论上游模型请求调用什么工具，先校验页面作用域白名单。
        if not self.is_allowed(scope, tool_name):
            return {
                "error": "tool_not_allowed_for_scope",
                "scope": scope,
                "tool": tool_name,
            }

        safe_args = dict(arguments) if isinstance(arguments, dict) else {}

        async def _handle_run_bound(bound_payload: dict[str, Any]) -> None:
            child_id = (
                bound_payload.get("run_id")
                or bound_payload.get("history_id")
                or bound_payload.get("task_id")
                or bound_payload.get("id")
            )
            if isinstance(child_id, str) and child_id.strip():
                ctx.active_child_run_id = child_id.strip()
                ctx.active_child_scope = scope
            await invoke_callback(ctx.on_run_bound, bound_payload)

        try:
            if tool_name == "read_current_test_result":
                include_body = bool(safe_args.get("include_body", True))
                task_record = self._resolve_task_record(ctx)
                return build_current_test_tool_payload(
                    ctx.current_test,
                    task_record,
                    ctx.agent.context,
                    include_body=include_body,
                )

            if tool_name == "run_console_ai_suite":
                result = await run_console_ai_suite(
                    self.console_runs,
                    safe_args,
                    on_case_done=ctx.on_case_done,
                    on_run_bound=_handle_run_bound,
                    settings_context=ctx.settings_context,
                )
                self._sync_suite_result_to_context(ctx, result)
                return result

            if tool_name == "read_console_sub_case":
                record_id = str(
                    safe_args.get("record_id")
                    or safe_args.get("history_id")
                    or ctx.history_id
                    or ""
                ).strip()
                case_id = str(safe_args.get("case_id") or "").strip()
                return await read_console_sub_case(self.console_runs.repo, record_id, case_id)

            if tool_name == "fill_http_request_form":
                return await fill_console_request_form(safe_args)

            if tool_name == "run_websocket_ai_suite":
                result = await run_websocket_ai_suite(
                    self.stream_suites,
                    safe_args,
                    settings_context=ctx.settings_context,
                    on_case_done=ctx.on_case_done,
                    on_run_bound=_handle_run_bound,
                )
                self._sync_suite_result_to_context(ctx, result)
                return result

            if tool_name == "read_websocket_sub_case":
                parent_id = str(
                    safe_args.get("parent_id")
                    or safe_args.get("history_id")
                    or ctx.history_id
                    or ""
                ).strip()
                case_id = str(safe_args.get("case_id") or "").strip()
                return await read_websocket_sub_case(self.stream_suites.repo, parent_id, case_id)

            if tool_name == "fill_websocket_form":
                return await fill_websocket_form(safe_args)

            if tool_name == "run_tasks_ai_suite":
                validated_catalog = (
                    Catalog.model_validate(ctx.base_catalog)
                    if ctx.base_catalog is not None
                    else None
                )
                planning_agent = ctx.generation_agent or ctx.agent
                result = await run_tasks_ai_suite(
                    self.tasks,
                    planning_agent,
                    ctx.agent,
                    safe_args,
                    settings_context=ctx.settings_context,
                    base_catalog=validated_catalog,
                    on_run_bound=_handle_run_bound,
                    on_case_done=ctx.on_case_done,
                )
                self._sync_suite_result_to_context(ctx, result)
                return result

            if tool_name == "read_task_sub_case":
                task_id = str(
                    safe_args.get("task_id")
                    or safe_args.get("history_id")
                    or ctx.task_id
                    or ctx.history_id
                    or ""
                ).strip()
                raw_case_id = safe_args.get("case_id")
                case_id = str(raw_case_id).strip() if raw_case_id is not None else None
                return await read_task_sub_case(
                    self.tasks,
                    task_id,
                    case_id=case_id or None,
                    case_index=_coerce_optional_int(safe_args.get("case_index")),
                    round=_coerce_optional_int(safe_args.get("round")),
                )

            if tool_name == "discover_model_testing_models":
                return await self._dispatch_model_testing_discover(safe_args, ctx)

            if tool_name == "run_model_testing_ai_suite":
                result = await self._dispatch_model_testing_suite(safe_args, ctx, _handle_run_bound)
                self._sync_suite_result_to_context(ctx, result)
                return result

            if tool_name == "read_model_testing_sub_case":
                run_id = str(
                    safe_args.get("run_id") or safe_args.get("history_id") or ctx.history_id or ""
                ).strip()
                case_id = str(safe_args.get("case_id") or "").strip()
                return await read_model_testing_sub_case(self.model_tests.repo, run_id, case_id)

            if tool_name == "fill_model_testing_form":
                return await fill_model_testing_form(safe_args)

            if tool_name == "save_user_memory":
                return await GlobalMemoryManager(self.database).save_from_tool(
                    safe_args, source_scope=scope, session_factory=ctx.session_factory
                )

            if tool_name == "delete_user_memory":
                return await GlobalMemoryManager(self.database).delete_from_tool(
                    safe_args, session_factory=ctx.session_factory
                )

            if tool_name == "inspect_workbench_test_plan":
                return await inspect_workbench_test_plan(
                    self.database, safe_args, current_test=ctx.current_test
                )

            if tool_name == "update_workbench_selection":
                result = await update_workbench_selection_tool(
                    self.database, safe_args, current_test=ctx.current_test
                )
                if isinstance(result, dict) and result.get("ok"):
                    base_ct = dict(ctx.current_test) if isinstance(ctx.current_test, dict) else {}
                    base_ct.update(
                        {
                            "selected_target_url_ids": result.get("selected_target_url_ids", []),
                            "selected_endpoint_keys": result.get("selected_endpoint_keys", []),
                            "selected_endpoints_by_url": result.get(
                                "selected_endpoints_by_url", {}
                            ),
                        }
                    )
                    ctx.current_test = base_ct
                return result

            if tool_name == "set_project_allow_writes":
                return await set_project_allow_writes_tool(
                    self.database,
                    safe_args,
                    current_test=ctx.current_test,
                    latest_user_message=ctx.latest_user_message,
                )

            if tool_name == "save_project_test_account":
                return await save_project_test_account_tool(
                    self.database,
                    safe_args,
                    current_test=ctx.current_test,
                    ephemeral_creds=ctx.ephemeral_workbench_creds,
                )

            if tool_name == "acquire_project_auth_token":
                return await acquire_project_auth_token_tool(
                    self.database,
                    self.settings,
                    safe_args,
                    current_test=ctx.current_test,
                    on_status=ctx.on_status,
                    ephemeral_creds=ctx.ephemeral_workbench_creds,
                )

            if tool_name == "run_workbench_collaborative_test":
                if self.acceptance_runs is None:
                    return {
                        "ok": False,
                        "error": "acceptance_manager_unavailable",
                        "message": "工作台多 URL 测试执行器当前不可用",
                    }
                result = await run_workbench_collaborative_test(
                    self.acceptance_runs,
                    self.database,
                    safe_args,
                    current_test=ctx.current_test,
                    settings_context=ctx.settings_context,
                    generation_agent=ctx.generation_agent,
                    primary_agent=ctx.agent,
                    project_memory_hints=ctx.project_memory_hints,
                    on_run_bound=_handle_run_bound,
                    on_status=ctx.on_status,
                    on_endpoint_progress=ctx.on_endpoint_progress,
                    on_case_result=ctx.on_case_result,
                    on_form_patch=ctx.on_form_patch,
                )
                self._sync_workbench_result_to_context(ctx, result)
                return result

            if tool_name == "retry_failed_workbench_endpoints":
                if self.acceptance_runs is None:
                    return {
                        "ok": False,
                        "error": "acceptance_manager_unavailable",
                        "message": "工作台多 URL 测试执行器当前不可用",
                    }
                result = await retry_failed_workbench_endpoints(
                    self.acceptance_runs,
                    self.database,
                    safe_args,
                    current_test=ctx.current_test,
                    settings_context=ctx.settings_context,
                    generation_agent=ctx.generation_agent,
                    primary_agent=ctx.agent,
                    project_memory_hints=ctx.project_memory_hints,
                    on_run_bound=_handle_run_bound,
                    on_status=ctx.on_status,
                    on_endpoint_progress=ctx.on_endpoint_progress,
                    on_case_result=ctx.on_case_result,
                    on_form_patch=ctx.on_form_patch,
                )
                self._sync_workbench_result_to_context(ctx, result)
                return result

            return {
                "error": "tool_not_allowed_for_scope",
                "scope": scope,
                "tool": tool_name,
            }
        except ApiError as exc:
            return {
                "ok": False,
                "error": exc.code,
                "message": _scrub_error_message(exc.message, ctx),
            }
        except ModelTestingConfigError as exc:
            return {
                "ok": False,
                "error": exc.code,
                "message": _scrub_error_message(exc.message, ctx),
            }
        except TargetError as exc:
            return {
                "ok": False,
                "error": str(exc),
                "message": "目标地址未通过本地安全策略校验",
            }
        except (ValidationError, ValueError, TypeError) as exc:
            return {
                "ok": False,
                "error": "invalid_tool_arguments",
                "message": _scrub_error_message(str(exc), ctx),
            }
        finally:
            if tool_name in SUITE_STARTING_TOOLS:
                ctx.active_child_run_id = None
                ctx.active_child_scope = None

    @staticmethod
    def _sync_workbench_result_to_context(ctx: ToolExecutionContext, result: Any) -> None:
        """同步工作台协同测试/复测返回的勾选范围与最新运行快照至当前轮内存上下文。"""
        if not isinstance(result, dict):
            return
        base_ct = dict(ctx.current_test) if isinstance(ctx.current_test, dict) else {}
        changed_ct = False
        synced_sel = result.get("synced_selection")
        if isinstance(synced_sel, dict):
            base_ct.update(
                {
                    "selected_target_url_ids": synced_sel.get("selected_target_url_ids", []),
                    "selected_endpoint_keys": synced_sel.get("selected_endpoint_keys", []),
                    "selected_endpoints_by_url": synced_sel.get("selected_endpoints_by_url", {}),
                }
            )
            changed_ct = True
        if result.get("run_id"):
            base_ct.update(
                {
                    "has_result": True,
                    "run_id": result["run_id"],
                    "verdict": result.get("verdict"),
                    "result_highlights": result.get("result_highlights"),
                }
            )
            changed_ct = True
        if changed_ct:
            ctx.current_test = base_ct

    @staticmethod
    def _sync_suite_result_to_context(ctx: ToolExecutionContext, result: Any) -> None:
        """同步最新套件执行结果至内存上下文，避免同轮后续 read_current_test_result 读到旧快照。"""
        if not isinstance(result, dict):
            return
        latest_id = (
            result.get("run_id")
            or result.get("history_id")
            or result.get("record_id")
            or result.get("parent_id")
            or result.get("task_id")
        )
        if not isinstance(latest_id, str) or not latest_id.strip():
            return
        clean_id = latest_id.strip()
        ctx.history_id = clean_id
        if ctx.scope == "tasks":
            ctx.task_id = clean_id
        base_ct = dict(ctx.current_test) if isinstance(ctx.current_test, dict) else {}
        base_ct["has_result"] = True
        base_ct["latest_run_id"] = clean_id
        if result.get("status") is not None:
            base_ct["status"] = result.get("status")
        if result.get("summary") is not None:
            base_ct["latest_summary"] = result.get("summary")
        ctx.current_test = base_ct

    @staticmethod
    def _can_inject_ephemeral_key(
        tool_args: dict[str, Any],
        ctx: ToolExecutionContext,
    ) -> bool:
        """限制前端临时密钥只向绑定同源目标注入，防止提示注入跨源窃取。

        规则：
        1. 若页面传入了 ``settings_context.base_url`` 或 ``current_test.config.base_url``，
           工具目标必须与其同源；
        2. 若直调 API 未显式传入页面基址，则在本次运行首次使用临时密钥时锁定目标源，
           后续跨源工具调用一律禁止复用该临时密钥。
        """
        from api_agent.llm.service import same_origin
        from api_agent.llm.testing.protocol import normalize_base_url

        raw_target = tool_args.get("base_url")
        if not isinstance(raw_target, str) or not raw_target.strip():
            return True
        target_norm = normalize_base_url(raw_target)
        if not target_norm:
            return False

        raw_bound: str | None = ctx.bound_ephemeral_origin
        if not raw_bound:
            raw_bound = _extract_bound_base_url(ctx.settings_context)
        if not raw_bound and isinstance(ctx.current_test, dict):
            raw_bound = _extract_bound_base_url(ctx.current_test.get("config"))

        if raw_bound:
            bound_norm = normalize_base_url(raw_bound)
            return bool(bound_norm and same_origin(target_norm, bound_norm))

        ctx.bound_ephemeral_origin = target_norm
        return True

    async def _dispatch_model_testing_discover(
        self,
        safe_args: dict[str, Any],
        ctx: ToolExecutionContext,
    ) -> dict[str, Any]:
        tool_args = _merge_model_testing_settings(
            safe_args, ctx.settings_context, include_cooldown=False
        )
        injected = False
        if (
            not tool_args.get("api_key")
            and ctx.ephemeral_api_key
            and self._can_inject_ephemeral_key(tool_args, ctx)
        ):
            tool_args["api_key"] = ctx.ephemeral_api_key
            injected = True
        session_cm = (
            ctx.session_factory() if ctx.session_factory is not None else self.database.session()
        )
        try:
            async with session_cm as session:
                return await discover_model_testing_models(session, self.settings, tool_args)
        finally:
            if injected:
                tool_args.pop("api_key", None)

    async def _dispatch_model_testing_suite(
        self,
        safe_args: dict[str, Any],
        ctx: ToolExecutionContext,
        on_run_bound: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> dict[str, Any]:
        tool_args = _merge_model_testing_settings(
            safe_args, ctx.settings_context, include_cooldown=True
        )
        injected = False
        if (
            not tool_args.get("api_key")
            and ctx.ephemeral_api_key
            and self._can_inject_ephemeral_key(tool_args, ctx)
        ):
            tool_args["api_key"] = ctx.ephemeral_api_key
            injected = True
        session_cm = (
            ctx.session_factory() if ctx.session_factory is not None else self.database.session()
        )
        try:
            async with session_cm as session:

                async def _bound_and_release(bound_payload: dict[str, Any]) -> None:
                    await session.rollback()
                    await on_run_bound(bound_payload)

                return await run_model_testing_ai_suite(
                    self.model_tests,
                    session,
                    tool_args,
                    on_case_done=ctx.on_case_done,
                    on_run_bound=_bound_and_release,
                )
        finally:
            if injected:
                tool_args.pop("api_key", None)


__all__ = [
    "AssistantToolRegistry",
    "RegisteredToolSpec",
    "SCOPE_TOOL_WHITELIST",
    "SUITE_STARTING_TOOLS",
    "ToolExecutionContext",
]

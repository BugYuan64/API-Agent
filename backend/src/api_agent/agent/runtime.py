"""执行有预算和总时限的生成、执行、诊断及补测闭环。

【编排实现】该闭环的状态机控制流（生成 → 执行 → 诊断 → 自适应补测，以及条件路由）
使用 LangGraph 的 StateGraph 编排，不再手写 for/while 循环；每个业务节点只负责调用
保留自研的服务并返回状态增量。

【保留自研（非 LangGraph）】
- 模型交互与结构化输出校验：AgentService（agent/service.py）、自研 OpenAI 兼容客户端；
- 预算与停止条件：CallBudget、target_http 预留/消耗/未知结算；事件日志与终态记录；
- 真实执行与断言：ExecutionService / 原生 httpx 引擎 / Postman CLI 引擎；
- 证据构造与假设引用校验：evidence_for、AgentService.diagnose；
- 隐私脱敏与持久化：Context.clean、AgentStore 原子落盘与快照哈希；
- 后台任务并发、取消与回收：AgentManager（agent/manager.py，基于 asyncio）。

编排状态（record/request/budget 等）通过 StateGraph 状态通道传递；record 仍是
调用方传入的同一可变字典，节点就地更新它并沿用原有 self.event/save 持久化语义。
"""

import asyncio
import hashlib
import json
import time
import uuid
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from api_agent.agent.prompts import VERSION
from api_agent.agent.schemas import (
    AdaptRequest,
    AgentRunRequest,
    CaseIntent,
    DiagnoseRequest,
    Diagnosis,
    GenerateRequest,
)
from api_agent.agent.service import AgentError, AgentService, CallBudget, evidence_for
from api_agent.agent.store import AgentStore
from api_agent.execution.schemas import ExecutionPlan, RunResult, empty_result, origin_allowed


def now():
    """返回带 UTC 时区的 ISO 时间文本，用于持久化事件而非计算经过时长。"""
    return datetime.now(UTC).isoformat()


class _OrchestrationState(TypedDict, total=False):
    """LangGraph 编排状态通道。

    只承载节点间路由所需的引用与增量；持久化记录本体由 ``record`` 引用持有，
    业务结果仍由原字段结构落盘，不随框架改变。
    """

    record: dict
    request: AgentRunRequest
    budget: CallBudget
    plan: ExecutionPlan
    initial_intents: list[CaseIntent]
    initial_notes: list[str]
    previous: list
    signatures: set[tuple[Any, ...]]
    stagnant: int
    round_index: int
    stop: str | None
    diagnosis_request: DiagnoseRequest
    diagnosis: Diagnosis


def _goto_or_end(next_node: str):
    """条件边：存在 stop 标记时结束图，否则进入下一个业务节点。"""

    def _router(state: _OrchestrationState) -> str:
        return END if state.get("stop") else next_node

    return _router


class AgentRuntime:
    """编排单次后台运行，将状态变化、保守预算结算和降级结果写入存储。

    LangGraph 仅接管 loop 的阶段推进与条件分支；create/save/event/degrade/run 等
    自研的校验、脱敏、落盘、超时与取消语义保持原样。
    """

    def __init__(self, agent: AgentService, store: AgentStore):
        """绑定本次运行的模型/执行服务与产物存储，不创建后台任务。"""
        self.agent = agent
        self.store = store
        self._compiled_graph: Any | None = None

    def create(self, request: AgentRunRequest) -> dict:
        # Creation validates scope/engine before accepting a background task.
        """验证引擎和目标后冻结脱敏请求，创建并保存 queued 运行记录。

        不发送模型或目标请求；范围、引擎及持久化错误直接上抛给接收入口。
        """
        self.agent.execution.resolve_engine(request.engine)
        if not origin_allowed(request.scope.origin, self.agent.settings.target_allowed_origins):
            raise AgentError("origin_not_allowed")
        self.agent.context.learn(request.model_dump())
        snapshot = self.agent.context.clean(request.model_dump())
        snapshot["contract"] = self.agent.context.contract(request.contract)
        snapshot["generator_version"] = VERSION
        encoded = json.dumps(snapshot, sort_keys=True, ensure_ascii=True).encode()
        record = {
            "schema_version": "1",
            "id": str(uuid.uuid4()),
            "created_at": now(),
            "status": "queued",
            "report_status": "partial",
            "stop_reason": None,
            "snapshot": snapshot,
            "snapshot_sha256": hashlib.sha256(encoded).hexdigest(),
            "actual_llm_status": "not_called",
            "degradation_reasons": [],
            "rounds": [],
            "events": [],
            "model_calls": [],
            "commentary": None,
            "budget": {
                "target_http": {
                    "limit": request.limits.target_requests,
                    "reserved": 0,
                    "consumed": 0,
                    "released": 0,
                    "observed_attempts": 0,
                    "unknown_requests": 0,
                },
                "model_call": {
                    "limit": request.limits.model_calls,
                    "reserved": 0,
                    "consumed": 0,
                    "released": 0,
                },
            },
        }
        self.event(record, "plan", "queued", "冻结脱敏输入，不自动重放历史运行。")
        return record

    def save(self, record):
        # The initial snapshot was scrubbed before hashing. Later discoveries must
        # never rewrite it; only newly appended evidence is scrubbed with new secrets.
        # 【保留自研】追加字段统一清洗后原子落盘；不交给 LangGraph checkpoint。
        """清洗可追加字段并保存记录，保持初始快照及其哈希不随新发现改写。

        存储失败直接上抛，避免把未持久化状态描述为已落盘。
        """
        safe = self.agent.context.clean({k: v for k, v in record.items() if k != "snapshot"})
        safe["snapshot"] = record["snapshot"]
        self.store.save(safe, pre_cleaned=True)

    def event(self, record, node, status, reason=""):
        # 【保留自研】顺序号事件日志是报告与审计的证据来源。
        """追加带顺序号、UTC 时间与脱敏原因的事件，并立即持久化整条记录。"""
        record["events"].append(
            {
                "sequence": len(record["events"]) + 1,
                "timestamp": now(),
                "node": node,
                "status": status,
                "reason": self.agent.context.text(reason),
            }
        )
        self.save(record)

    def degrade(self, record, code):
        # 【保留自研】退化原因归类与报告状态仍由本项目确定，框架不参与裁定。
        """去重记录退化原因，将模型与报告标为退化/部分完成并保存事件。"""
        if code not in record["degradation_reasons"]:
            record["degradation_reasons"].append(code)
        record["actual_llm_status"] = "degraded"
        record["report_status"] = "partial"
        self.event(record, "analyze", "degraded", code)

    async def run(self, record: dict, request: AgentRunRequest):
        """在总时限内执行闭环并尝试生成概述，最终保存状态、时长和报告事件。

        超时与业务错误写入停止原因；取消写入状态后继续传播 CancelledError，
        其他运行异常转换为安全错误码，最终持久化失败仍可向任务管理器传播。
        """
        budget = CallBudget(request.limits.model_calls)

        async def update():
            """将共享模型预算及调用轨迹同步到记录并落盘，供预留与结算回调使用。"""
            record["model_calls"] = [asdict(call) for call in budget.calls]
            record["budget"]["model_call"].update(
                reserved=budget.reserved,
                consumed=budget.consumed,
                prompt_tokens=budget.prompt_tokens,
                completion_tokens=sum(call.completion_tokens for call in budget.calls),
            )
            self.save(record)

        budget.changed = update
        started = time.monotonic()
        record["status"] = "running"
        record["started_at"] = now()
        self.event(record, "generate", "running")
        try:
            async with asyncio.timeout(request.limits.wall_time_seconds):
                await self.loop(record, request, budget)
            # 报告总结使用独立短窗口，超时仅触发模型退化，不覆盖已完成测试轮次的终态。
            if budget.remaining and record["stop_reason"] != "model_budget_exhausted":
                try:
                    async with asyncio.timeout(min(30.0, float(request.limits.wall_time_seconds))):
                        # Entire response payloads are excluded; only normalized evidence travels.
                        commentary = await self.agent.report(
                            {
                                "snapshot": record["snapshot"],
                                "rounds": record["rounds"],
                                "events": record["events"],
                                "budget": record["budget"],
                                "stop_reason": record["stop_reason"],
                            },
                            budget,
                        )
                        record["commentary"] = self.agent.context.clean(commentary.model_dump())
                except (AgentError, TimeoutError) as error:
                    self.degrade(
                        record,
                        "model_timeout" if isinstance(error, TimeoutError) else str(error),
                    )
            record["status"] = "completed"
            if not record["degradation_reasons"]:
                record["report_status"] = "complete"
        except TimeoutError:
            record.update(status="timed_out", stop_reason="wall_time_exhausted")
        except asyncio.CancelledError:
            record.update(status="cancelled", stop_reason="cancelled")
            raise
        except AgentError as error:
            record.update(status="error", stop_reason=str(error))
            self.degrade(record, str(error))
        except Exception:
            # Engine/provider internals may contain secrets. Preserve facts without their text.
            record.update(status="error", stop_reason="agent_internal_error")
            self.degrade(record, "agent_internal_error")
        finally:
            record["ended_at"] = now()
            record["duration_ms"] = round((time.monotonic() - started) * 1000, 3)
            if record["status"] != "completed":
                record["report_status"] = "partial"
            self.event(record, "report", record["report_status"], record["stop_reason"] or "")

    # ------------------------------------------------------------------
    # LangGraph 状态机编排：节点只调用保留自研的服务，并返回下一状态增量。
    # ------------------------------------------------------------------

    def _build_graph(self):
        """构建并编译「生成 → 执行 → 诊断 → 补测 → 执行」状态图。"""
        builder = StateGraph(_OrchestrationState)
        builder.add_node("generate", self._generate_node)
        builder.add_node("execute", self._execute_node)
        builder.add_node("diagnose", self._diagnose_node)
        builder.add_node("adapt", self._adapt_node)

        builder.add_edge(START, "generate")
        builder.add_edge("generate", "execute")
        builder.add_conditional_edges(
            "execute", _goto_or_end("diagnose"), {"diagnose": "diagnose", END: END}
        )
        builder.add_conditional_edges(
            "diagnose", _goto_or_end("adapt"), {"adapt": "adapt", END: END}
        )
        builder.add_conditional_edges(
            "adapt", _goto_or_end("execute"), {"execute": "execute", END: END}
        )
        return builder.compile()

    def _get_graph(self):
        """惰性编译状态图；每个 AgentRuntime 绑定固定的 AgentService/AgentStore。"""
        if self._compiled_graph is None:
            self._compiled_graph = self._build_graph()
        return self._compiled_graph

    async def _generate_node(self, state: _OrchestrationState) -> dict:
        """首轮计划：调用保留自研的 AgentService.generate 生成初始测试计划。"""
        record = state["record"]
        request = state["request"]
        budget = state["budget"]
        initial = await self.agent.generate(
            GenerateRequest(
                contract=request.contract,
                scope=request.scope,
                max_cases=min(request.max_cases, request.limits.target_requests),
            ),
            budget,
        )
        record["actual_llm_status"] = "used"
        return {
            "plan": initial.plan,
            "initial_intents": initial.intents,
            "initial_notes": initial.notes,
            "previous": [],
            "signatures": set(),
            "stagnant": 0,
            "round_index": 0,
            "stop": None,
        }

    async def _execute_node(self, state: _OrchestrationState) -> dict:
        """执行节点：预留预算、调用保留自研执行引擎、保存事实并同步签名。"""
        record = state["record"]
        request = state["request"]
        plan = state["plan"]
        index = state["round_index"]
        initial_intents = state.get("initial_intents", [])
        initial_notes = state.get("initial_notes", [])
        signatures = state.get("signatures", set())
        stagnant = state.get("stagnant", 0)

        round_ = {
            "index": index,
            "plan": self.agent.context.clean(plan.model_dump()),
            "intents": [i.model_dump() for i in initial_intents] if index == 0 else [],
            "notes": initial_notes if index == 0 else ["自适应期望由模型建议，需核对契约。"],
            "result": None,
            "evidence": [],
            "diagnosis": None,
            "adaptation": None,
        }
        record["rounds"].append(round_)
        amount = len(plan.requests)
        # 【保留自研】目标请求预算硬上限由本项目精确核算，防止框架层绕过预算。
        target = record["budget"]["target_http"]
        if amount > target["limit"] - target["consumed"] - target["reserved"]:
            record["stop_reason"] = "target_budget_exhausted"
            return {"stop": "target_budget_exhausted"}
        target["reserved"] += amount
        self.event(record, "execute", "dispatching", f"第 {index} 轮预留 {amount} 个请求。")
        result = None
        try:
            # 【保留自研】真实目标请求由 ExecutionService 发送（native/Postman CLI 引擎）。
            raw = await self.agent.execution.run(plan.model_dump(), request.engine)
            if "executions" not in raw:
                result = empty_result(plan, "error", raw.get("error_kind", "execution_error"))
            else:
                result = RunResult.model_validate(raw)
        finally:
            target["reserved"] -= amount
            target["consumed"] += amount
            if result is None:
                target["unknown_requests"] += amount
                round_["result"] = empty_result(
                    plan, "cancelled", "dispatch_interrupted"
                ).model_dump(mode="json")
                round_["evidence"] = [
                    item.model_dump()
                    for item in evidence_for(
                        DiagnoseRequest(
                            contract=request.contract,
                            plan=plan,
                            result=RunResult.model_validate(round_["result"]),
                            round_index=index,
                        ),
                        self.agent.context,
                    )
                ]
            self.save(record)
        target["observed_attempts"] += result.observed_attempts
        target["unknown_requests"] += result.unknown_requests
        safe_result = result.model_dump(mode="json")
        for case in safe_result["executions"]:
            case["response"] = None  # No response body/header exfiltration to model/artifacts.
        round_["result"] = self.agent.context.clean(safe_result)
        diagnosis_request = DiagnoseRequest(
            contract=request.contract,
            plan=plan,
            result=result,
            round_index=index,
        )
        # 【保留自研】证据由本地确定性代码从真实执行结果构造，模型只能引用。
        facts = evidence_for(diagnosis_request, self.agent.context)
        round_["evidence"] = [fact.model_dump() for fact in facts]
        self.event(record, "assert", result.status, f"第 {index} 轮，真实执行结果已保存。")
        # Some drivers normalize CancelledError into RunResult. Reassert the outer
        # task's cancellation so asyncio.timeout / explicit cancel remain authoritative.
        if asyncio.current_task().cancelling():
            raise asyncio.CancelledError
        if result.status == "cancelled":
            record["stop_reason"] = "execution_cancelled"
            return {"stop": "execution_cancelled"}
        current = {(f.kind, f.passed, f.http_status, f.error_kind) for f in facts}
        stagnant = stagnant + 1 if current <= signatures else 0
        signatures = set(signatures)
        signatures.update(current)
        return {
            "diagnosis_request": diagnosis_request,
            "signatures": signatures,
            "stagnant": stagnant,
        }

    async def _diagnose_node(self, state: _OrchestrationState) -> dict:
        """诊断节点：校验模型预算、调用保留自研的 AgentService.diagnose 并裁定停止条件。"""
        record = state["record"]
        request = state["request"]
        budget = state["budget"]
        index = state["round_index"]
        diagnosis_request = state["diagnosis_request"]
        round_ = record["rounds"][-1]
        budget = state["budget"]

        if budget.remaining <= 0:
            record["stop_reason"] = "model_budget_exhausted"
            self.degrade(record, "model_budget_exhausted")
            return {"stop": "model_budget_exhausted"}
        try:
            # 【保留自研】诊断调用、证据引用校验和退化语义仍由 AgentService 完成。
            diagnosis = await self.agent.diagnose(diagnosis_request, budget)
            round_["diagnosis"] = self.agent.context.clean(diagnosis.model_dump())
            self.event(record, "analyze", "completed", f"第 {index} 轮假设引用校验通过。")
        except AgentError as error:
            self.degrade(record, str(error))
            record["stop_reason"] = str(error)
            return {"stop": str(error)}

        # 以下是本项目自研的停止条件裁定，全部映射为图的条件边。
        target = record["budget"]["target_http"]
        remaining = target["limit"] - target["consumed"]
        if not remaining:
            record["stop_reason"] = "target_budget_exhausted"
            return {"stop": "target_budget_exhausted"}
        if index + 1 >= request.limits.max_rounds:
            record["stop_reason"] = "max_rounds_reached"
            return {"stop": "max_rounds_reached"}
        if state["stagnant"] >= 2:
            record["stop_reason"] = "no_progress"
            return {"stop": "no_progress"}
        if not diagnosis.analysis.hypotheses:
            record["stop_reason"] = "no_hypotheses"
            return {"stop": "no_hypotheses"}
        return {"diagnosis": diagnosis}

    async def _adapt_node(self, state: _OrchestrationState) -> dict:
        """补测节点：调用保留自研的 AgentService.adapt，经本地校验后更新下一轮计划。"""
        record = state["record"]
        request = state["request"]
        plan = state["plan"]
        index = state["round_index"]
        previous = state.get("previous", [])
        diagnosis = state["diagnosis"]
        round_ = record["rounds"][-1]
        budget = state["budget"]
        target = record["budget"]["target_http"]
        remaining = target["limit"] - target["consumed"]
        try:
            # 【保留自研】自适应补测的单因素变异/权限/引用过滤由 AgentService.adapt 保证。
            decision = await self.agent.adapt(
                AdaptRequest(
                    contract=request.contract,
                    plan=plan,
                    diagnosis=diagnosis,
                    previous_requests=previous,
                    remaining_requests=min(remaining, 50),
                    allow_mutating_followups=request.allow_mutating_followups,
                    round_index=index + 1,
                ),
                budget,
            )
            round_["adaptation"] = self.agent.context.clean(decision.model_dump())
            self.event(record, "strategize", "completed", decision.reason)
        except AgentError as error:
            record["stop_reason"] = str(error)
            self.degrade(record, str(error))
            return {"stop": str(error)}
        if not decision.continue_testing or decision.plan is None:
            record["stop_reason"] = "no_valid_candidates"
            return {"stop": "no_valid_candidates"}
        return {
            "previous": [*previous, *plan.requests],
            "plan": decision.plan,
            "round_index": index + 1,
        }

    async def loop(self, record, request, budget):
        """用 LangGraph 状态图驱动一次完整闭环（替代原手写 for 循环）。

        状态迁移：generate → execute → (diagnose → adapt → execute)*；
        任一节点写入 stop 标记或达到停止条件时，经条件边路由到 END。
        预算预留在 execute 节点内完成、同时在 finally 中保守结算，保持与原实现一致。
        """
        # 【LangGraph 重构】原手写 for 轮次循环已改为 StateGraph 条件边驱动，保留自研服务调用。
        graph = self._get_graph()
        initial_state: _OrchestrationState = {
            "record": record,
            "request": request,
            "budget": budget,
        }
        # 递归上限：每轮最多 execute→diagnose→adapt 三步，留出余量避免 GraphRecursionError。
        config = {"recursion_limit": max(50, request.limits.max_rounds * 4 + 10)}
        await graph.ainvoke(initial_state, config=config)

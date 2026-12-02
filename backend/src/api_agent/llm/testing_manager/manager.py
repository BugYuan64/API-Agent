"""后台模型测试任务生命周期管理器（多轮执行、轮间冷却、NDJSON 重连订阅与优雅回收）。"""

from __future__ import annotations

import asyncio
import copy
import logging
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from api_agent.infrastructure.config import Settings
from api_agent.infrastructure.database import Database
from api_agent.infrastructure.live import await_task_done, invoke_callback
from api_agent.infrastructure.orm import new_id, utc_now
from api_agent.infrastructure.privacy import Context
from api_agent.llm.testing import (
    build_initial_profile,
    build_probe_observation,
    build_protocol_headers,
    detect_protocol,
    probe_single_model,
)
from api_agent.llm.testing.protocol import create_async_client
from api_agent.llm.testing_manager.credentials import (
    ModelTestingConfigError,
    ModelTestRunActiveError,
    resolve_testing_credentials,
)
from api_agent.llm.testing_manager.live import LiveModelTestRun, build_case_link_block
from api_agent.llm.testing_manager.repository import ModelTestRepository, _secret_context
from api_agent.llm.testing_manager.summary import (
    _build_run_summary,
    _default_run_title,
    _derive_sub_case_status,
)
from api_agent.llm.testing_schemas import (
    ModelProfile,
    ModelTestAiSuiteSpec,
    ModelTestRunStartRequest,
    ModelTestSubCaseSnapshot,
    ProbeCheckName,
    ResolvedModelProtocol,
)

__all__ = [
    "COOLDOWN_SLICE_SECONDS",
    "DEFAULT_AI_BADGE",
    "MAX_ACTIVE_RUNS",
    "ModelTestManager",
    "_await_task_done",
    "_invoke_callback",
]

logger = logging.getLogger("api_agent")

DEFAULT_AI_BADGE = "AI 测试"
COOLDOWN_SLICE_SECONDS = 0.1
MAX_ACTIVE_RUNS = 4


async def _await_task_done(task: asyncio.Task[Any]) -> None:
    """事件驱动等待后台任务结束；调用方被取消时绝不取消后台任务本身。"""
    await await_task_done(task)


async def _invoke_callback(callback: Callable[..., Any] | None, payload: Any) -> None:
    if callback is None:
        return
    try:
        await invoke_callback(callback, payload)
    except Exception:  # noqa: BLE001 - 外部回调异常不得中断后台探测任务
        logger.warning("Model test callback failed", exc_info=True)


@dataclass
class _WorkerRunState:
    """仅存在于单个后台任务协程内的执行态容器，负责隔离进度与临时请求头。"""

    run_id: str
    live: LiveModelTestRun
    base_url: str
    used_saved_key: bool
    has_custom_api_key: bool
    resolved_protocol: ResolvedModelProtocol
    target_models: list[str]
    checks: list[ProbeCheckName]
    check_set: set[ProbeCheckName]
    timeout_seconds: float
    worker_count: int
    total_rounds: int
    initial_profiles: dict[str, ModelProfile]
    latest_profiles: dict[str, ModelProfile]
    headers: dict[str, str]
    extra_secrets: tuple[str, ...]
    secret_ctx: Context
    on_case_done: Callable[[dict[str, Any]], Any] | None
    sub_cases: list[dict[str, Any]] = field(default_factory=list)
    rounds_summary: list[dict[str, Any]] = field(default_factory=list)
    completed_rounds: int = 0
    state_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def ordered_snapshot_dicts(self) -> list[dict[str, Any]]:
        raw = [
            self.latest_profiles[mid].model_dump(mode="json")
            for mid in self.target_models
            if mid in self.latest_profiles
        ]
        return self.secret_ctx.clean(raw)


class ModelTestManager:
    """管理持久化、可重连、支持多轮冷却与 AI 套件的后台模型测试任务。"""

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings
        self.repo = ModelTestRepository(database)
        self.active: dict[str, asyncio.Task[Any]] = {}
        self.live: dict[str, LiveModelTestRun] = {}
        self._reserved: set[str] = set()
        self._cancel_reasons: dict[str, str] = {}

    async def start_manual_run(
        self,
        session: AsyncSession,
        payload: ModelTestRunStartRequest,
    ) -> dict[str, Any]:
        """启动持久化手动后台模型探测任务，立即返回初始任务详情。"""
        return await self._start_run(session, payload, on_case_done=None)

    async def start_ai_multi_round_run(
        self,
        session: AsyncSession,
        spec: ModelTestAiSuiteSpec,
        *,
        on_case_done: Callable[[dict[str, Any]], Any] | None = None,
    ) -> dict[str, Any]:
        """启动一条 AI 多轮模型探测任务（单条带 AI 标注的历史、轮间冷却与子用例回调）。"""
        payload = ModelTestRunStartRequest(
            base_url=spec.base_url,
            api_key=spec.api_key,
            use_saved_key=spec.use_saved_key,
            protocol=spec.protocol,
            models=spec.models,
            checks=spec.checks,
            timeout_seconds=spec.timeout_seconds,
            concurrency=spec.concurrency,
            cooldown_ms=spec.cooldown_ms,
            rounds=spec.rounds,
            title=spec.title,
            source="ai",
            badge=spec.badge or DEFAULT_AI_BADGE,
            discover_meta=spec.discover_meta,
            discovered_profiles=spec.discovered_profiles,
        )
        return await self._start_run(session, payload, on_case_done=on_case_done)

    async def _start_run(
        self,
        session: AsyncSession,
        payload: ModelTestRunStartRequest,
        *,
        on_case_done: Callable[[dict[str, Any]], Any] | None,
    ) -> dict[str, Any]:
        if len(self.active) + len(self._reserved) >= MAX_ACTIVE_RUNS:
            raise ModelTestingConfigError(
                "model_test_capacity_exceeded",
                "当前并发执行的模型探测任务过多，请稍后再试",
            )

        reservation_token = new_id()
        self._reserved.add(reservation_token)
        try:
            (
                resolved_base_url,
                resolved_api_key,
                used_saved_key,
                has_custom_api_key,
            ) = await resolve_testing_credentials(
                session,
                self.settings,
                base_url=payload.base_url,
                api_key=payload.api_key,
                use_saved_key=payload.use_saved_key,
            )
            # 读取完 LLM 设置后立即释放读事务，避免与下方 create_run 的写连接竞争。
            await session.rollback()
            resolved_protocol = detect_protocol(resolved_base_url, payload.protocol)
            source = payload.source
            badge = (
                payload.badge
                if payload.badge is not None
                else (DEFAULT_AI_BADGE if source == "ai" else None)
            )
            title = payload.title or _default_run_title(
                resolved_base_url,
                payload.models,
                source=source,
                rounds=payload.rounds,
            )

            discovered_map: dict[str, ModelProfile] = {}
            for prof in payload.discovered_profiles or []:
                if prof.id:
                    discovered_map[prof.id] = prof.model_copy(deep=True)

            initial_profiles: dict[str, ModelProfile] = {}
            for model_id in payload.models:
                if model_id in discovered_map:
                    initial_profiles[model_id] = discovered_map[model_id].model_copy(deep=True)
                else:
                    built = build_initial_profile(model_id, protocol=resolved_protocol)
                    if built is not None:
                        initial_profiles[model_id] = built

            initial_snapshot = [
                initial_profiles[mid].model_dump(mode="json")
                for mid in payload.models
                if mid in initial_profiles
            ]
            extra_secrets = (resolved_api_key,) if resolved_api_key else ()
            initial_detail = await self.repo.create_run(
                base_url=resolved_base_url,
                protocol=payload.protocol,
                resolved_protocol=resolved_protocol,
                used_saved_key=used_saved_key,
                has_custom_api_key=has_custom_api_key,
                timeout_seconds=payload.timeout_seconds,
                concurrency=payload.concurrency,
                checks=list(payload.checks),
                target_models=list(payload.models),
                cooldown_ms=payload.cooldown_ms,
                total_rounds=payload.rounds,
                title=title,
                source=source,
                badge=badge,
                status="running",
                discover_meta=payload.discover_meta,
                models_snapshot=initial_snapshot,
                started_at=utc_now(),
                extra_secrets=extra_secrets,
            )

            run_id = initial_detail["id"]
            live = LiveModelTestRun(initial_detail)
            self.live[run_id] = live

            # 仅在后台协程内部通过局部容器持有临时密钥，绝不挂到 self / live / DB。
            ephemeral_key_box = [resolved_api_key]
            resolved_api_key = ""

            task = asyncio.create_task(
                self._run_worker(
                    run_id=run_id,
                    live=live,
                    base_url=resolved_base_url,
                    ephemeral_key_box=ephemeral_key_box,
                    used_saved_key=used_saved_key,
                    has_custom_api_key=has_custom_api_key,
                    resolved_protocol=resolved_protocol,
                    target_models=list(payload.models),
                    checks=list(payload.checks),
                    timeout_seconds=payload.timeout_seconds,
                    concurrency=payload.concurrency,
                    total_rounds=payload.rounds,
                    cooldown_ms=payload.cooldown_ms,
                    initial_profiles=initial_profiles,
                    on_case_done=on_case_done,
                ),
                name=f"model-test-{run_id[:8]}",
            )
            self.active[run_id] = task

            def _on_task_done(_completed: asyncio.Task[Any]) -> None:
                ephemeral_key_box[0] = ""
                self.active.pop(run_id, None)
                self.live.pop(run_id, None)
                self._cancel_reasons.pop(run_id, None)
                live.terminal = True
                live.notify()

            task.add_done_callback(_on_task_done)
        finally:
            self._reserved.discard(reservation_token)
        return initial_detail

    async def _cooldown(self, live: LiveModelTestRun, cooldown_ms: int) -> None:
        """轮间可中断短切片冷却，确保取消请求能在百毫秒内响应。"""
        live.stage = "cooling_down"
        live.current_models = []
        remaining = int(cooldown_ms)
        live.cooldown_remaining_ms = remaining
        live.notify()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + (remaining / 1000.0)
        last_notify = loop.time()
        while True:
            left_s = deadline - loop.time()
            if left_s <= 0:
                break
            await asyncio.sleep(min(COOLDOWN_SLICE_SECONDS, left_s))
            now = loop.time()
            left_ms = max(0, int(round((deadline - now) * 1000)))
            if left_ms != live.cooldown_remaining_ms and (
                now - last_notify >= 0.25 or left_ms == 0
            ):
                live.cooldown_remaining_ms = left_ms
                live.notify()
                last_notify = now
        live.cooldown_remaining_ms = None
        live.stage = "executing"
        live.notify()

    async def _probe_model_case(
        self,
        client: httpx.AsyncClient,
        state: _WorkerRunState,
        *,
        semaphore: asyncio.Semaphore,
        round_idx: int,
        done_rounds: int,
        case_index: int,
        model_id: str,
        round_profiles: dict[str, ModelProfile],
        round_latencies: list[float],
    ) -> None:
        """在并发信号量下探测单个模型子用例，落库进度并触发外部回调。"""
        live = state.live
        async with semaphore:
            async with state.state_lock:
                if model_id not in live.current_models:
                    live.current_models = [*live.current_models, model_id]
                live.notify()

            base_profile = state.initial_profiles.get(model_id)
            profile = await probe_single_model(
                client,
                state.base_url,
                state.headers,
                model_id,
                state.check_set,
                state.resolved_protocol,
                initial_profile=base_profile.model_copy(deep=True)
                if base_profile is not None
                else None,
            )

            observation = build_probe_observation(
                profile,
                base_url=state.base_url,
                protocol=state.resolved_protocol,
                checks=state.checks,
            )
            sub_status = _derive_sub_case_status(profile, state.check_set)
            case_id = f"r{round_idx}:{model_id}"
            label = f"第 {round_idx} 轮 · {model_id}" if state.total_rounds > 1 else model_id
            request_snapshot = {
                "base_url": state.base_url,
                "protocol": state.resolved_protocol,
                "endpoint_path": observation["endpoint_path"],
                "model_id": model_id,
                "checks": list(state.checks),
                "timeout_seconds": state.timeout_seconds,
                "used_saved_key": state.used_saved_key,
                "has_custom_api_key": state.has_custom_api_key,
                "round_index": round_idx,
            }
            sub_case_model = ModelTestSubCaseSnapshot(
                case_id=case_id,
                round_index=round_idx,
                case_index=case_index,
                label=label,
                model_id=model_id,
                checks=list(state.checks),
                status=sub_status,
                latency_ms=observation["latency_ms"],
                ttft_ms=observation["ttft_ms"],
                request_snapshot=request_snapshot,
                observation=observation,
                profile=profile,
                created_at=utc_now(),
            )
            sub_case_dict = state.secret_ctx.clean(sub_case_model.model_dump(mode="json"))
            profile = ModelProfile.model_validate(sub_case_dict["profile"])

            case_link = build_case_link_block(
                run_id=state.run_id,
                case_id=case_id,
                round_index=round_idx,
                label=label,
                status=sub_status,
            )

            async with state.state_lock:
                live.current_models = [mid for mid in live.current_models if mid != model_id]
                state.latest_profiles[model_id] = profile
                round_profiles[model_id] = profile
                if isinstance(sub_case_dict.get("latency_ms"), (int, float)):
                    round_latencies.append(float(sub_case_dict["latency_ms"]))
                state.sub_cases.append(sub_case_dict)
                snapshot_dicts = state.ordered_snapshot_dicts()
                summary_json, summary_text = _build_run_summary(
                    target_models=state.target_models,
                    latest_profiles=state.latest_profiles,
                    sub_cases=state.sub_cases,
                    check_set=state.check_set,
                    completed_rounds=done_rounds,
                    total_rounds=state.total_rounds,
                )
                summary_json = state.secret_ctx.clean(summary_json)
                summary_text = state.secret_ctx.text(summary_text)
                live.record["models_snapshot"] = snapshot_dicts
                # sub_case_dict 创建时已完成一次性脱敏且不再修改，浅拷贝列表即可隔离并发读。
                live.record["sub_cases"] = list(state.sub_cases)
                live.record["sub_case_count"] = len(state.sub_cases)
                live.record["summary"] = summary_json
                live.record["summary_text"] = summary_text
                await self.repo.update_progress(
                    state.run_id,
                    completed_rounds=done_rounds,
                    models_snapshot=snapshot_dicts,
                    rounds_json=state.rounds_summary,
                    sub_cases_json=state.sub_cases,
                    summary_json=summary_json,
                    summary_text=summary_text,
                    pre_scrubbed=True,
                )
                live.notify()

            await _invoke_callback(state.on_case_done, case_link)

    async def _execute_round(
        self,
        client: httpx.AsyncClient,
        state: _WorkerRunState,
        round_idx: int,
    ) -> None:
        """并发执行单轮目标模型探测并落库本轮汇总指标。"""
        live = state.live
        live.current_round = round_idx
        live.stage = "executing"
        live.cooldown_remaining_ms = None
        live.notify()

        round_profiles: dict[str, ModelProfile] = {}
        round_latencies: list[float] = []
        semaphore = asyncio.Semaphore(state.worker_count)
        done_rounds = state.completed_rounds

        probe_tasks = [
            asyncio.create_task(
                self._probe_model_case(
                    client,
                    state,
                    semaphore=semaphore,
                    round_idx=round_idx,
                    done_rounds=done_rounds,
                    case_index=idx,
                    model_id=mid,
                    round_profiles=round_profiles,
                    round_latencies=round_latencies,
                )
            )
            for idx, mid in enumerate(state.target_models)
        ]
        try:
            await asyncio.gather(*probe_tasks)
        finally:
            for task in probe_tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*probe_tasks, return_exceptions=True)

        state.completed_rounds = round_idx
        round_entry = {
            "round": round_idx,
            "tested_count": len(round_profiles),
            "available_count": sum(
                1 for p in round_profiles.values() if p.availability.status == "available"
            ),
            "error_count": sum(
                1 for p in round_profiles.values() if p.availability.status == "error"
            ),
            "case_ids": [f"r{round_idx}:{mid}" for mid in state.target_models],
            "avg_latency_ms": round(sum(round_latencies) / len(round_latencies), 2)
            if round_latencies
            else None,
        }
        state.rounds_summary.append(round_entry)
        snapshot_dicts = state.ordered_snapshot_dicts()
        summary_json, summary_text = _build_run_summary(
            target_models=state.target_models,
            latest_profiles=state.latest_profiles,
            sub_cases=state.sub_cases,
            check_set=state.check_set,
            completed_rounds=state.completed_rounds,
            total_rounds=state.total_rounds,
        )
        summary_json = state.secret_ctx.clean(summary_json)
        summary_text = state.secret_ctx.text(summary_text)
        live.record["completed_rounds"] = state.completed_rounds
        live.record["rounds"] = list(state.rounds_summary)
        live.record["summary"] = summary_json
        live.record["summary_text"] = summary_text
        await self.repo.update_progress(
            state.run_id,
            completed_rounds=state.completed_rounds,
            models_snapshot=snapshot_dicts,
            rounds_json=state.rounds_summary,
            sub_cases_json=state.sub_cases,
            summary_json=summary_json,
            summary_text=summary_text,
            pre_scrubbed=True,
        )
        live.notify()

    async def _finalize_worker_run(
        self,
        state: _WorkerRunState,
        *,
        status: str,
        error_message: str | None,
        suppress_repo_error: bool = False,
    ) -> None:
        """写入任务终态快照并同步更新内存实时视图。"""
        snapshot_dicts = state.ordered_snapshot_dicts()
        summary_json, summary_text = _build_run_summary(
            target_models=state.target_models,
            latest_profiles=state.latest_profiles,
            sub_cases=state.sub_cases,
            check_set=state.check_set,
            completed_rounds=state.completed_rounds,
            total_rounds=state.total_rounds,
        )
        live = state.live
        try:
            final_detail = await self.repo.finish_run(
                state.run_id,
                status=status,
                completed_rounds=state.completed_rounds,
                models_snapshot=snapshot_dicts,
                rounds_json=state.rounds_summary,
                sub_cases_json=state.sub_cases,
                summary_json=summary_json,
                summary_text=summary_text,
                error_message=error_message,
                extra_secrets=state.extra_secrets,
            )
            live.record = final_detail
        except Exception:  # noqa: BLE001
            if not suppress_repo_error:
                raise
            live.record["status"] = status
            live.record["error_message"] = error_message
        live.stage = "finished"
        live.terminal = True

    async def _run_worker(
        self,
        *,
        run_id: str,
        live: LiveModelTestRun,
        base_url: str,
        ephemeral_key_box: list[str],
        used_saved_key: bool,
        has_custom_api_key: bool,
        resolved_protocol: ResolvedModelProtocol,
        target_models: list[str],
        checks: list[ProbeCheckName],
        timeout_seconds: float,
        concurrency: int,
        total_rounds: int,
        cooldown_ms: int,
        initial_profiles: dict[str, ModelProfile],
        on_case_done: Callable[[dict[str, Any]], Any] | None,
    ) -> None:
        """执行单轮或多轮模型并发探测，持续落库并在 finally 中回收全部句柄与临时密钥。"""
        ephemeral_key = ephemeral_key_box[0]
        ephemeral_key_box[0] = ""
        extra_secrets: tuple[str, ...] = (ephemeral_key,) if ephemeral_key else ()
        secret_ctx = _secret_context(extra_secrets)
        headers = build_protocol_headers(resolved_protocol, ephemeral_key)
        trust_env = bool(getattr(self.settings, "trust_system_proxy", False))
        worker_count = min(max(1, concurrency), max(1, len(target_models)))

        state = _WorkerRunState(
            run_id=run_id,
            live=live,
            base_url=base_url,
            used_saved_key=used_saved_key,
            has_custom_api_key=has_custom_api_key,
            resolved_protocol=resolved_protocol,
            target_models=target_models,
            checks=checks,
            check_set=set(checks),
            timeout_seconds=timeout_seconds,
            worker_count=worker_count,
            total_rounds=total_rounds,
            initial_profiles=initial_profiles,
            latest_profiles={
                mid: prof.model_copy(deep=True) for mid, prof in initial_profiles.items()
            },
            headers=headers,
            extra_secrets=extra_secrets,
            secret_ctx=secret_ctx,
            on_case_done=on_case_done,
        )

        try:
            async with create_async_client(timeout=timeout_seconds, trust_env=trust_env) as client:
                for round_idx in range(1, total_rounds + 1):
                    await self._execute_round(client, state, round_idx)
                    if round_idx < total_rounds and cooldown_ms > 0:
                        await self._cooldown(live, cooldown_ms)

            await self._finalize_worker_run(
                state, status="completed", error_message=None, suppress_repo_error=False
            )
        except asyncio.CancelledError:
            cancel_reason = self._cancel_reasons.get(run_id) or "任务已取消"
            await self._finalize_worker_run(
                state, status="cancelled", error_message=cancel_reason, suppress_repo_error=True
            )
        except Exception as exc:  # noqa: BLE001 - 后台任务异常落库而非未处理崩溃
            raw_error = f"{type(exc).__name__}: {exc}"
            clean_error = secret_ctx.text(raw_error)
            await self._finalize_worker_run(
                state, status="error", error_message=clean_error, suppress_repo_error=True
            )
        finally:
            # 显式清空内存中的临时密钥、请求头和活跃句柄。
            ephemeral_key = ""
            ephemeral_key_box[0] = ""
            extra_secrets = ()
            state.extra_secrets = ()
            headers.clear()
            live.current_models = []
            live.cooldown_remaining_ms = None
            live.stage = "finished"
            live.terminal = True
            self.active.pop(run_id, None)
            self.live.pop(run_id, None)
            self._cancel_reasons.pop(run_id, None)
            live.notify()

    async def subscribe(
        self,
        run_id: str,
        *,
        heartbeat_seconds: float = 10.0,
    ) -> AsyncIterator[dict[str, Any]]:
        """可重连的 NDJSON 进度流：先回放当前快照，再推送增量 progress/cooling_down/done 帧。

        客户端断开观察流时仅退出本生成器，绝不取消后台探测任务。
        """
        live = self.live.get(run_id)
        if live is None:
            stored = await self.repo.get_run(run_id)
            if stored is None:
                raise LookupError("model_test_run_not_found")
            static_live = LiveModelTestRun(stored)
            static_live.stage = "finished"
            static_live.terminal = True
            frame = static_live.snapshot_frame(sent_cases=0)
            yield {"type": "done", "snapshot": True, **frame, "run": stored}
            return

        sent_cases = 0
        first = True
        should_emit = True
        while True:
            changed = live.changed
            if should_emit:
                frame = live.snapshot_frame(sent_cases=sent_cases)
                sent_cases += len(frame["new_sub_cases"])
                terminal = live.terminal or frame["status"] not in {"queued", "running"}

                if terminal:
                    latest_run = await self.repo.get_run(run_id) or copy.deepcopy(live.record)
                    yield {
                        "type": "done",
                        **({"snapshot": True} if first else {}),
                        **frame,
                        "run": latest_run,
                    }
                    return

                frame_type = "cooling_down" if frame["stage"] == "cooling_down" else "progress"
                if first:
                    yield {"type": frame_type, "snapshot": True, **frame}
                    first = False
                else:
                    yield {"type": frame_type, **frame}

            try:
                await asyncio.wait_for(changed.wait(), timeout=heartbeat_seconds)
                should_emit = True
            except TimeoutError:
                yield {"type": "heartbeat"}
                should_emit = False
                continue

            if run_id not in self.live and not live.terminal:
                stored = await self.repo.get_run(run_id)
                if stored is not None and stored.get("status") not in {"queued", "running"}:
                    live.record = stored
                    live.stage = "finished"
                    live.terminal = True

    async def wait_for_completion(self, run_id: str) -> dict[str, Any]:
        """事件驱动等待指定任务完成，返回持久化终态详情；等待方取消不影响后台任务。"""
        task = self.active.get(run_id)
        if task is not None and not task.done():
            await _await_task_done(task)
        stored = await self.repo.get_run(run_id)
        if stored is None:
            raise LookupError("model_test_run_not_found")
        return stored

    async def cancel(self, run_id: str, *, reason: str = "任务已取消") -> dict[str, Any]:
        """显式取消指定模型探测任务，等待后台收尾并保留已完成子用例。"""
        task = self.active.get(run_id)
        if task is not None and not task.done():
            self._cancel_reasons[run_id] = reason
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        stored = await self.repo.get_run(run_id)
        if stored is None:
            raise LookupError("model_test_run_not_found")
        if stored["status"] in {"queued", "running"}:
            stored = await self.repo.finish_run(
                run_id,
                status="cancelled",
                error_message=reason,
            )
            self.active.pop(run_id, None)
            live = self.live.pop(run_id, None)
            if live is not None:
                live.record = stored
                live.stage = "finished"
                live.terminal = True
                live.notify()
        return stored

    def active_runs(self) -> list[dict[str, Any]]:
        """返回当前所有运行中的模型探测任务摘要列表，供跨页切回重连。"""
        items: list[dict[str, Any]] = []
        for run_id, live in list(self.live.items()):
            if run_id in self.active and not live.terminal:
                items.append(live.active_item())
        return items

    def is_active(self, run_id: str) -> bool:
        """判断指定任务当前是否处于活跃执行状态。"""
        task = self.active.get(run_id)
        return task is not None and not task.done()

    async def delete_run(self, run_id: str) -> bool:
        """仅允许删除终态任务；若任务仍在运行则抛出 ``ModelTestRunActiveError``。"""
        if self.is_active(run_id):
            raise ModelTestRunActiveError("model_test_run_active")
        stored = await self.repo.get_run(run_id)
        if stored is None:
            return False
        if stored.get("status") in {"queued", "running"}:
            raise ModelTestRunActiveError("model_test_run_active")
        return await self.repo.delete_run(run_id)

    async def clear_terminal_runs(self) -> list[str]:
        """清理所有终态历史记录（自动跳过活跃任务），返回被删除的任务 ID 列表。"""
        return await self.repo.clear_terminal_runs(exclude_ids=set(self.active.keys()))

    async def recover(self) -> int:
        """应用启动恢复：将遗留的 queued/running 任务标记为 interrupted。"""
        return await self.repo.recover()

    async def shutdown(self) -> None:
        """应用关闭时取消并回收全部在跑模型探测任务及底层 httpx 资源。"""
        active_ids = list(self.active.keys())
        if not active_ids:
            return
        await asyncio.gather(
            *(self.cancel(run_id, reason="服务关闭导致任务取消") for run_id in active_ids),
            return_exceptions=True,
        )

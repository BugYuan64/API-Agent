"""Regression tests for LangGraph assistant orchestration, retry merge, and intent precedence."""

from __future__ import annotations

import json
import textwrap
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import select
from support.local_server import LocalServer

from api_agent.acceptance.models import AcceptanceRun
from api_agent.acceptance.workbench_collab import (
    has_explicit_case_generation_intent,
    has_reuse_only_case_intent,
)
from api_agent.assistant.graph import run_assistant_graph
from api_agent.assistant.models import AssistantMessageRecord, AssistantThreadRecord
from api_agent.llm.schemas import ChatMessage, FunctionCall, ToolCall


def _sse_tool_call_chunks(call_id: str, name: str, arguments: dict[str, Any]) -> list[str]:
    args_json = json.dumps(arguments, ensure_ascii=False)
    part1 = args_json[: max(1, len(args_json) // 2)]
    part2 = args_json[len(part1) :]
    chunk1 = json.dumps(
        {
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": call_id,
                                "type": "function",
                                "function": {"name": name, "arguments": part1},
                            }
                        ],
                    },
                }
            ]
        },
        ensure_ascii=False,
    )
    chunk2 = json.dumps(
        {
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "tool_calls": [
                            {"index": 0, "function": {"arguments": part2}},
                        ]
                    },
                    "finish_reason": "tool_calls",
                }
            ]
        },
        ensure_ascii=False,
    )
    return [f"data: {chunk1}\n\n", f"data: {chunk2}\n\n", "data: [DONE]\n\n"]


def _sse_text_chunks(*lines: str) -> list[str]:
    chunks: list[str] = []
    for idx, text in enumerate(lines):
        payload = {
            "choices": [
                {
                    "index": 0,
                    "delta": {"content": text},
                    **({"finish_reason": "stop"} if idx == len(lines) - 1 else {}),
                }
            ]
        }
        chunks.append(f"data: {json.dumps(payload, ensure_ascii=False)}\n\n")
    chunks.append("data: [DONE]\n\n")
    return chunks


async def test_assistant_langgraph_state_graph_executes_multi_hop_and_limit():
    """LangGraph StateGraph drives llm_turn -> execute_tools -> llm_turn and max_hops fallback."""
    turns_seen: list[bool] = []
    executed: list[str] = []
    after_tools_count = 0

    async def _completion_turn(messages: list[ChatMessage], *, use_tools: bool):
        turns_seen.append(use_tools)
        if len(turns_seen) == 1:
            return (
                "",
                [
                    ToolCall(
                        id="tc-1",
                        function=FunctionCall(name="inspect_workbench_test_plan", arguments={}),
                    )
                ],
                False,
            )
        if len(turns_seen) == 2:
            return (
                "",
                [
                    ToolCall(
                        id="tc-2",
                        function=FunctionCall(
                            name="run_workbench_collaborative_test", arguments={}
                        ),
                    )
                ],
                False,
            )
        return "LangGraph 汇总完成", [], False

    async def _execute_tools(tool_calls: list[ToolCall], state):
        for tc in tool_calls:
            executed.append(tc.function.name)
        primary_id = (
            "run-primary-1"
            if any(tc.function.name == "run_workbench_collaborative_test" for tc in tool_calls)
            else state.get("primary_workbench_run_id")
        )
        return (
            [
                ChatMessage(
                    role="tool",
                    name=tc.function.name,
                    tool_call_id=tc.id,
                    content='{"ok": true}',
                )
                for tc in tool_calls
            ],
            primary_id,
        )

    def _after_tools():
        nonlocal after_tools_count
        after_tools_count += 1

    res = await run_assistant_graph(
        messages=[ChatMessage(role="user", content="开始测试")],
        max_hops=2,
        tools_enabled=True,
        run_completion_turn=_completion_turn,
        execute_tool_calls=_execute_tools,
        on_after_tools=_after_tools,
    )
    assert res["final_text"] == "LangGraph 汇总完成"
    assert res["hop"] == 2
    assert res["primary_workbench_run_id"] == "run-primary-1"
    assert executed == ["inspect_workbench_test_plan", "run_workbench_collaborative_test"]
    assert after_tools_count == 2
    # 3rd call hit summarize_after_limit with use_tools=False
    assert turns_seen == [True, True, False]


def test_explicit_regeneration_prefix_overrides_trailing_reuse_boilerplate():
    """显式「重新生成接口/测试用例」优先于快捷模板尾部「复用已有用例」，且不误判文档生成。"""
    prompt_with_boilerplate = (
        "重新生成接口，并测试当前工作台勾选的全部目标 URL 与接口，"
        "复用已有用例、首次仅对未生成用例的接口补齐后给出清晰诊断结论。"
    )
    assert has_reuse_only_case_intent(prompt_with_boilerplate) is False
    assert has_explicit_case_generation_intent(prompt_with_boilerplate) is True

    prompt_regen_cases = "重新生成接口测试用例，并复用已有用例模板跑完"
    assert has_reuse_only_case_intent(prompt_regen_cases) is False
    assert has_explicit_case_generation_intent(prompt_regen_cases) is True

    prompt_doc_only = "重新生成接口文档，然后测试当前接口，复用已有用例"
    assert has_reuse_only_case_intent(prompt_doc_only) is True
    assert has_explicit_case_generation_intent(prompt_doc_only) is False

    prompt_forbid = "不要重新生成测试用例，直接复用已有用例测试"
    assert has_reuse_only_case_intent(prompt_forbid) is True
    assert has_explicit_case_generation_intent(prompt_forbid) is False

    prompt_reuse_with_count = "复用已有用例，仅对未生成用例的接口首次生成每接口 5 条用例"
    assert has_reuse_only_case_intent(prompt_reuse_with_count) is True
    assert has_explicit_case_generation_intent(prompt_reuse_with_count) is False


async def test_retry_failed_workbench_endpoints_merges_in_place_and_keeps_single_thread(
    app, client
):
    """复测失败子集必须原地合并回主验收运行：不丢未复测接口、不翻转真实缺陷裁定、不分裂线程。"""
    flaky_calls = 0
    target_app = FastAPI()

    @target_app.get("/api/ok1")
    async def ok1():
        return {"ok": True, "item": 1}

    @target_app.get("/api/ok2")
    async def ok2():
        return {"ok": True, "item": 2}

    @target_app.get("/api/leak/{item_id}")
    async def leak(item_id: str):
        if not item_id.isdigit():
            return JSONResponse(
                {
                    "code": 500,
                    "message": (
                        "Failed to convert value of type 'java.lang.String' to required type "
                        "'java.lang.Long'; org.springframework.web.method.annotation."
                        "MethodArgumentTypeMismatchException"
                    ),
                },
                status_code=500,
            )
        return {"id": int(item_id), "name": "ok"}

    @target_app.get("/api/flaky")
    async def flaky():
        nonlocal flaky_calls
        flaky_calls += 1
        # Fail during initial round (round 0 + readonly followup round 1), pass on agent retry.
        if flaky_calls <= 2:
            return JSONResponse({"ok": False, "reason": "transient"}, status_code=503)
        return {"ok": True, "attempt": flaky_calls}

    target_server = await LocalServer(target_app).start()

    llm_calls: list[dict[str, Any]] = []
    mock_llm = FastAPI()

    @mock_llm.post("/v1/chat/completions")
    async def mock_completions(request: Request):
        body = await request.json()
        llm_calls.append(body)
        # Non-streaming calls (e.g. case generator) fail cleanly to trigger deterministic cases.
        if not body.get("stream"):
            return JSONResponse({"error": "use deterministic"}, status_code=400)

        stream_idx = sum(1 for item in llm_calls if item.get("stream"))
        if stream_idx == 1:
            chunks = _sse_tool_call_chunks(
                "call_wb_1",
                "run_workbench_collaborative_test",
                {"cases_per_endpoint": 2},
            )
        elif stream_idx == 2:
            chunks = _sse_tool_call_chunks(
                "call_wb_retry",
                "retry_failed_workbench_endpoints",
                {
                    "endpoint_keys": ["GET /api/flaky"],
                    "guidance": "仅复测瞬时异常接口 GET /api/flaky",
                    "cases_per_endpoint": 1,
                },
            )
        else:
            tool_msg = body["messages"][-1]
            retry_payload = json.loads(tool_msg["content"])
            assert retry_payload.get("merged_into_run_id") == retry_payload.get("run_id")
            assert retry_payload.get("verdict") == "failed"
            chunks = _sse_text_chunks(
                "### 测试诊断与建议（存在失败项）\n",
                (
                    "已复测 `GET /api/flaky` 并原地合并回主运行，"
                    "`GET /api/leak/{item_id}` 存在真实类型泄露缺陷。"
                ),
            )

        async def _gen():
            for chunk in chunks:
                yield chunk

        return StreamingResponse(_gen(), media_type="text/event-stream")

    llm_server = await LocalServer(mock_llm).start()
    try:
        await client.put(
            "/api/settings/llm",
            json={
                "enabled": True,
                "base_url": f"{llm_server.base_url}/v1",
                "model": "fixture-langgraph",
            },
        )
        proj = (await client.post("/api/projects", json={"name": "RetryMergeProj"})).json()
        project_id = proj["id"]
        spec_yaml = textwrap.dedent(
            f"""
            openapi: 3.1.0
            info:
              title: Retry Merge Spec
              version: 1.0.0
            servers:
              - url: {target_server.base_url}
            paths:
              /api/ok1:
                get:
                  summary: OK 1
                  responses:
                    '200':
                      description: ok
              /api/ok2:
                get:
                  summary: OK 2
                  responses:
                    '200':
                      description: ok
              /api/leak/{{item_id}}:
                get:
                  summary: Leak endpoint
                  parameters:
                    - name: item_id
                      in: path
                      required: true
                      schema:
                        type: integer
                  responses:
                    '200':
                      description: ok
              /api/flaky:
                get:
                  summary: Flaky endpoint
                  responses:
                    '200':
                      description: ok
            """
        )
        imp = await client.post(
            "/api/projects/import/openapi/commit",
            json={"project_id": project_id, "filename": "spec.yaml", "content": spec_yaml},
        )
        assert imp.status_code == 201, imp.text
        targets = (await client.get(f"/api/projects/{project_id}/targets")).json()
        target_ids = [t["id"] for t in targets if t["bound"]]
        assert len(target_ids) == 1

        start_resp = await client.post(
            "/api/assistant/runs",
            json={
                "scope": "workbench",
                "messages": [{"role": "user", "content": "请测试当前勾选的全部接口"}],
                "current_test": {
                    "page": "workbench",
                    "project_id": project_id,
                    "selected_target_url_ids": target_ids,
                    "selected_endpoint_keys": [
                        "GET /api/ok1",
                        "GET /api/ok2",
                        "GET /api/leak/{item_id}",
                        "GET /api/flaky",
                    ],
                },
            },
        )
        assert start_resp.status_code == 202, start_resp.text
        assistant_run_id = start_resp.json()["run_id"]
        live_resp = await client.get(f"/api/assistant/runs/{assistant_run_id}/live")
        assert live_resp.status_code == 200, live_resp.text
        frames = [json.loads(line) for line in live_resp.text.splitlines() if line.strip()]

        # 1. Only ONE run_bound frame emitted (retry did NOT re-bind or wipe workbench).
        run_bound_frames = [f for f in frames if f.get("type") == "run_bound"]
        assert len(run_bound_frames) == 1
        primary_run_id = run_bound_frames[0]["history_id"]

        # 2. form_patch with action=run_updated emitted for the same parent run.
        run_updated_patches = [
            f["patch"]
            for f in frames
            if f.get("type") == "form_patch"
            and isinstance(f.get("patch"), dict)
            and f["patch"].get("action") == "run_updated"
        ]
        assert len(run_updated_patches) == 1
        assert run_updated_patches[0]["run_id"] == primary_run_id
        assert run_updated_patches[0]["retried_endpoint_keys"] == ["GET /api/flaky"]
        assert frames[-1]["type"] == "done"
        assert frames[-1]["history_id"] == primary_run_id

        # 3. Only ONE AcceptanceRun row persists in DB (child retry run was deleted after merge).
        runs_list = (await client.get(f"/api/projects/{project_id}/acceptance-runs")).json()
        assert len(runs_list) == 1
        assert runs_list[0]["id"] == primary_run_id

        # 4. Parent run preserves ALL 4 endpoints with accurate merged statuses & failed verdict.
        detail = (await client.get(f"/api/acceptance-runs/{primary_run_id}")).json()
        assert detail["verdict"] == "failed"
        assert len(detail["url_summaries"]) == 1
        ep_map = {ep["endpoint_key"]: ep for ep in detail["url_summaries"][0]["endpoints"]}
        assert set(ep_map.keys()) == {
            "GET /api/ok1",
            "GET /api/ok2",
            "GET /api/leak/{item_id}",
            "GET /api/flaky",
        }
        assert ep_map["GET /api/ok1"]["status"] == "passed"
        assert ep_map["GET /api/ok2"]["status"] == "passed"
        assert ep_map["GET /api/leak/{item_id}"]["status"] == "failed"
        assert ep_map["GET /api/flaky"]["status"] == "passed"
        assert ep_map["GET /api/flaky"].get("retried") is True
        assert any(r["kind"] == "agent_retry" for r in detail["rounds"])

        # 5. Only ONE assistant thread exists with both user & assistant messages (zero orphans).
        async with app.state.database.session() as session:
            threads = list((await session.scalars(select(AssistantThreadRecord))).all())
            assert len(threads) == 1
            assert threads[0].history_id == primary_run_id
            msgs = list(
                (
                    await session.scalars(
                        select(AssistantMessageRecord)
                        .where(AssistantMessageRecord.thread_id == threads[0].id)
                        .order_by(AssistantMessageRecord.created_at.asc())
                    )
                ).all()
            )
            assert [m.role for m in msgs] == ["user", "assistant"]
    finally:
        await llm_server.stop()
        await target_server.stop()


async def test_acceptance_cancel_persists_ended_at_without_attribute_error(app, client):
    """AcceptanceRunManager.cancel() 提前取消处于 queued/running 的记录时应安全写入 ended_at。"""
    proj = (await client.post("/api/projects", json={"name": "CancelTestProj"})).json()
    project_id = proj["id"]
    async with app.state.database.session() as session:
        run = AcceptanceRun(
            project_id=project_id,
            name="Queued Run",
            status="queued",
            verdict="pending",
        )
        session.add(run)
        await session.commit()
        run_id = run.id

    cancelled = await app.state.acceptance_runs.cancel(run_id)
    assert cancelled.status == "cancelled"
    assert cancelled.ended_at is not None

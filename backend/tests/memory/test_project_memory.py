"""End-to-end and unit tests for V1 workbench project-level long-term memory.

Covers all three V1 acceptance criteria plus security, deduplication, budgeting, and degradation:
1. Cross-session persistence across app restart and strict project isolation.
2. Source traceability (clickable memory_ref blocks) and immediate effect of edit/delete.
3. Scope clarity for findings after environment switch or catalog version upgrade.
4. Ownership validation, secret redaction, semantic-key/evidence dedupe, budget caps, and fallback.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
import sqlite3
import textwrap
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from alembic import command
from alembic.config import Config
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from support.local_server import LocalServer

from api_agent.infrastructure.config import Settings
from api_agent.infrastructure.database import BACKEND_ROOT
from api_agent.main import create_app
from api_agent.memory.service import MAX_MEMORY_PROMPT_CHARS, ProjectMemoryService


def _sse_text_chunks(*lines: str) -> list[str]:
    chunks: list[str] = []
    for idx, text in enumerate(lines):
        is_last = idx == len(lines) - 1
        payload = {
            "choices": [
                {
                    "index": 0,
                    "delta": {"content": text},
                    **({"finish_reason": "stop"} if is_last else {}),
                }
            ]
        }
        chunks.append(f"data: {json.dumps(payload, ensure_ascii=False)}\n\n")
    chunks.append("data: [DONE]\n\n")
    return chunks


async def _collect_ndjson(client: httpx.AsyncClient, url: str) -> list[dict[str, Any]]:
    response = await client.get(url)
    assert response.status_code == 200, response.text
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def _build_orders_service(*, fail_last_page: bool = True) -> FastAPI:
    app = FastAPI()

    @app.get("/api/orders")
    async def list_orders(page: int = 1, page_size: int = 10):
        if fail_last_page:
            return JSONResponse(
                {"code": "500", "items": [], "error": "pagination last page empty"},
                status_code=500,
            )
        return {"code": "200", "items": [{"id": 1, "status": "paid"}], "page": page}

    @app.get("/api/health")
    async def health():
        return {"status": "ok"}

    return app


@contextlib.asynccontextmanager
async def _running_app(app: FastAPI):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task


async def _wait_run_done(client: httpx.AsyncClient, run_id: str, timeout: float = 15.0) -> dict:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        res = await client.get(f"/api/acceptance-runs/{run_id}")
        assert res.status_code == 200
        detail = res.json()
        if detail["status"] not in {"queued", "running"}:
            return detail
        await asyncio.sleep(0.05)
    raise AssertionError(f"acceptance run {run_id} did not finish within {timeout}s")


async def _import_orders_project(
    client: httpx.AsyncClient,
    *,
    name: str,
    base_url: str,
    project_id: str | None = None,
    version_tag: str = "1.0.0",
) -> tuple[str, list[dict[str, Any]]]:
    spec_yaml = textwrap.dedent(
        f"""
        openapi: 3.1.0
        info:
          title: {name}
          version: {version_tag}
        servers:
          - url: {base_url}
            description: 测试节点 A
        paths:
          /api/orders:
            get:
              summary: 订单列表
              parameters:
                - name: page
                  in: query
                  required: false
                  schema: {{ type: integer, default: 1 }}
              responses:
                '200':
                  description: ok
          /api/health:
            get:
              summary: 健康检查
              responses:
                '200':
                  description: ok
        """
    ).strip()
    body: dict[str, Any] = {
        "content": spec_yaml,
        "filename": f"orders-{version_tag}.yaml",
    }
    if project_id:
        body["project_id"] = project_id
    else:
        body["project_name"] = name
    res = await client.post("/api/projects/import/openapi/commit", json=body)
    assert res.status_code == 201, res.text
    pid = res.json()["project"]["id"]
    targets = (await client.get(f"/api/projects/{pid}/targets")).json()
    return pid, targets


def test_alembic_0012_project_memories_roundtrip(tmp_path: Path):
    """验证 0012 迁移可在空库完成 upgrade -> downgrade -> upgrade 并创建 project_memories。"""
    db_file = tmp_path / "mig_0012.db"
    settings = Settings(database_url=f"sqlite:///{db_file.as_posix()}")
    cfg = Config()
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", settings.sync_database_url.replace("%", "%%"))
    cfg.attributes["settings"] = settings

    command.upgrade(cfg, "20261205_0012")
    con = sqlite3.connect(db_file)
    try:
        tables = sorted(
            r[0]
            for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        )
        business = [t for t in tables if t != "alembic_version"]
        assert len(business) == 25
        assert "project_memories" in business
        cols = {r[1] for r in con.execute("PRAGMA table_info(project_memories)").fetchall()}
        assert {
            "project_id",
            "kind",
            "memory_key",
            "dedupe_key",
            "content",
            "task_type",
            "environment_name",
            "target_url_id",
            "endpoint_key",
            "catalog_version",
            "source_run_id",
            "source_evidence_id",
            "status",
            "observed_at",
            "updated_at",
        } <= cols
    finally:
        con.close()

    command.downgrade(cfg, "20261204_0011")
    con = sqlite3.connect(db_file)
    try:
        tables = {
            r[0]
            for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert "project_memories" not in tables
    finally:
        con.close()

    command.upgrade(cfg, "20261205_0012")
    con = sqlite3.connect(db_file)
    try:
        tables = {
            r[0]
            for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert "project_memories" in tables
    finally:
        con.close()


async def test_preference_upsert_redaction_and_cross_restart_isolation(settings):
    """验收项 1：跨会话与重启仍生效，同键覆盖只留 1 条，切项目严格隔离，凭据自动脱敏。"""
    seen_system_prompts: list[str] = []
    mock_llm = FastAPI()

    @mock_llm.post("/v1/chat/completions")
    async def completions(request: Request):
        body = await request.json()
        sys_msg = next((m["content"] for m in body["messages"] if m["role"] == "system"), "")
        seen_system_prompts.append(sys_msg)

        async def gen():
            for chunk in _sse_text_chunks("已按当前项目上下文完成回复。"):
                yield chunk

        return StreamingResponse(gen(), media_type="text/event-stream")

    llm_server = await LocalServer(mock_llm).start()
    try:
        # 1. 第一个应用实例：创建两个项目，保存并改写同一语义键偏好，包含待脱敏凭据
        app1 = create_app(settings)
        async with app1.router.lifespan_context(app1):
            transport1 = httpx.ASGITransport(app=app1)
            async with httpx.AsyncClient(transport=transport1, base_url="http://test") as c1:
                await c1.put(
                    "/api/settings/llm",
                    json={
                        "enabled": True,
                        "base_url": f"{llm_server.base_url}/v1",
                        "model": "mock-memory-v1",
                    },
                )
                proj_a = (await c1.post("/api/projects", json={"name": "订单项目"})).json()["id"]
                proj_b = (await c1.post("/api/projects", json={"name": "支付项目"})).json()["id"]

                # 首次保存偏好（含明文密钥和手机号以验证脱敏）
                r1 = await c1.post(
                    f"/api/projects/{proj_a}/memories/preferences",
                    json={
                        "memory_key": "report.failed_first",
                        "task_type": "report",
                        "content": (
                            "验收总结先列失败用例（切勿泄露 sk-live-secret998877 或 13800138000）"
                        ),
                    },
                )
                assert r1.status_code == 201, r1.text
                mem1 = r1.json()
                assert mem1["deduplicated"] is False
                assert "sk-live-secret998877" not in mem1["content"]
                assert "13800138000" not in mem1["content"]
                assert "[REDACTED]" in mem1["content"]
                assert "[PHONE]" in mem1["content"]

                # 同一语义键第二次修改：必须原地更新，只保留一条生效记录
                r2 = await c1.post(
                    f"/api/projects/{proj_a}/memories/preferences",
                    json={
                        "memory_key": "report.failed_first",
                        "task_type": "report",
                        "content": "回归验收总结必须先列失败用例，再按节点列通过项",
                    },
                )
                assert r2.status_code == 201, r2.text
                mem2 = r2.json()
                assert mem2["id"] == mem1["id"]
                assert mem2["deduplicated"] is True

                listed = (await c1.get(f"/api/projects/{proj_a}/memories")).json()
                assert listed["total"] == 1
                assert (
                    listed["items"][0]["content"]
                    == "回归验收总结必须先列失败用例，再按节点列通过项"
                )

        # 2. 模拟应用重启：全新的 FastAPI app 实例 + 同一个 SQLite 文件
        app2 = create_app(settings)
        async with app2.router.lifespan_context(app2):
            transport2 = httpx.ASGITransport(app=app2)
            async with httpx.AsyncClient(transport=transport2, base_url="http://test") as c2:
                # 订单项目新会话（直接用 project_id 作为 history_id）
                start_a = await c2.post(
                    "/api/assistant/runs",
                    json={
                        "scope": "workbench",
                        "history_id": proj_a,
                        "messages": [{"role": "user", "content": "请帮我总结本次验收报告"}],
                        "current_test": {
                            "page": "workbench",
                            "has_result": False,
                            "project_id": proj_a,
                        },
                    },
                )
                assert start_a.status_code == 202, start_a.text
                frames_a = await _collect_ndjson(
                    c2, f"/api/assistant/runs/{start_a.json()['run_id']}/live"
                )
                assert frames_a[-1]["type"] == "done"

                # 切换到支付项目：同一问题绝不能带出订单项目的偏好
                start_b = await c2.post(
                    "/api/assistant/runs",
                    json={
                        "scope": "workbench",
                        "history_id": proj_b,
                        "messages": [{"role": "user", "content": "请帮我总结本次验收报告"}],
                        "current_test": {
                            "page": "workbench",
                            "has_result": False,
                            "project_id": proj_b,
                        },
                    },
                )
                assert start_b.status_code == 202, start_b.text
                frames_b = await _collect_ndjson(
                    c2, f"/api/assistant/runs/{start_b.json()['run_id']}/live"
                )
                assert frames_b[-1]["type"] == "done"

        assert len(seen_system_prompts) == 2
        assert "回归验收总结必须先列失败用例，再按节点列通过项" in seen_system_prompts[0]
        assert "report.failed_first" in seen_system_prompts[0]
        assert "回归验收总结必须先列失败用例" not in seen_system_prompts[1]

        # SQLite 落库扫描确认零明文秘密
        con = sqlite3.connect(settings.database_path)
        try:
            raw = str(con.execute("SELECT * FROM project_memories").fetchall())
            assert "sk-live-secret998877" not in raw
            assert "13800138000" not in raw
        finally:
            con.close()
    finally:
        await llm_server.stop()


async def test_finding_provenance_dedupe_edit_delete_and_scope_clarity(client):
    """验收项 2 & 3：回查证据去重、回复带 memory_ref、编辑删除立即可见、切环境/升目录标历史观察。"""
    seen_system_prompts: list[str] = []
    mock_llm = FastAPI()

    @mock_llm.post("/v1/chat/completions")
    async def completions(request: Request):
        body = await request.json()
        sys_msg = next((m["content"] for m in body["messages"] if m["role"] == "system"), "")
        seen_system_prompts.append(sys_msg)

        async def gen():
            reply = "结合 [M1] 的历史记录，建议优先为 GET /api/orders 补充分页末页用例。"
            for chunk in _sse_text_chunks(reply):
                yield chunk

        return StreamingResponse(gen(), media_type="text/event-stream")

    llm_server = await LocalServer(mock_llm).start()
    try:
        await client.put(
            "/api/settings/llm",
            json={
                "enabled": True,
                "base_url": f"{llm_server.base_url}/v1",
                "model": "mock-memory-finding",
            },
        )

        async with _running_app(_build_orders_service(fail_last_page=True)) as target_base_url:
            proj_a, targets_a = await _import_orders_project(
                client, name="电商订单项目", base_url=target_base_url, version_tag="1.0.0"
            )
            proj_b, targets_b = await _import_orders_project(
                client, name="其他无关项目", base_url=target_base_url, version_tag="1.0.0"
            )
            tid_a = targets_a[0]["id"]
            tid_b = targets_b[0]["id"]

            # 创建测试环境并运行一次带真实失败断言的验收任务
            env_test = (
                await client.post(
                    f"/api/projects/{proj_a}/environments",
                    json={
                        "name": "测试环境",
                        "origin": target_base_url,
                        "allowed_methods": ["GET"],
                        "path_templates": ["/api/orders", "/api/health"],
                    },
                )
            ).json()
            env_staging = (
                await client.post(
                    f"/api/projects/{proj_a}/environments",
                    json={
                        "name": "预发环境",
                        "origin": target_base_url,
                        "allowed_methods": ["GET"],
                        "path_templates": ["/api/orders", "/api/health"],
                    },
                )
            ).json()

            run_resp = await client.post(
                f"/api/projects/{proj_a}/acceptance-runs",
                json={
                    "environment_id": env_test["id"],
                    "target_url_ids": [tid_a],
                    "endpoint_keys": ["GET /api/orders"],
                    "auto_generate_cases": True,
                    "categories": ["functional"],
                    "required_categories": ["functional"],
                    "budget": {"max_rounds": 1, "max_target_requests": 5, "max_model_calls": 0},
                },
            )
            assert run_resp.status_code == 202, run_resp.text
            run_detail = await _wait_run_done(client, run_resp.json()["id"])
            assert run_detail["status"] == "completed"
            assert run_detail["verdict"] == "failed"
            assert run_detail["evidence"]
            run_id = run_detail["id"]

            # 归属校验：把 proj_a 的运行或 proj_b 的目标节点跨项目保存必须拒绝 403
            cross_run = await client.post(
                f"/api/projects/{proj_b}/memories/findings",
                json={"run_id": run_id, "endpoint_key": "GET /api/orders"},
            )
            assert cross_run.status_code == 403
            cross_target = await client.post(
                f"/api/projects/{proj_a}/memories/findings",
                json={"run_id": run_id, "target_url_id": tid_b, "endpoint_key": "GET /api/orders"},
            )
            assert cross_target.status_code == 403

            # 正常收藏已完成验收发现（服务端回查已落库证据 + 记录环境/目标/接口/目录版本/观测时间）
            save1 = await client.post(
                f"/api/projects/{proj_a}/memories/findings",
                json={
                    "run_id": run_id,
                    "target_url_id": tid_a,
                    "endpoint_key": "GET /api/orders",
                    "content": "测试环境的订单列表曾出现分页末页为空",
                },
            )
            assert save1.status_code == 201, save1.text
            f1 = save1.json()
            assert f1["kind"] == "finding"
            assert f1["deduplicated"] is False
            assert f1["source_run_id"] == run_id
            assert f1["source_evidence_id"] is not None
            assert f1["endpoint_key"] == "GET /api/orders"
            assert f1["environment_name"] == "测试环境"
            assert f1["catalog_version"] == 1
            assert f1["observed_at"] is not None

            # 重复收藏同一证据：按证据引用去重
            save2 = await client.post(
                f"/api/projects/{proj_a}/memories/findings",
                json={
                    "run_id": run_id,
                    "target_url_id": tid_a,
                    "endpoint_key": "GET /api/orders",
                    "content": "测试环境的订单列表曾出现分页末页为空",
                },
            )
            assert save2.status_code == 201
            assert save2.json()["id"] == f1["id"]
            assert save2.json()["deduplicated"] is True

            # 1) 新会话提问「帮我设计订单列表的回归用例」：命中历史发现并下发 memory_ref 证据块
            ask1 = await client.post(
                "/api/assistant/runs",
                json={
                    "scope": "workbench",
                    "history_id": proj_a,
                    "messages": [{"role": "user", "content": "帮我设计订单列表的回归用例"}],
                    "current_test": {
                        "page": "workbench",
                        "has_result": False,
                        "project_id": proj_a,
                        "environment_id": env_test["id"],
                        "environment_name": "测试环境",
                        "catalog_version": 1,
                        "selected_target_url_ids": [tid_a],
                    },
                },
            )
            assert ask1.status_code == 202
            frames1 = await _collect_ndjson(
                client, f"/api/assistant/runs/{ask1.json()['run_id']}/live"
            )
            assert frames1[-1]["type"] == "done"
            mem_ref_frames = [f for f in frames1 if f["type"] == "memory_ref"]
            assert len(mem_ref_frames) == 1
            ref_block = mem_ref_frames[0]["block"]
            assert ref_block["run_id"] == run_id
            assert ref_block["evidence_id"] == f1["source_evidence_id"]
            assert ref_block["endpoint_key"] == "GET /api/orders"
            assert ref_block["is_historical_observation"] is False
            assert "测试环境的订单列表曾出现分页末页为空" in seen_system_prompts[-1]

            # 线程持久化也保留 memory_ref 供刷新后点击回看原运行证据
            thread_after = (await client.get(f"/api/assistant/threads/workbench/{proj_a}")).json()
            assert any(
                b.get("type") == "memory_ref" and b.get("run_id") == run_id
                for b in thread_after["messages"][-1]["blocks"]
            )

            # 2) 切换环境到预发 + 导入目录 v2：旧发现仍可回顾，但须标为历史观察并带日期与旧版本
            await _import_orders_project(
                client,
                name="电商订单项目",
                base_url=target_base_url,
                project_id=proj_a,
                version_tag="2.0.0",
            )
            ask2 = await client.post(
                "/api/assistant/runs",
                json={
                    "scope": "workbench",
                    "history_id": proj_a,
                    "messages": [{"role": "user", "content": "帮我设计订单列表的回归用例"}],
                    "current_test": {
                        "page": "workbench",
                        "has_result": False,
                        "project_id": proj_a,
                        "environment_id": env_staging["id"],
                        "environment_name": "预发环境",
                        "catalog_version": 2,
                        "selected_target_url_ids": [tid_a],
                    },
                },
            )
            assert ask2.status_code == 202
            frames2 = await _collect_ndjson(
                client, f"/api/assistant/runs/{ask2.json()['run_id']}/live"
            )
            assert frames2[-1]["type"] == "done"
            stale_prompt = seen_system_prompts[-1]
            assert "历史观察" in stale_prompt
            assert "目录 v1" in stale_prompt
            assert "v2" in stale_prompt
            assert "测试环境" in stale_prompt
            assert "预发环境" in stale_prompt
            stale_ref = next(f["block"] for f in frames2 if f["type"] == "memory_ref")
            assert stale_ref["is_historical_observation"] is True
            assert "环境不同" in stale_ref["scope_note"]
            assert "接口目录版本已变更" in stale_ref["scope_note"]

            # 3) 编辑记忆后，下一轮只取到修改后的当前有效版本
            upd = await client.put(
                f"/api/projects/{proj_a}/memories/{f1['id']}",
                json={"content": "已修正说明：订单列表在 page=999 时返回空数组而非报错"},
            )
            assert upd.status_code == 200
            ask3 = await client.post(
                "/api/assistant/runs",
                json={
                    "scope": "workbench",
                    "history_id": proj_a,
                    "messages": [{"role": "user", "content": "帮我设计订单列表的回归用例"}],
                    "current_test": {
                        "page": "workbench",
                        "has_result": False,
                        "project_id": proj_a,
                    },
                },
            )
            assert ask3.status_code == 202
            frames3 = await _collect_ndjson(
                client, f"/api/assistant/runs/{ask3.json()['run_id']}/live"
            )
            assert frames3[-1]["type"] == "done"
            assert "已修正说明：订单列表在 page=999 时返回空数组而非报错" in seen_system_prompts[-1]
            assert "曾出现分页末页为空" not in seen_system_prompts[-1]

            # 4) 删除记忆后，下一轮不再读取也不下发 memory_ref
            del_res = await client.delete(f"/api/projects/{proj_a}/memories/{f1['id']}")
            assert del_res.status_code == 204
            ask4 = await client.post(
                "/api/assistant/runs",
                json={
                    "scope": "workbench",
                    "history_id": proj_a,
                    "messages": [{"role": "user", "content": "帮我设计订单列表的回归用例"}],
                    "current_test": {
                        "page": "workbench",
                        "has_result": False,
                        "project_id": proj_a,
                    },
                },
            )
            assert ask4.status_code == 202
            frames4 = await _collect_ndjson(
                client, f"/api/assistant/runs/{ask4.json()['run_id']}/live"
            )
            assert frames4[-1]["type"] == "done"
            assert "已修正说明：订单列表在 page=999" not in seen_system_prompts[-1]
            assert not any(f["type"] == "memory_ref" for f in frames4)
    finally:
        await llm_server.stop()


async def test_memory_lookup_failure_degrades_gracefully_without_blocking_chat(
    app, client, monkeypatch
):
    """记忆查询异常时，小 Y 对话必须照常继续，绝不中断主流程。"""
    mock_llm = FastAPI()

    @mock_llm.post("/v1/chat/completions")
    async def completions(request: Request):
        await request.json()

        async def gen():
            for chunk in _sse_text_chunks("即便项目记忆暂时不可用，聊天仍正常返回。"):
                yield chunk

        return StreamingResponse(gen(), media_type="text/event-stream")

    llm_server = await LocalServer(mock_llm).start()
    try:
        await client.put(
            "/api/settings/llm",
            json={
                "enabled": True,
                "base_url": f"{llm_server.base_url}/v1",
                "model": "mock-degrade",
            },
        )
        proj = (await client.post("/api/projects", json={"name": "降级验证项目"})).json()["id"]

        async def _boom(*args, **kwargs):
            raise RuntimeError("simulated sqlite lock failure")

        monkeypatch.setattr(app.state.project_memories, "retrieve_for_turn", _boom)

        start = await client.post(
            "/api/assistant/runs",
            json={
                "scope": "workbench",
                "history_id": proj,
                "messages": [{"role": "user", "content": "帮我总结一下当前情况"}],
                "current_test": {"page": "workbench", "has_result": False, "project_id": proj},
            },
        )
        assert start.status_code == 202
        frames = await _collect_ndjson(client, f"/api/assistant/runs/{start.json()['run_id']}/live")
        assert frames[-1]["type"] == "done"
        assert "聊天仍正常返回" in frames[-1]["text"]
    finally:
        await llm_server.stop()


async def test_memory_budget_cap_and_history_id_project_resolution_ownership(app, client):
    """验证 3~5 条数量上限、独立字符预算上限、以及 history_id 跨项目冲突时的归属防护。"""
    proj_a = (await client.post("/api/projects", json={"name": "预算项目A"})).json()["id"]
    proj_b = (await client.post("/api/projects", json={"name": "预算项目B"})).json()["id"]

    for idx in range(9):
        res = await client.post(
            f"/api/projects/{proj_a}/memories/preferences",
            json={
                "memory_key": f"report.rule_{idx}",
                "task_type": "report",
                "content": f"报告规则 #{idx}：" + ("详细验收偏好说明" * 35),
            },
        )
        assert res.status_code == 201, res.text

    # 1. 检索结果严格遵守 <= 5 条且不超过独立字符预算
    async with app.state.database.session() as session:
        bundle = await ProjectMemoryService(session).retrieve_for_turn(
            question="请总结本次验收报告",
            history_id=proj_a,
            current_test={"page": "workbench", "project_id": proj_a},
            max_items=5,
            max_chars=MAX_MEMORY_PROMPT_CHARS,
        )
        assert 1 <= len(bundle.hits) <= 5
        assert len(bundle.prompt_block) <= MAX_MEMORY_PROMPT_CHARS

        # 2. 当 current_test.project_id 指向项目 B 而 history_id 仍是项目 A 时，严禁泄漏项目 A 记忆
        isolated = await ProjectMemoryService(session).retrieve_for_turn(
            question="请总结本次验收报告",
            history_id=proj_a,
            current_test={"page": "workbench", "project_id": proj_b},
        )
        assert isolated.project_id == proj_b
        assert isolated.hits == []
        assert isolated.prompt_block == ""

        # 3. 当仅传 history_id=proj_a（未传 current_test.project_id）时，后端独立解析项目 A
        by_history = await ProjectMemoryService(session).retrieve_for_turn(
            question="请总结本次验收报告",
            history_id=proj_a,
            current_test=None,
        )
        assert by_history.project_id == proj_a
        assert len(by_history.hits) >= 1

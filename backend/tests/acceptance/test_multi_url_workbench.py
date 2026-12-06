"""Multi-URL workbench, target binding, Test Skills, and cross-project history tests."""

from __future__ import annotations

import asyncio
import contextlib
import socket
import sqlite3
import textwrap
from pathlib import Path

import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from api_agent.assistant.models import VALID_PAGE_SCOPES
from api_agent.assistant.registry import SCOPE_TOOL_WHITELIST, SUITE_STARTING_TOOLS
from api_agent.infrastructure.config import Settings
from api_agent.infrastructure.database import BACKEND_ROOT


def _build_node_app(*, node_name: str, fail_orders: bool = False) -> FastAPI:
    app = FastAPI()

    @app.get("/orders/{order_id}")
    async def get_order(order_id: int):
        if fail_orders:
            return JSONResponse(
                {"code": "500", "node": node_name, "error": "upstream timeout on node B"},
                status_code=500,
            )
        return {"code": "200", "node": node_name, "data": {"id": order_id, "status": "paid"}}

    @app.get("/users/{user_id}")
    async def get_user(user_id: int):
        return {"code": "200", "node": node_name, "data": {"id": user_id, "name": "Alice"}}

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


async def _wait_run_done(client, run_id: str, timeout: float = 15.0) -> dict:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        res = await client.get(f"/api/acceptance-runs/{run_id}")
        assert res.status_code == 200
        detail = res.json()
        if detail["status"] not in {"queued", "running"}:
            return detail
        await asyncio.sleep(0.05)
    raise AssertionError(f"acceptance run {run_id} did not finish within {timeout}s")


def test_alembic_0011_upgrade_downgrade_roundtrip(tmp_path: Path):
    """验证 0011 迁移可在空库完成 upgrade -> downgrade -> upgrade 并生成 24 张业务表。"""
    db_file = tmp_path / "mig_0011.db"
    settings = Settings(database_url=f"sqlite:///{db_file.as_posix()}")
    cfg = Config()
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", settings.sync_database_url.replace("%", "%%"))
    cfg.attributes["settings"] = settings

    command.upgrade(cfg, "20261204_0011")
    con = sqlite3.connect(db_file)
    try:
        tables = sorted(
            r[0]
            for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        )
        business = [t for t in tables if t != "alembic_version"]
        assert len(business) == 24
        assert "project_target_urls" in business
        assert "test_skills" in business
        assert "project_skill_bindings" in business
    finally:
        con.close()

    command.downgrade(cfg, "20261204_0010")
    command.upgrade(cfg, "20261204_0011")

    con = sqlite3.connect(db_file)
    try:
        ev_cols = {r[1] for r in con.execute("PRAGMA table_info(acceptance_evidence)").fetchall()}
        run_cols = {r[1] for r in con.execute("PRAGMA table_info(acceptance_runs)").fetchall()}
        assert {"target_url_id", "target_url", "service_key", "service_name", "target_label"} <= (
            ev_cols
        )
        assert {"url_summaries", "applied_skills"} <= run_cols
    finally:
        con.close()


def test_assistant_workbench_scope_registered():
    """验证 Agent 工作台作用域已注册主/子 Agent 协同测试与全局记忆工具集。"""
    assert "workbench" in VALID_PAGE_SCOPES
    expected = {
        "read_current_test_result",
        "inspect_workbench_test_plan",
        "update_workbench_selection",
        "set_project_allow_writes",
        "save_project_test_account",
        "acquire_project_auth_token",
        "run_workbench_collaborative_test",
        "retry_failed_workbench_endpoints",
        "save_user_memory",
        "delete_user_memory",
    }
    assert SCOPE_TOOL_WHITELIST["workbench"] == expected
    assert "inspect_workbench_test_plan" not in SUITE_STARTING_TOOLS
    assert "run_workbench_collaborative_test" in SUITE_STARTING_TOOLS
    assert "retry_failed_workbench_endpoints" in SUITE_STARTING_TOOLS


@pytest.mark.asyncio
async def test_multi_url_targets_skills_frozen_run_and_cross_project_history(client):
    """覆盖多服务导入、待绑定、多 URL 勾选、系统/项目 Skill、同服务多节点隔离执行与跨项目历史。"""
    async with (
        _running_app(_build_node_app(node_name="order-A", fail_orders=False)) as node_a_url,
        _running_app(_build_node_app(node_name="order-B", fail_orders=True)) as node_b_url,
        _running_app(_build_node_app(node_name="user-1", fail_orders=False)) as user_url,
    ):
        multi_service_yaml = textwrap.dedent(
            f"""
            openapi: 3.0.3
            info:
              title: 电商微服务联调
              version: 1.0.0
            x-services:
              - key: order-service
                name: 订单服务
                servers:
                  - url: {node_a_url}
                    description: 订单节点 A
                  - url: {node_b_url}
                    description: 订单节点 B
              - key: user-service
                name: 用户服务
                servers:
                  - url: {user_url}
                    description: 用户主节点
              - key: inventory-service
                name: 库存服务
                servers: []
            paths:
              /orders/{{order_id}}:
                get:
                  x-service: order-service
                  x-service-name: 订单服务
                  summary: 查询订单详情
                  parameters:
                    - name: order_id
                      in: path
                      required: true
                      schema:
                        type: integer
                        example: 1001
                  responses:
                    '200':
                      description: ok
              /users/{{user_id}}:
                get:
                  x-service: user-service
                  x-service-name: 用户服务
                  summary: 查询用户资料
                  parameters:
                    - name: user_id
                      in: path
                      required: true
                      schema:
                        type: integer
                        example: 7
                  responses:
                    '200':
                      description: ok
              /inventory/status:
                get:
                  x-service: inventory-service
                  x-service-name: 库存服务
                  summary: 查询库存状态
                  responses:
                    '200':
                      description: ok
            """
        ).strip()

        # 1. Import multi-service OpenAPI doc -> preview & commit
        prev_res = await client.post(
            "/api/projects/import/openapi/preview",
            json={
                "content": multi_service_yaml,
                "filename": "ecommerce.yaml",
            },
        )
        assert prev_res.status_code == 200, prev_res.text
        preview = prev_res.json()
        assert len(preview["discovered_services"]) == 3

        commit_res = await client.post(
            "/api/projects/import/openapi/commit",
            json={
                "project_name": "电商多服务验收项目",
                "content": multi_service_yaml,
                "filename": "ecommerce.yaml",
            },
        )
        assert commit_res.status_code == 201, commit_res.text
        project_id = commit_res.json()["project"]["id"]

        # 2. Verify target URLs synced: 2 bound order nodes, 1 bound user node, 1 unbound inventory
        targets_res = await client.get(f"/api/projects/{project_id}/targets")
        assert targets_res.status_code == 200
        targets = targets_res.json()
        assert len(targets) == 4
        # First import starts unchecked so the user chooses which URLs to test
        assert all(t["selected"] is False for t in targets)

        order_targets = [t for t in targets if t["service_key"] == "order-service"]
        user_targets = [t for t in targets if t["service_key"] == "user-service"]
        inv_targets = [t for t in targets if t["service_key"] == "inventory-service"]
        assert len(order_targets) == 2
        assert len(user_targets) == 1
        assert len(inv_targets) == 1
        assert inv_targets[0]["base_url"] is None  # 待绑定

        # Bind inventory URL inline then verify update works
        bind_res = await client.patch(
            f"/api/projects/{project_id}/targets/{inv_targets[0]['id']}",
            json={"base_url": user_url, "label": "库存备用节点"},
        )
        assert bind_res.status_code == 200
        assert bind_res.json()["base_url"] == user_url

        # 3. Persist selection of Order Node A + Order Node B + User Service (3 URLs)
        node_a = next(t for t in order_targets if t["base_url"] == node_a_url)
        node_b = next(t for t in order_targets if t["base_url"] == node_b_url)
        user_node = user_targets[0]
        sel_ids = [node_a["id"], node_b["id"], user_node["id"]]

        sel_res = await client.put(
            f"/api/projects/{project_id}/targets/selection",
            json={"selected_target_ids": sel_ids},
        )
        assert sel_res.status_code == 200
        persisted_targets = sel_res.json()
        assert {t["id"] for t in persisted_targets if t["selected"]} == set(sel_ids)

        # 4. System Skill auto-seeded + can save multiple Project Skills, max 1 active at a time
        sys_skills_res = await client.get("/api/skills?scope=system")
        assert sys_skills_res.status_code == 200
        sys_skills = sys_skills_res.json()
        assert len(sys_skills) >= 1
        default_sys = next(s for s in sys_skills if s["is_default"])

        proj_skill_res = await client.post(
            "/api/skills",
            json={
                "scope": "project",
                "project_id": project_id,
                "name": "电商订单节点对比 Skill",
                "description": "强制比对订单节点 A 与 B 的返回码与错误负载",
                "content": "## 覆盖要点\n- 对同一订单接口在多节点独立验证 200 与 500 差异。",
            },
        )
        assert proj_skill_res.status_code == 201, proj_skill_res.text
        proj_skill = proj_skill_res.json()

        # Can save a second project Skill without replacing active if bind_immediately=False
        proj_skill_2_res = await client.post(
            "/api/skills",
            json={
                "scope": "project",
                "project_id": project_id,
                "name": "电商高并发边界 Skill",
                "description": "补充高并发边界校验",
                "content": "## 覆盖要点\n- 校验高并发分页参数。",
                "bind_immediately": False,
            },
        )
        assert proj_skill_2_res.status_code == 201, proj_skill_2_res.text

        # Binding > 1 Skill simultaneously must be rejected with single_active_skill_only
        multi_bind_res = await client.put(
            f"/api/projects/{project_id}/skills/bindings",
            json={"skill_ids": [default_sys["id"], proj_skill["id"]]},
        )
        assert multi_bind_res.status_code == 400
        assert multi_bind_res.json()["error"]["code"] == "single_active_skill_only"

        # Binding 1 Project Skill switches sole active Skill (2 project skills saved, 1 active)
        bind_sk_res = await client.put(
            f"/api/projects/{project_id}/skills/bindings",
            json={"skill_ids": [proj_skill["id"]]},
        )
        assert bind_sk_res.status_code == 200
        sk_overview = bind_sk_res.json()
        assert len(sk_overview["project_skills"]) == 2
        assert len(sk_overview["active_skills"]) == 1
        assert sk_overview["active_skills"][0]["name"] == "电商订单节点对比 Skill"

        # 5. Start one-click multi-URL run freezing 3 URLs & sole active skill
        run_res = await client.post(
            f"/api/projects/{project_id}/acceptance-runs",
            json={
                "target_url_ids": sel_ids,
                "auto_generate_cases": True,
                "categories": ["functional"],
                "allow_writes": False,
                "budget": {"max_rounds": 2, "max_target_requests": 30, "max_model_calls": 0},
            },
        )
        assert run_res.status_code == 202, run_res.text
        run_id = run_res.json()["id"]

        detail = await _wait_run_done(client, run_id)
        assert detail["status"] == "completed"
        assert detail["verdict"] == "failed"

        # Sole active skill frozen onto run (strictly at most 1)
        assert len(detail["applied_skills"]) == 1
        assert detail["applied_skills"][0]["name"] == "电商订单节点对比 Skill"

        # Per-URL summaries independently track Node A (passed), Node B (failed), User (passed)
        by_url = {u["target_url_id"]: u for u in detail["url_summaries"]}
        assert set(by_url.keys()) == set(sel_ids)
        assert by_url[node_a["id"]]["verdict"] == "passed"
        assert by_url[node_a["id"]]["passed"] >= 1
        assert by_url[node_a["id"]]["failed"] == 0

        assert by_url[node_b["id"]]["verdict"] == "failed"
        assert by_url[node_b["id"]]["failed"] >= 1

        assert by_url[user_node["id"]]["verdict"] == "passed"
        assert by_url[user_node["id"]]["passed"] >= 1
        assert by_url[user_node["id"]]["failed"] == 0

        # Evidence filter by target_url_id isolates Node B (including Round 0 + Round 1 follow-up)
        ev_b_res = await client.get(
            f"/api/acceptance-runs/{run_id}/evidence?target_url_id={node_b['id']}"
        )
        assert ev_b_res.status_code == 200
        ev_b = ev_b_res.json()
        assert len(ev_b) >= 2  # Round 0 + Round 1 follow-up
        assert all(row["target_url_id"] == node_b["id"] for row in ev_b)
        assert all(row["target_url"] == node_b_url for row in ev_b)
        assert {row["round_index"] for row in ev_b} >= {0, 1}

        # Markdown report includes applied Skills & per-URL summary table
        md_res = await client.get(f"/api/acceptance-runs/{run_id}/report")
        assert md_res.status_code == 200
        md_text = md_res.text
        assert "电商订单节点对比 Skill" in md_text
        assert "逐目标 URL 验收汇总" in md_text
        assert node_a_url in md_text
        assert node_b_url in md_text
        assert user_url in md_text

        # 6. Create a second project + run and verify cross-project GET /api/acceptance-runs
        users_yaml = textwrap.dedent(
            f"""
            openapi: 3.0.3
            info:
              title: 用户中心
              version: 1.0.0
            servers:
              - url: {user_url}
                description: 用户中心主节点
            paths:
              /users/{{user_id}}:
                get:
                  summary: 获取用户
                  parameters:
                    - name: user_id
                      in: path
                      required: true
                      schema:
                        type: integer
                        example: 2
                  responses:
                    '200':
                      description: ok
            """
        ).strip()
        c2 = await client.post(
            "/api/projects/import/openapi/commit",
            json={
                "project_name": "用户中心独立项目",
                "content": users_yaml,
                "filename": "users.yaml",
            },
        )
        assert c2.status_code == 201, c2.text
        proj2_id = c2.json()["project"]["id"]
        t2 = (await client.get(f"/api/projects/{proj2_id}/targets")).json()
        run2_res = await client.post(
            f"/api/projects/{proj2_id}/acceptance-runs",
            json={
                "target_url_ids": [t2[0]["id"]],
                "auto_generate_cases": True,
                "categories": ["functional"],
                "budget": {"max_rounds": 1, "max_target_requests": 10, "max_model_calls": 0},
            },
        )
        assert run2_res.status_code == 202, run2_res.text
        await _wait_run_done(client, run2_res.json()["id"])

        all_runs_res = await client.get("/api/acceptance-runs?limit=20")
        assert all_runs_res.status_code == 200
        all_runs = all_runs_res.json()
        proj_names = {r["project_name"] for r in all_runs}
        assert "电商多服务验收项目" in proj_names
        assert "用户中心独立项目" in proj_names


@pytest.mark.asyncio
async def test_multi_doc_merge_endpoint_filter_and_xiaoy_multi_agent_pipeline(client):
    """验证多文档累加合并、按 URL 勾选子集接口，以及主 Agent 调度子 Agent 的协同闭环。"""
    import json as _json

    async with (
        _running_app(_build_node_app(node_name="order-A", fail_orders=False)) as node_a_url,
        _running_app(_build_node_app(node_name="order-B", fail_orders=True)) as node_b_url,
        _running_app(_build_node_app(node_name="user-1", fail_orders=False)) as user_url,
    ):
        doc1_yaml = textwrap.dedent(
            f"""
            openapi: 3.0.3
            info:
              title: 订单接口文档
              version: 1.0.0
            x-services:
              - key: order-service
                name: 订单服务
                servers:
                  - url: {node_a_url}
                    description: 订单节点 A
                  - url: {node_b_url}
                    description: 订单节点 B
            paths:
              /orders/{{order_id}}:
                get:
                  x-service: order-service
                  x-service-name: 订单服务
                  summary: 查询订单详情
                  parameters:
                    - name: order_id
                      in: path
                      required: true
                      schema:
                        type: integer
                        example: 101
                  responses:
                    '200':
                      description: ok
              /orders/health:
                get:
                  x-service: order-service
                  x-service-name: 订单服务
                  summary: 订单健康检查
                  responses:
                    '200':
                      description: ok
            """
        ).strip()

        doc2_yaml = textwrap.dedent(
            f"""
            openapi: 3.0.3
            info:
              title: 用户接口文档
              version: 1.0.0
            x-services:
              - key: user-service
                name: 用户服务
                servers:
                  - url: {user_url}
                    description: 用户主节点
            paths:
              /users/{{user_id}}:
                get:
                  x-service: user-service
                  x-service-name: 用户服务
                  summary: 查询用户资料
                  parameters:
                    - name: user_id
                      in: path
                      required: true
                      schema:
                        type: integer
                        example: 9
                  responses:
                    '200':
                      description: ok
            """
        ).strip()

        # 1. Upload Doc 1 -> v1, then merge Doc 2 -> v2
        c1 = await client.post(
            "/api/projects/import/openapi/commit",
            json={
                "project_name": "多文档多Agent协同测试项目",
                "content": doc1_yaml,
                "filename": "orders-api.yaml",
            },
        )
        assert c1.status_code == 201, c1.text
        project_id = c1.json()["project"]["id"]

        c2 = await client.post(
            "/api/projects/import/openapi/commit",
            json={
                "project_id": project_id,
                "content": doc2_yaml,
                "filename": "users-api.yaml",
                "merge_with_existing": True,
            },
        )
        assert c2.status_code == 201, c2.text
        cat_v2 = c2.json()["catalog"]
        assert cat_v2["version"] == 2
        merged_keys = {ep["key"] for ep in cat_v2["endpoints"]}
        assert merged_keys == {
            "GET /orders/{order_id}",
            "GET /orders/health",
            "GET /users/{user_id}",
        }

        catalogs_res = await client.get(f"/api/projects/{project_id}/catalogs")
        assert catalogs_res.status_code == 200
        uploaded_labels = [
            c["source_label"] for c in sorted(catalogs_res.json(), key=lambda x: x["version"])
        ]
        assert uploaded_labels == ["orders-api.yaml", "users-api.yaml"]

        targets = (await client.get(f"/api/projects/{project_id}/targets")).json()
        node_a = next(t for t in targets if t["base_url"] == node_a_url)
        node_b = next(t for t in targets if t["base_url"] == node_b_url)
        user_node = next(t for t in targets if t["base_url"] == user_url)

        workbench_ctx = {
            "page": "workbench",
            "has_result": False,
            "project_id": project_id,
            "project_name": "多文档多Agent协同测试项目",
            "selected_target_url_ids": [node_a["id"], node_b["id"], user_node["id"]],
            "selected_endpoint_keys": ["GET /orders/{order_id}", "GET /users/{user_id}"],
            "selected_endpoints_by_url": {
                node_a["id"]: ["GET /orders/{order_id}"],
                node_b["id"]: ["GET /orders/{order_id}"],
                user_node["id"]: ["GET /users/{user_id}"],
            },
        }

        # 2a. 一次性协同测试：用户指定“每个接口生成 2 条”，自动完成生成(去重)+执行+实时进度
        start_res = await client.post(
            "/api/assistant/runs",
            json={
                "scope": "workbench",
                "history_id": project_id,
                "messages": [
                    {
                        "role": "user",
                        "content": (
                            "请测试当前勾选的接口，每个接口生成 2 条不重复测试用例"
                            "并对比订单节点 A 与节点 B 的状态码差异"
                        ),
                    }
                ],
                "current_test": workbench_ctx,
                "settings": {"allow_writes": False, "cases_per_endpoint": 3},
            },
        )
        assert start_res.status_code == 202, start_res.text
        assistant_run_id = start_res.json()["run_id"]

        frames = []
        async with client.stream("GET", f"/api/assistant/runs/{assistant_run_id}/live") as stream:
            assert stream.status_code == 200
            async for line in stream.aiter_lines():
                if line.strip():
                    frames.append(_json.loads(line))

        progress_frames = [f for f in frames if f.get("type") == "endpoint_progress"]
        assert any(f.get("phase") == "generating" for f in progress_frames), frames
        bound_frame = next((f for f in frames if f.get("type") == "run_bound"), None)
        assert bound_frame is not None, frames
        assert bound_frame.get("badge") == "Agent 协同"
        bound_run_id = bound_frame["history_id"]

        done_frame = next((f for f in frames if f.get("type") == "done"), None)
        assert done_frame is not None, frames
        summary_text = done_frame["text"]
        assert "测试诊断与建议" in summary_text
        assert node_a_url in summary_text
        assert node_b_url in summary_text
        assert "跨节点差异" in summary_text
        assert "| 服务 · 节点 |" not in summary_text
        assert "```mermaid" in summary_text
        assert "pie title" in summary_text

        # 2b. 验证当轮每个接口最多生成 2 条不重复用例且未勾选接口 GET /orders/health 被排除
        cases_res = await client.get(f"/api/projects/{project_id}/cases")
        assert cases_res.status_code == 200
        generated_cases = cases_res.json()
        assert len(generated_cases) >= 2
        assert all(c["endpoint_key"] != "GET /orders/health" for c in generated_cases)
        order_cases = [c for c in generated_cases if c["endpoint_key"] == "GET /orders/{order_id}"]
        assert 1 <= len(order_cases) <= 2

        # 2c. 编辑正向功能用例、删除另一条辅助用例后再次直接运行，验证复用已有修改且不覆盖
        edited_case = next(
            (c for c in order_cases if c.get("category") == "functional"),
            order_cases[0],
        )
        upd_res = await client.put(
            f"/api/projects/{project_id}/cases/{edited_case['id']}",
            json={"name": "人工审核后的订单详情正向用例"},
        )
        assert upd_res.status_code == 200, upd_res.text

        deleted_case_id = None
        other_order_cases = [c for c in order_cases if c["id"] != edited_case["id"]]
        if other_order_cases:
            deleted_case_id = other_order_cases[0]["id"]
            del_res = await client.delete(f"/api/projects/{project_id}/cases/{deleted_case_id}")
            assert del_res.status_code == 204

        rerun_res = await client.post(
            "/api/assistant/runs",
            json={
                "scope": "workbench",
                "history_id": project_id,
                "messages": [{"role": "user", "content": "请直接按已有用例再次执行测试"}],
                "current_test": workbench_ctx,
            },
        )
        assert rerun_res.status_code == 202
        rerun_frames = []
        rerun_id = rerun_res.json()["run_id"]
        async with client.stream("GET", f"/api/assistant/runs/{rerun_id}/live") as s:
            async for line in s.aiter_lines():
                if line.strip():
                    rerun_frames.append(_json.loads(line))
        bound_frame_2 = next((f for f in rerun_frames if f.get("type") == "run_bound"), None)
        assert bound_frame_2 is not None
        bound_run_id = bound_frame_2["history_id"]

        # 3. Verify edited case ran verbatim, deleted case stayed deleted, unselected skipped
        detail_res = await client.get(f"/api/acceptance-runs/{bound_run_id}")
        assert detail_res.status_code == 200
        detail = detail_res.json()
        frozen_cases = detail["frozen_config"]["cases"]
        frozen_names = {c["name"] for c in frozen_cases}
        frozen_ids = {c["id"] for c in frozen_cases}
        assert "人工审核后的订单详情正向用例" in frozen_names
        if deleted_case_id is not None:
            assert deleted_case_id not in frozen_ids

        executed_eps = {
            ep["endpoint_key"] for u in detail["url_summaries"] for ep in u["endpoints"]
        }
        assert "GET /orders/health" not in executed_eps
        assert {"GET /orders/{order_id}", "GET /users/{user_id}"} <= executed_eps

        metrics = detail["summary_metrics"]
        assert metrics["subagent"]["subagent_role"] == "case_generator_subagent"
        assert metrics["subagent"]["total_cases_ready"] >= 2
        hi = metrics["result_highlights"]
        assert hi["overall"]["url_count"] == 3
        assert hi["overall"]["total_cases"] >= 3
        assert len(hi["per_url_highlights"]) == 3
        assert len(hi["endpoint_latencies"]) >= 2
        assert any(
            d["endpoint_key"] == "GET /orders/{order_id}" for d in hi["cross_node_divergences"]
        )
        assert len(hi["top_failures"]) >= 1


@pytest.mark.asyncio
async def test_unreachable_target_records_expected_and_transport_error_without_false_leak_pass(
    client,
):
    """回归：目标端口未监听导致连接失败时，须保留中文传输错误与期望值，且不产出无响应的误报泄露通过记录。"""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    closed_port = sock.getsockname()[1]
    sock.close()
    dead_url = f"http://127.0.0.1:{closed_port}"

    spec_yaml = textwrap.dedent(
        f"""
        openapi: 3.0.3
        info:
          title: 未启动服务诊断回归
          version: 1.0.0
        servers:
          - url: {dead_url}
            description: 未启动节点
        paths:
          /orders:
            get:
              summary: 查询订单
              responses:
                '200':
                  description: ok
        """
    ).strip()

    commit = await client.post(
        "/api/projects/import/openapi/commit",
        json={
            "project_name": "不可达诊断回归项目",
            "content": spec_yaml,
            "filename": "dead-node.yaml",
        },
    )
    assert commit.status_code == 201, commit.text
    project_id = commit.json()["project"]["id"]
    targets = (await client.get(f"/api/projects/{project_id}/targets")).json()
    assert len(targets) == 1

    run_res = await client.post(
        f"/api/projects/{project_id}/acceptance-runs",
        json={
            "target_url_ids": [targets[0]["id"]],
            "auto_generate_cases": True,
            "categories": ["functional", "exception"],
            "allow_writes": False,
            "budget": {"max_rounds": 1, "max_target_requests": 8, "max_model_calls": 0},
        },
    )
    assert run_res.status_code == 202, run_res.text
    detail = await _wait_run_done(client, run_res.json()["id"])

    assert detail["status"] == "completed"
    assert detail["verdict"] == "failed"
    ep_cases = detail["url_summaries"][0]["endpoints"][0]["cases"]
    assert len(ep_cases) >= 1

    first_round = ep_cases[0]["rounds"][0]
    assert first_round["http_status"] is None
    assert first_round["error_kind"] == "request_failed"
    assertions = first_round["assertions"]
    transport_rows = [a for a in assertions if a.get("kind") == "transport"]
    status_rows = [a for a in assertions if a.get("kind") == "status"]
    assert len(transport_rows) == 1
    assert transport_rows[0]["passed"] is False
    assert "无法连接目标服务" in transport_rows[0]["message"]
    assert dead_url in transport_rows[0]["message"]
    assert len(status_rows) >= 1
    assert status_rows[0]["expected"] is not None

    # 无 HTTP 响应时绝不产生误导性的 no_stacktrace_leak 通过证据
    ev_res = await client.get(f"/api/acceptance-runs/{detail['id']}/evidence")
    assert ev_res.status_code == 200
    ev_rows = ev_res.json()
    assert any(r["kind"] == "transport" and r["passed"] is False for r in ev_rows)
    assert not any(r["kind"] == "no_stacktrace_leak" for r in ev_rows)


def test_comprehensive_sample_generation_boundaries_and_balanced_selection():
    """验证路径/查询/请求体全维度样例生成边界、协议边界、均衡挑选与 Java 泄露检测。"""
    from api_agent.acceptance.evaluators import detect_internal_error_leak
    from api_agent.acceptance.generators import (
        build_deterministic_drafts,
        generate_deterministic_data,
        select_balanced_drafts,
    )
    from api_agent.projects.catalog_parser import parse_openapi_catalog

    spec_yaml = textwrap.dedent(
        """
        openapi: 3.1.0
        info:
          title: 边界覆盖测试契约
          version: 1.0.0
        servers:
          - url: http://127.0.0.1:8081
        paths:
          /api/customer/{id}:
            get:
              summary: 客户详情
              parameters:
                - name: token
                  in: header
                  required: true
                  schema: { type: string }
                - name: id
                  in: path
                  required: true
                  schema: { type: integer }
                  example: 1
                - name: pageNum
                  in: query
                  required: false
                  schema: { type: integer, default: 1 }
                - name: pageSize
                  in: query
                  required: false
                  schema: { type: integer, default: 10 }
                - name: keyword
                  in: query
                  required: false
                  schema: { type: string }
              responses:
                '200':
                  description: ok
                  content:
                    application/json:
                      schema:
                        type: object
                        properties:
                          code: { type: string }
          /api/customer:
            post:
              summary: 新增客户
              requestBody:
                required: true
                content:
                  application/json:
                    schema:
                      type: object
                      required: [name, email, phone, password, tags]
                      properties:
                        name: { type: string, minLength: 2, maxLength: 20 }
                        email: { type: string, format: email }
                        phone: { type: string, pattern: '^1[3-9]\\d{9}$' }
                        password: { type: string, minLength: 6, maxLength: 32 }
                        status: { type: string, enum: [active, potential, inactive] }
                        lastContact: { type: string, format: date }
                        score: { type: integer, minimum: 0, maximum: 100 }
                        tags: { type: array, minItems: 1, maxItems: 3, items: { type: string } }
              responses:
                '200':
                  description: ok
          /api/chat/ask/stream:
            get:
              summary: 流式问答
              parameters:
                - name: question
                  in: query
                  required: true
                  schema: { type: string }
                  example: 你好
              responses:
                '200':
                  description: sse
                  content:
                    text/event-stream:
                      schema: { type: string }
          /api/ws/chat:
            get:
              summary: 实时对话
              x-protocol: websocket
              x-messages:
                - '{"type":"ping"}'
                - '{"type":"peers"}'
              responses:
                '101':
                  description: ws
                '401':
                  description: invalid token
        """
    ).strip()

    _title, _srv, endpoints, _warnings, _sha = parse_openapi_catalog(
        spec_yaml, filename="boundary-spec.yaml"
    )
    by_path = {ep.path: ep for ep in endpoints}

    # 1. WebSocket x-protocol normalized to WEBSOCKET method, keeps x-messages & builds WS drafts
    ws_ep = by_path["/api/ws/chat"]
    assert ws_ep.method == "WEBSOCKET"
    assert ws_ep.protocol == "websocket"
    assert ws_ep.request_example == ['{"type":"ping"}', '{"type":"peers"}']
    assert not any("2xx" in w for w in ws_ep.warnings)
    ws_drafts = build_deterministic_drafts(ws_ep, ["functional", "validation", "exception", "auth"])
    ws_cats = [d["category"] for d in ws_drafts]
    assert {"functional", "validation", "exception", "auth"} <= set(ws_cats)
    ws_func = next(d for d in ws_drafts if d["category"] == "functional")
    assert ws_func["request_spec"]["method"] == "WEBSOCKET"
    assert ws_func["request_spec"]["protocol"] == "websocket"
    assert ws_func["request_spec"]["messages"] == ['{"type":"ping"}', '{"type":"peers"}']
    assert ws_func["request_spec"]["expect_handshake_status"] == 101
    ws_auth = next(d for d in ws_drafts if d["category"] == "auth")
    assert ws_auth["request_spec"]["expect_handshake_status"] == 401
    assert ws_auth["request_spec"]["auth_mode"] == "none"

    # 2. Path + pagination query boundaries on GET /api/customer/{id}
    detail_ep = by_path["/api/customer/{id}"]
    detail_data = generate_deterministic_data(detail_ep)
    path_mutations = {
        v["mutation"]
        for v in [*detail_data["negative"], *detail_data["boundary"]]
        if v.get("boundary_group") == "path"
    }
    assert {"wrong_type", "float_for_integer", "below_minimum", "above_maximum"} <= path_mutations
    query_mutations = {
        v["mutation"]
        for v in [*detail_data["negative"], *detail_data["boundary"]]
        if v.get("boundary_group") == "query"
    }
    assert {"wrong_type", "below_minimum", "above_maximum", "above_max_length"} <= query_mutations

    detail_drafts = build_deterministic_drafts(
        detail_ep, ["functional", "validation", "exception", "auth"]
    )
    # Path mutations must actually override request_spec.path (not stay /api/customer/1)
    assert any(d["request_spec"]["path"] == "/api/customer/not_an_integer" for d in detail_drafts)
    # Auth generates both missing-credentials and invalid-token boundary cases
    auth_drafts = [d for d in detail_drafts if d["category"] == "auth"]
    assert len(auth_drafts) == 2
    assert any("invalid-boundary-token" in str(d["request_spec"]["headers"]) for d in auth_drafts)

    # Balanced selection never drops boundary or exception
    balanced = select_balanced_drafts(detail_drafts, max_total=6)
    assert len(balanced) == 6
    assert any(d["category"] == "functional" for d in balanced)
    assert any("boundary" in d["tags"] for d in balanced)
    assert any("negative" in d["tags"] for d in balanced)
    assert any(d["category"] == "exception" for d in balanced)

    # 3. Body schema boundaries (empty_body, whitespace, lengths, formats, enums, arrays)
    create_ep = by_path["/api/customer"]
    create_data = generate_deterministic_data(create_ep)
    assert create_data["valid"]["body"]["phone"] == "13800138000"
    assert len(create_data["valid"]["body"]["password"]) >= 6
    assert len(create_data["valid"]["body"]["tags"]) == 1
    body_mutations = {v["mutation"] for v in [*create_data["negative"], *create_data["boundary"]]}
    assert {
        "empty_body",
        "missing",
        "null",
        "empty_string",
        "whitespace_only",
        "wrong_type",
        "below_min_length",
        "above_max_length",
        "invalid_format",
        "invalid_pattern",
        "invalid_enum",
        "below_min_items",
        "above_max_items",
    } <= body_mutations

    # 4. SSE endpoint functional asserts HTTP 200 without falsely requiring application/json
    sse_ep = by_path["/api/chat/ask/stream"]
    sse_drafts = build_deterministic_drafts(sse_ep, ["functional", "validation", "exception"])
    sse_func = next(d for d in sse_drafts if d["category"] == "functional")
    assert any(
        a["kind"] == "status" and a["expected"] == 200
        for a in sse_func["request_spec"]["assertions"]
    )
    assert not any(a["kind"] == "content_type" for a in sse_func["request_spec"]["assertions"])

    # 5. Java Spring Boot internal type conversion leak detection
    leaks = detect_internal_error_leak(
        '{"code":"500","msg":"Method parameter \'id\': Failed to convert value of type '
        "'java.lang.String' to required type 'java.lang.Long'\"}"
    )
    assert "java_internal_type_leak" in leaks


@pytest.mark.asyncio
async def test_merge_two_standard_openapi_docs_auto_isolates_disjoint_backends(client):
    """验证无 x-services 的独立双后端文档（Java 8081 + Python 8002）合并后自动按服务隔离。"""
    java_doc = textwrap.dedent(
        """
        openapi: 3.1.0
        info:
          title: CRM Java 后端
          version: 1.0.0
        servers:
          - url: http://127.0.0.1:8081
            description: Java 后端直连
        paths:
          /api/customer/list:
            get:
              summary: 客户分页
              responses: { '200': { description: ok } }
        """
    ).strip()

    python_doc = textwrap.dedent(
        """
        openapi: 3.1.0
        info:
          title: CRM Python RAG 后端
          version: 1.0.0
        servers:
          - url: http://127.0.0.1:8002
            description: Python RAG 直连
        paths:
          /health:
            get:
              summary: 健康检查
              responses: { '200': { description: ok } }
        """
    ).strip()

    r1 = await client.post(
        "/api/projects/import/openapi/commit",
        json={
            "project_name": "双后端自动隔离项目",
            "content": java_doc,
            "filename": "crm-java.yaml",
        },
    )
    assert r1.status_code == 201, r1.text
    project_id = r1.json()["project"]["id"]

    r2 = await client.post(
        "/api/projects/import/openapi/commit",
        json={
            "project_id": project_id,
            "content": python_doc,
            "filename": "crm-rag.yaml",
            "merge_with_existing": True,
        },
    )
    assert r2.status_code == 201, r2.text
    merged_eps = r2.json()["catalog"]["endpoints"]
    by_path = {ep["path"]: ep for ep in merged_eps}
    assert by_path["/api/customer/list"]["service_key"] == "default"
    assert by_path["/health"]["service_key"] != "default"

    targets = (await client.get(f"/api/projects/{project_id}/targets")).json()
    t_java = next(t for t in targets if t["base_url"] == "http://127.0.0.1:8081")
    t_py = next(t for t in targets if t["base_url"] == "http://127.0.0.1:8002")
    assert t_java["service_key"] == "default"
    assert t_java["endpoint_count"] == 1
    assert t_py["service_key"] == by_path["/health"]["service_key"]
    assert t_py["endpoint_count"] == 1


@pytest.mark.asyncio
async def test_preflight_auth_scope_rejection_records_explicit_failure_not_silent_empty(client):
    """回归：目标绑定了未放行的 auth_ref 环境变量时，发包前拒绝须记录明确失败提示而非静默空结果。"""
    spec_yaml = textwrap.dedent(
        """
        openapi: 3.1.0
        info:
          title: 鉴权范围拒绝回归
          version: 1.0.0
        servers:
          - url: http://127.0.0.1:8081
        paths:
          /api/customer/list:
            get:
              summary: 客户列表
              responses: { '200': { description: ok } }
        """
    ).strip()
    commit = await client.post(
        "/api/projects/import/openapi/commit",
        json={
            "project_name": "鉴权拒绝显式报错项目",
            "content": spec_yaml,
            "filename": "auth.yaml",
        },
    )
    assert commit.status_code == 201, commit.text
    project_id = commit.json()["project"]["id"]
    targets = (await client.get(f"/api/projects/{project_id}/targets")).json()
    tid = targets[0]["id"]
    # Bind an auth_ref env var NOT present in TARGET_AUTH_ENV_VARS
    patch_res = await client.patch(
        f"/api/projects/{project_id}/targets/{tid}",
        json={"auth_ref": {"kind": "header", "header_name": "token", "env_var": "UNLISTED_TOKEN"}},
    )
    assert patch_res.status_code == 200, patch_res.text

    run_res = await client.post(
        f"/api/projects/{project_id}/acceptance-runs",
        json={
            "target_url_ids": [tid],
            "auto_generate_cases": True,
            "categories": ["functional"],
            "budget": {"max_rounds": 1, "max_target_requests": 5, "max_model_calls": 0},
        },
    )
    assert run_res.status_code == 202, run_res.text
    detail = await _wait_run_done(client, run_res.json()["id"])
    assert detail["verdict"] == "failed"
    ep_cases = detail["url_summaries"][0]["endpoints"][0]["cases"]
    assert len(ep_cases) == 1
    rd = ep_cases[0]["rounds"][0]
    assert rd["status"] == "failed"
    assert rd["error_kind"] == "plan_rejected"
    assert "TARGET_AUTH_ENV_VARS" in rd["assertions"][0]["message"]


@pytest.mark.asyncio
async def test_multi_url_workbench_executes_websocket_cases_and_isolates_stream_history(client):
    """端到端回归：工作台自动生成并实测 WebSocket 用例（101 收发 + 401 拒绝），且不污染历史。"""
    import json as _json
    from http import HTTPStatus

    from websockets.asyncio.server import serve
    from websockets.http11 import Response as WsHttpResponse

    def _process_request(_connection, request):
        token = request.headers.get("token") or request.headers.get("Authorization") or ""
        if "invalid" in token:
            return WsHttpResponse(
                HTTPStatus.UNAUTHORIZED.value,
                HTTPStatus.UNAUTHORIZED.phrase,
                request.headers.__class__(),
                b'{"code":401,"msg":"invalid token"}',
            )
        return None

    async def _ws_handler(websocket):
        await websocket.send(_json.dumps({"type": "welcome", "room": "lobby"}))
        async for raw in websocket:
            text = str(raw)
            if not text.strip():
                await websocket.send(_json.dumps({"type": "error", "content": "消息内容不能为空"}))
                continue
            try:
                data = _json.loads(text)
            except Exception:
                await websocket.send(_json.dumps({"type": "chat", "content": text}))
                continue
            if isinstance(data, dict) and data.get("type") == "ping":
                await websocket.send(_json.dumps({"type": "pong"}))
            else:
                await websocket.send(_json.dumps({"type": "ack", "received": data}))

    async with serve(
        _ws_handler,
        "127.0.0.1",
        0,
        process_request=_process_request,
    ) as server:
        port = server.sockets[0].getsockname()[1]
        base_url = f"http://127.0.0.1:{port}"
        spec_yaml = textwrap.dedent(
            f"""
            openapi: 3.1.0
            info:
              title: WebSocket 工作台实测项目
              version: 1.0.0
            servers:
              - url: {base_url}
            paths:
              /api/ws/chat:
                get:
                  summary: 实时双向对话（WebSocket）
                  x-protocol: websocket
                  x-messages:
                    - '{{"type":"ping"}}'
                    - 'hello from workbench'
                  parameters:
                    - name: room
                      in: query
                      required: false
                      schema: {{ type: string, default: lobby }}
                      example: lobby
                  responses:
                    '101':
                      description: WebSocket 握手成功
                    '401':
                      description: 非法 token 拒绝握手
            """
        ).strip()

        commit = await client.post(
            "/api/projects/import/openapi/commit",
            json={
                "project_name": "WebSocket 实测项目",
                "content": spec_yaml,
                "filename": "ws-workbench.yaml",
            },
        )
        assert commit.status_code == 201, commit.text
        project_id = commit.json()["project"]["id"]
        targets = (await client.get(f"/api/projects/{project_id}/targets")).json()
        tid = targets[0]["id"]

        run_res = await client.post(
            f"/api/projects/{project_id}/acceptance-runs",
            json={
                "target_url_ids": [tid],
                "auto_generate_cases": True,
                "categories": ["functional", "validation", "exception", "auth"],
                "required_categories": ["functional"],
                "budget": {"max_rounds": 1, "max_target_requests": 10, "max_model_calls": 0},
            },
        )
        assert run_res.status_code == 202, run_res.text
        detail = await _wait_run_done(client, run_res.json()["id"])
        assert detail["status"] == "completed"
        assert detail["verdict"] == "passed"

        ws_ep_summary = detail["url_summaries"][0]["endpoints"][0]
        assert ws_ep_summary["endpoint_key"] == "WEBSOCKET /api/ws/chat"
        assert ws_ep_summary["method"] == "WEBSOCKET"
        assert ws_ep_summary["status"] == "passed"
        assert ws_ep_summary["failed"] == 0
        assert ws_ep_summary["passed"] >= 4

        by_cat = {c["category"]: c for c in ws_ep_summary["cases"]}
        assert by_cat["functional"]["status"] == "passed"
        assert by_cat["functional"]["http_status"] == 101
        assert by_cat["auth"]["status"] == "passed"
        assert by_cat["auth"]["http_status"] == 401
        assert by_cat["validation"]["status"] == "passed"
        assert by_cat["exception"]["status"] == "passed"

        # Top-level /api/streams history must NOT be polluted by internal workbench WS probes
        streams_res = await client.get("/api/streams")
        assert streams_res.status_code == 200
        assert streams_res.json()["items"] == []

        # Interactive try-run also supports WebSocket cases cleanly
        try_res = await client.post(
            f"/api/projects/{project_id}/try-run",
            json={
                "mode": "endpoint",
                "origin_override": base_url,
                "request_spec": {
                    "method": "WEBSOCKET",
                    "protocol": "websocket",
                    "path": "/api/ws/chat",
                    "query": {"room": "lobby"},
                    "messages": ['{"type":"ping"}'],
                    "expect_handshake_status": 101,
                    "ws_max_duration_ms": 1400,
                },
            },
        )
        assert try_res.status_code == 200, try_res.text
        try_data = try_res.json()
        assert try_data["status"] == "passed"
        assert try_data["executions"][0]["http_status"] == 101


@pytest.mark.asyncio
async def test_delete_imported_catalog_version_prunes_merged_endpoints_and_orphan_targets(client):
    """回归：删除工作台已导入接口文档会同步裁剪后续合并版本中仅归属该文档的接口并清理孤立目标，同时保留历史报告。"""
    doc_java = textwrap.dedent(
        """
        openapi: 3.1.0
        info:
          title: CRM Java 后端
          version: 1.0.0
        servers:
          - url: http://127.0.0.1:8081
        paths:
          /api/customer/list:
            get:
              summary: 客户列表
              responses: { '200': { description: ok } }
        """
    ).strip()
    doc_rag = textwrap.dedent(
        """
        openapi: 3.1.0
        info:
          title: CRM RAG 后端
          version: 1.0.0
        servers:
          - url: http://127.0.0.1:8002
        paths:
          /health:
            get:
              summary: 健康检查
              responses: { '200': { description: ok } }
        """
    ).strip()

    r1 = await client.post(
        "/api/projects/import/openapi/commit",
        json={
            "project_name": "删除文档回归项目",
            "content": doc_java,
            "filename": "crm-java.yaml",
        },
    )
    assert r1.status_code == 201, r1.text
    project_id = r1.json()["project"]["id"]

    r2 = await client.post(
        "/api/projects/import/openapi/commit",
        json={
            "project_id": project_id,
            "content": doc_rag,
            "filename": "crm-rag.yaml",
            "merge_with_existing": True,
        },
    )
    assert r2.status_code == 201, r2.text
    assert r2.json()["catalog"]["endpoint_count"] == 2
    assert len((await client.get(f"/api/projects/{project_id}/targets")).json()) == 2

    # 1. Delete earlier doc v1 -> v2 prunes crm-java.yaml endpoints and orphaned 8081 target
    del_v1 = await client.delete(f"/api/projects/{project_id}/catalogs/1")
    assert del_v1.status_code == 204, del_v1.text

    cats_after_v1 = (await client.get(f"/api/projects/{project_id}/catalogs")).json()
    assert [c["version"] for c in cats_after_v1] == [2]
    assert cats_after_v1[0]["endpoint_count"] == 1

    latest_after_v1 = (await client.get(f"/api/projects/{project_id}/catalogs/latest")).json()
    assert [ep["path"] for ep in latest_after_v1["endpoints"]] == ["/health"]

    targets_after_v1 = (await client.get(f"/api/projects/{project_id}/targets")).json()
    assert len(targets_after_v1) == 1
    assert targets_after_v1[0]["base_url"] == "http://127.0.0.1:8002"

    # 2. Delete last doc v2 -> 0 catalogs & 0 targets remain (no legacy backfill resurrection)
    del_v2 = await client.delete(f"/api/projects/{project_id}/catalogs/2")
    assert del_v2.status_code == 204, del_v2.text
    assert (await client.get(f"/api/projects/{project_id}/catalogs")).json() == []
    assert (await client.get(f"/api/projects/{project_id}/targets")).json() == []

    # 3. Deleting missing version returns 404
    del_missing = await client.delete(f"/api/projects/{project_id}/catalogs/99")
    assert del_missing.status_code == 404


def test_alembic_0013_upgrade_downgrade_roundtrip(tmp_path: Path):
    """验证 0013 迁移在空库可完成 upgrade -> downgrade -> upgrade 并生成 27 张业务表。"""
    db_file = tmp_path / "mig_0013.db"
    settings = Settings(database_url=f"sqlite:///{db_file.as_posix()}")
    cfg = Config()
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", settings.sync_database_url.replace("%", "%%"))
    cfg.attributes["settings"] = settings

    command.upgrade(cfg, "head")
    con = sqlite3.connect(db_file)
    try:
        tables = sorted(
            r[0]
            for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        )
        business = [t for t in tables if t != "alembic_version"]
        assert len(business) == 27
        assert "project_configs" in business
        assert "global_memories" in business
        thread_cols = {r[1] for r in con.execute("PRAGMA table_info(assistant_threads)").fetchall()}
        assert {"summary_text", "compressed_rounds"} <= thread_cols
    finally:
        con.close()

    command.downgrade(cfg, "20261205_0012")
    command.upgrade(cfg, "head")
    con = sqlite3.connect(db_file)
    try:
        tables = {
            r[0]
            for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert {"project_configs", "global_memories"} <= tables
    finally:
        con.close()


@pytest.mark.asyncio
async def test_project_config_jwt_acquisition_injection_and_batch_case_delete(app, client):
    """验证项目级配置持久化、扫描登录接口获取 JWT 并自动注入执行、脱敏不回显以及批量清用例。"""
    from fastapi import Header

    jwt_app = FastAPI()
    valid_token = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ0ZXN0ZXIifQ.mock-sig-12345"

    @jwt_app.post("/api/user/login")
    async def login(payload: dict):
        if payload.get("email") == "tester@demo.local" and payload.get("password") == "pass-999":
            return {"code": "200", "data": {"token": valid_token}}
        return JSONResponse({"code": "401", "msg": "bad credentials"}, status_code=401)

    @jwt_app.get("/api/orders/me")
    async def my_orders(token: str | None = Header(default=None)):
        if token != valid_token:
            return JSONResponse({"code": "401", "msg": "unauthorized"}, status_code=401)
        return {"code": "200", "data": {"orders": [1, 2]}}

    async with _running_app(jwt_app) as base_url:
        doc = textwrap.dedent(
            f"""
            openapi: 3.0.3
            info:
              title: JWT 受保护订单服务
              version: 1.0.0
            servers:
              - url: {base_url}
            paths:
              /api/user/login:
                post:
                  summary: 用户登录
                  requestBody:
                    required: true
                    content:
                      application/json:
                        schema:
                          type: object
                          required: [email, password]
                          properties:
                            email: {{ type: string }}
                            password: {{ type: string }}
                  responses:
                    '200': {{ description: ok }}
              /api/orders/me:
                get:
                  summary: 我的订单列表
                  security:
                    - bearerAuth: []
                  responses:
                    '200': {{ description: ok }}
            """
        ).strip()

        imported = await client.post(
            "/api/projects/import/openapi/commit",
            json={
                "project_name": "JWT 协同测试项目",
                "content": doc,
                "filename": "jwt-orders.yaml",
            },
        )
        assert imported.status_code == 201, imported.text
        project_id = imported.json()["project"]["id"]
        targets = (await client.get(f"/api/projects/{project_id}/targets")).json()
        target_id = targets[0]["id"]

        # 1. 项目级配置持久化 allow_writes & workbench_selection
        patch_cfg = await client.patch(
            f"/api/projects/{project_id}/config",
            json={
                "allow_writes": True,
                "workbench_selection": {"unchecked_endpoints_by_url": {target_id: []}},
            },
        )
        assert patch_cfg.status_code == 200
        assert patch_cfg.json()["allow_writes"] is True
        assert patch_cfg.json()["workbench_selection"]["unchecked_endpoints_by_url"] == {
            target_id: []
        }

        # 2. 保存项目级测试账号并通过工具扫描全目录登录获取 JWT（验证脱敏不回显）
        from api_agent.acceptance.workbench_collab import (
            acquire_project_auth_token_tool,
            save_project_test_account_tool,
        )

        saved_acc = await save_project_test_account_tool(
            app.state.database,
            {
                "project_id": project_id,
                "email": "tester@demo.local",
                "password": "pass-999",
                "token_header_name": "token",
                "token_prefix": "",
            },
            current_test={"project_id": project_id},
        )
        assert saved_acc["ok"] is True

        # 确认 GET /config 不泄露明文密码
        cfg_resp = (await client.get(f"/api/projects/{project_id}/config")).json()
        assert cfg_resp["test_account"]["identifier"] == "tester@demo.local"
        assert cfg_resp["test_account"]["has_password"] is True
        assert "pass-999" not in str(cfg_resp)

        # 未授权扫描全目录登录时，如果登录接口不在本次勾选列表中必须提示征询授权
        need_perm = await acquire_project_auth_token_tool(
            app.state.database,
            app.state.settings,
            {"project_id": project_id, "allow_full_catalog_scan": False},
            current_test={
                "project_id": project_id,
                "selected_target_url_ids": [target_id],
                "selected_endpoint_keys": ["GET /api/orders/me"],
            },
        )
        assert need_perm["ok"] is False
        assert need_perm["error"] == "login_scan_approval_required"

        # 获得批准后自动发现 POST /api/user/login 并登录获取 JWT
        acquired = await acquire_project_auth_token_tool(
            app.state.database,
            app.state.settings,
            {
                "project_id": project_id,
                "allow_full_catalog_scan": True,
                "token_header_name": "token",
                "token_prefix": "",
            },
            current_test={
                "project_id": project_id,
                "selected_target_url_ids": [target_id],
                "selected_endpoint_keys": ["GET /api/orders/me"],
            },
        )
        assert acquired["ok"] is True, acquired
        assert valid_token not in str(acquired)  # 返回值绝不回显明文 JWT

        cfg_after_jwt = (await client.get(f"/api/projects/{project_id}/config")).json()
        assert cfg_after_jwt["has_runtime_token"] is True
        assert valid_token not in str(cfg_after_jwt)

        # 3. 执行受 JWT 保护的接口 -> 自动注入项目级 runtime token 并返回 200 通过
        run_res = await client.post(
            f"/api/projects/{project_id}/acceptance-runs",
            json={
                "target_url_ids": [target_id],
                "selected_endpoints_by_url": {target_id: ["GET /api/orders/me"]},
                "auto_generate_cases": True,
                "categories": ["functional"],
                "allow_writes": False,
                "budget": {"max_rounds": 1, "max_target_requests": 10, "max_model_calls": 0},
            },
        )
        assert run_res.status_code == 202, run_res.text
        detail = await _wait_run_done(client, run_res.json()["id"])
        assert detail["status"] == "completed"
        url_sum = detail["url_summaries"][0]
        assert url_sum["passed"] >= 1
        assert url_sum["failed"] == 0

        # 4. 批量删除清空 URL 对应的已生成测试用例
        before_cases = (await client.get(f"/api/projects/{project_id}/cases")).json()
        assert len(before_cases) >= 1
        del_batch = await client.delete(
            f"/api/projects/{project_id}/cases",
            params={"endpoint_key": ["GET /api/orders/me"]},
        )
        assert del_batch.status_code == 200
        assert del_batch.json()["deleted"] >= 1
        after_cases = (await client.get(f"/api/projects/{project_id}/cases")).json()
        assert all(c["endpoint_key"] != "GET /api/orders/me" for c in after_cases)


@pytest.mark.asyncio
async def test_crm_register_confirm_password_empty_prefix_login_injection_and_plan_phases(
    app, client
):
    """回归：模拟 CRM 鉴权链（confirmPassword 校验 + 自定义 token 零前缀 + 登录凭据注入）。"""
    import json as _json

    from fastapi import Header

    crm_mock = FastAPI()
    registered_users: dict[str, str] = {}
    issued_token = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJjcm0tdGVzdCJ9.crm-mock-sig-999"

    @crm_mock.post("/api/user/register")
    async def register(payload: dict):
        if payload.get("password") != payload.get("confirmPassword"):
            return {"code": "500", "msg": "两次密码输入不一致", "data": None}
        email = str(payload.get("email") or "").strip()
        if "@" not in email:
            return {"code": "400", "msg": "邮箱格式不正确", "data": None}
        registered_users[email] = str(payload.get("password") or "")
        return {"code": "200", "msg": "操作成功", "data": "注册成功"}

    @crm_mock.post("/api/user/login")
    async def login(payload: dict):
        email = str(payload.get("email") or "").strip()
        pwd = str(payload.get("password") or "")
        if registered_users.get(email) == pwd:
            return {"code": "200", "msg": "登录成功", "data": {"token": issued_token, "userId": 42}}
        return {"code": "500", "msg": "邮箱或密码错误", "data": None}

    @crm_mock.get("/api/customer/list")
    async def customer_list(token: str | None = Header(default=None)):
        # CRM strictly requires raw JWT in `token` header (NO "Bearer " prefix!)
        if token != issued_token:
            return JSONResponse(
                {"code": "401", "msg": "未登录或 token 失效", "data": None}, status_code=401
            )
        return {"code": "200", "msg": "操作成功", "data": {"total": 2, "list": [{"id": 1}]}}

    async with _running_app(crm_mock) as base_url:
        crm_doc = textwrap.dedent(
            f"""
            openapi: 3.1.0
            info:
              title: CRM Mock 鉴权闭环
              version: 1.0.0
            servers:
              - url: {base_url}
            paths:
              /api/user/register:
                post:
                  summary: 用户注册
                  requestBody:
                    required: true
                    content:
                      application/json:
                        schema:
                          type: object
                          required: [name, email, phone, company, password, confirmPassword]
                          properties:
                            name: {{ type: string }}
                            email: {{ type: string, format: email }}
                            phone: {{ type: string, pattern: '^1[3-9]\\d{{9}}$' }}
                            company: {{ type: string }}
                            password: {{ type: string, minLength: 6 }}
                            confirmPassword: {{ type: string }}
                        example:
                          name: 接口测试用户
                          email: apireg@example.com
                          phone: '13900003333'
                          company: 测试公司
                          password: DEMO_PASSWORD_123
                          confirmPassword: DEMO_PASSWORD_123
                  responses:
                    '200': {{ description: ok }}
              /api/user/login:
                post:
                  summary: 用户登录
                  requestBody:
                    required: true
                    content:
                      application/json:
                        schema:
                          type: object
                          required: [email, password]
                          properties:
                            email: {{ type: string, format: email }}
                            password: {{ type: string }}
                        example:
                          email: demo@example.com
                          password: DEMO_PASSWORD_123
                  responses:
                    '200':
                      description: ok
                      content:
                        application/json:
                          schema:
                            type: object
                            properties:
                              code: {{ type: string }}
                              msg: {{ type: string }}
                              data:
                                type: object
                                properties:
                                  token: {{ type: string }}
                                  userId: {{ type: integer }}
              /api/customer/list:
                get:
                  summary: 客户列表
                  parameters:
                    - name: token
                      in: header
                      required: true
                      schema: {{ type: string }}
                      example: REPLACE_WITH_TOKEN
                  responses:
                    '200':
                      description: ok
                      content:
                        application/json:
                          schema:
                            type: object
                            properties:
                              code: {{ type: string }}
                              data:
                                type: object
                                properties:
                                  total: {{ type: integer }}
                                  list: {{ type: array, items: {{ type: object }} }}
            """
        ).strip()

        imported = await client.post(
            "/api/projects/import/openapi/commit",
            json={
                "project_name": "CRM 鉴权回归",
                "content": crm_doc,
                "filename": "crm-auth.yaml",
            },
        )
        assert imported.status_code == 201, imported.text
        project_id = imported.json()["project"]["id"]
        target_id = (await client.get(f"/api/projects/{project_id}/targets")).json()[0]["id"]

        from api_agent.acceptance.workbench_collab import (
            acquire_project_auth_token_tool,
            inspect_workbench_test_plan,
            save_project_test_account_tool,
        )

        # 1. 全局规划预检必须识别前置登录/注册契约与无 Bearer 前缀的 token 头
        plan = await inspect_workbench_test_plan(
            app.state.database,
            {"project_id": project_id, "target_url_ids": [target_id]},
        )
        assert plan["inferred_auth_header"] == "token"
        assert plan["inferred_auth_prefix"] == ""
        assert plan["credential_status"] == "needs_account_or_token"
        assert len(plan["prerequisite_analysis"]["prerequisite_endpoints"]) == 2
        assert plan["execution_phases"][0]["tool"] == "acquire_project_auth_token"

        # 2. 保存账号时不传 token_prefix -> 自动推断为空前缀 ""（绝不误变为 Bearer）
        saved = await save_project_test_account_tool(
            app.state.database,
            {
                "project_id": project_id,
                "email": "auto_crm@example.com",
                "password": "RealPass9876",
            },
        )
        assert saved["ok"] is True
        assert saved["test_account"]["token_header_name"] == "token"
        assert saved["test_account"]["token_prefix"] == ""

        # 持久化读取也必须保留空前缀 ""
        cfg_before = (await client.get(f"/api/projects/{project_id}/config")).json()
        assert cfg_before["test_account"]["token_prefix"] == ""

        # 3. 故意在未注册时登录 -> 必须返回脱敏的服务端业务错误文案供主 Agent 思考
        fail_login = await acquire_project_auth_token_tool(
            app.state.database,
            app.state.settings,
            {"project_id": project_id, "create_account_if_needed": False},
        )
        assert fail_login["ok"] is False
        assert fail_login["response_code"] == "500"
        assert "邮箱或密码错误" in (fail_login.get("response_msg") or "")
        assert "RealPass9876" not in str(fail_login)

        # 4. 授权自动注册 + 登录 -> confirmPassword 自动同步，注册并登录拿 Token 成功
        ok_login = await acquire_project_auth_token_tool(
            app.state.database,
            app.state.settings,
            {"project_id": project_id, "create_account_if_needed": True},
        )
        assert ok_login["ok"] is True, ok_login
        assert ok_login["header_name"] == "token"
        assert ok_login["token_prefix"] == ""
        assert issued_token not in str(ok_login)
        assert ok_login["register_attempt"]["business_code"] == "200"

        # 5. 执行全部接口（含 login 和受保护 customer/list）：验证登录注入与裸 token 头
        run_res = await client.post(
            f"/api/projects/{project_id}/acceptance-runs",
            json={
                "target_url_ids": [target_id],
                "auto_generate_cases": True,
                "categories": ["functional"],
                "allow_writes": True,
                "budget": {"max_rounds": 1, "max_target_requests": 10, "max_model_calls": 0},
            },
        )
        assert run_res.status_code == 202, run_res.text
        detail = await _wait_run_done(client, run_res.json()["id"])
        assert detail["verdict"] == "passed", detail["url_summaries"]
        by_ep = {ep["endpoint_key"]: ep for ep in detail["url_summaries"][0]["endpoints"]}
        assert by_ep["POST /api/user/login"]["status"] == "passed"
        assert by_ep["GET /api/customer/list"]["status"] == "passed"
        assert issued_token not in _json.dumps(detail, ensure_ascii=False)
        assert "RealPass9876" not in _json.dumps(detail, ensure_ascii=False)

        # 6. 验证受控内存账号通道：即使 LLM 只传脱敏占位符 [EMAIL]/[REDACTED]，仍能安全保存真实凭据
        from api_agent.acceptance.workbench_collab import extract_ephemeral_workbench_credentials

        ephemeral = extract_ephemeral_workbench_credentials(
            "请用测试账号 admin@elcrms.com，密码 Pass4321 登录并测全部接口"
        )
        assert ephemeral["identifier"] == "admin@elcrms.com"
        assert ephemeral["password"] == "Pass4321"
        saved_from_mem = await save_project_test_account_tool(
            app.state.database,
            {"project_id": project_id, "identifier": "[EMAIL]", "password": "[REDACTED]"},
            ephemeral_creds=ephemeral,
        )
        assert saved_from_mem["ok"] is True
        assert saved_from_mem["test_account"]["identifier"] == "admin@elcrms.com"
        assert saved_from_mem["test_account"]["has_password"] is True
        assert "Pass4321" not in str(saved_from_mem)

        # 7. 验证多测试账号（Agent + 用户）CRUD、启用切换与单独测试鉴权解析
        cfg_multi = (await client.get(f"/api/projects/{project_id}/config")).json()
        assert len(cfg_multi["test_accounts"]) == 2
        sources_by_ident = {a["identifier"]: a["source"] for a in cfg_multi["test_accounts"]}
        assert sources_by_ident["auto_crm@example.com"] == "agent"
        assert sources_by_ident["admin@elcrms.com"] == "user"

        # 新增第三条用户测试账号
        add_res = await client.post(
            f"/api/projects/{project_id}/test-accounts",
            json={
                "source": "user",
                "identifier_field": "email",
                "identifier": "qa_manual@example.com",
                "password": "ManualPass#1",
                "token_header_name": "token",
                "token_prefix": "",
                "note": "QA 手动维护账号",
                "set_active": False,
            },
        )
        assert add_res.status_code == 201, add_res.text
        added_cfg = add_res.json()
        assert len(added_cfg["test_accounts"]) == 3
        qa_acct = next(
            a for a in added_cfg["test_accounts"] if a["identifier"] == "qa_manual@example.com"
        )
        assert qa_acct["is_active"] is False
        assert "ManualPass#1" not in str(added_cfg)

        # 修改备注但不传密码 -> 原密码保留
        edit_res = await client.put(
            f"/api/projects/{project_id}/test-accounts/{qa_acct['id']}",
            json={"note": "已更新备注"},
        )
        assert edit_res.status_code == 200, edit_res.text
        qa_after = next(a for a in edit_res.json()["test_accounts"] if a["id"] == qa_acct["id"])
        assert qa_after["note"] == "已更新备注"
        assert qa_after["has_password"] is True

        # 切回 Agent 自动注册并已验通的账号，重新获取 Token，再测试 solo-test-auth 接口
        agent_acct = next(
            a for a in edit_res.json()["test_accounts"] if a["identifier"] == "auto_crm@example.com"
        )
        act_res = await client.post(
            f"/api/projects/{project_id}/test-accounts/{agent_acct['id']}/activate"
        )
        assert act_res.status_code == 200
        assert act_res.json()["test_account"]["id"] == agent_acct["id"]
        assert act_res.json()["has_runtime_token"] is False

        re_login = await acquire_project_auth_token_tool(
            app.state.database,
            app.state.settings,
            {"project_id": project_id, "create_account_if_needed": False},
        )
        assert re_login["ok"] is True

        # 受保护接口单独测试鉴权解析（仅本机同源浏览器可调用）：自动返回裸 token 头
        local_headers = {"host": "127.0.0.1:8010", "origin": "http://127.0.0.1:8010"}
        solo_auth = await client.post(
            f"/api/projects/{project_id}/solo-test-auth",
            headers=local_headers,
            json={
                "service_key": "default",
                "base_url": base_url,
                "endpoint_key": "GET /api/customer/list",
                "category": "functional",
            },
        )
        assert solo_auth.status_code == 200, solo_auth.text
        assert solo_auth.json()["injected"] is True
        assert solo_auth.json()["headers"] == {"token": issued_token}

        # 安全边界：跨源调用 solo-test-auth 必须返回 403，未知 endpoint_key 绝不泄露 Token
        solo_foreign = await client.post(
            f"/api/projects/{project_id}/solo-test-auth",
            headers={"host": "127.0.0.1:8010", "origin": "http://evil.example"},
            json={
                "service_key": "default",
                "base_url": base_url,
                "endpoint_key": "GET /api/customer/list",
                "category": "functional",
            },
        )
        assert solo_foreign.status_code == 403
        solo_unknown = await client.post(
            f"/api/projects/{project_id}/solo-test-auth",
            headers=local_headers,
            json={
                "service_key": "default",
                "base_url": base_url,
                "endpoint_key": "GET /api/not-in-catalog",
                "category": "functional",
            },
        )
        assert solo_unknown.status_code == 200
        assert solo_unknown.json()["injected"] is False
        assert solo_unknown.json()["headers"] == {}

        # 登录接口正向用例单独测试：自动替换为已保存账号登录体（非 demo@example.com）
        solo_login = await client.post(
            f"/api/projects/{project_id}/solo-test-auth",
            headers=local_headers,
            json={
                "service_key": "default",
                "base_url": base_url,
                "endpoint_key": "POST /api/user/login",
                "category": "functional",
            },
        )
        assert solo_login.status_code == 200
        assert solo_login.json()["injected"] is True
        assert solo_login.json()["body_override"]["email"] == "auto_crm@example.com"

        # 鉴权边界用例（category=auth）绝不注入登录态
        solo_unauth = await client.post(
            f"/api/projects/{project_id}/solo-test-auth",
            headers=local_headers,
            json={
                "service_key": "default",
                "base_url": base_url,
                "endpoint_key": "GET /api/customer/list",
                "category": "auth",
            },
        )
        assert solo_unauth.status_code == 200
        assert solo_unauth.json()["injected"] is False

        # 删除手工测试账号
        del_res = await client.delete(f"/api/projects/{project_id}/test-accounts/{qa_acct['id']}")
        assert del_res.status_code == 200
        assert len(del_res.json()["test_accounts"]) == 2

        # 8. 验证逐接口流式状态推送（先 queued 再逐接口 generating->ready；执行实时透传）
        from api_agent.acceptance.multi_agent import (
            format_xiaoy_final_summary,
            run_workbench_collaborative_test,
        )

        progress_events: list[dict] = []
        case_result_events: list[dict] = []

        collab_res = await run_workbench_collaborative_test(
            app.state.acceptance_runs,
            app.state.database,
            {
                "project_id": project_id,
                "target_url_ids": [target_id],
                "cases_per_endpoint": 2,
                "regenerate": True,
            },
            on_endpoint_progress=lambda ev: progress_events.append(dict(ev)),
            on_case_result=lambda ev: case_result_events.append(dict(ev)),
        )
        assert collab_res.get("stage") == "execution_completed", collab_res

        gen_events = [e for e in progress_events if e.get("phase") == "generating"]
        # 首波必须是 queued 而非同时全量 generating
        first_three_statuses = [e["status"] for e in gen_events[:3]]
        assert all(st == "queued" for st in first_three_statuses), gen_events[:6]
        # 每个接口必须按 generating -> ready（带 cases 列表）逐个状态推进
        ready_events = [e for e in gen_events if e.get("status") == "ready"]
        assert len(ready_events) == 3
        assert all(isinstance(e.get("cases"), list) and len(e["cases"]) >= 1 for e in ready_events)
        # 测试阶段必须实时透传 testing / done 进度与单条 case_result 帧
        test_events = [e for e in progress_events if e.get("phase") == "testing"]
        assert any(e.get("status") == "testing" for e in test_events)
        assert any(e.get("status") == "done" for e in test_events)
        assert len(case_result_events) >= 3

        # 精简总结须保留 mermaid 图表且不堆砌旧版重复逐 URL 计数表
        concise_summary = format_xiaoy_final_summary(collab_res["result_highlights"])
        assert "```mermaid" in concise_summary
        assert "逐目标 URL 表现要点" not in concise_summary

        # 9. 验证工作台 UI 勾选同步工具及协同测试显式限定接口时实时推送 form_patch
        from api_agent.acceptance.workbench_collab import update_workbench_selection_tool

        # replace 模式：仅勾选单个接口，其余自动取消勾选并持久化至项目配置
        sel_one = await update_workbench_selection_tool(
            app.state.database,
            {
                "project_id": project_id,
                "mode": "replace",
                "endpoint_keys": ["GET /api/customer/list"],
            },
        )
        assert sel_one["ok"] is True, sel_one
        assert sel_one["selected_endpoint_keys"] == ["GET /api/customer/list"]
        assert sel_one["form_patch"]["action"] == "selection_updated"
        assert target_id in sel_one["form_patch"]["selected_target_url_ids"]
        unchecked_after_one = sel_one["form_patch"]["unchecked_endpoints_by_url"][target_id]
        assert "POST /api/user/login" in unchecked_after_one
        assert "GET /api/customer/list" not in unchecked_after_one

        # 验证 DB 持久化与刷新后一致
        cfg_persisted = await client.get(f"/api/projects/{project_id}/config")
        assert cfg_persisted.status_code == 200
        assert (
            cfg_persisted.json()["workbench_selection"]["unchecked_endpoints_by_url"][target_id]
            == unchecked_after_one
        )

        # add / remove / select_all 模式切换
        sel_add = await update_workbench_selection_tool(
            app.state.database,
            {
                "project_id": project_id,
                "mode": "add",
                "endpoint_keys": ["/api/user/login"],
            },
        )
        assert set(sel_add["selected_endpoint_keys"]) == {
            "GET /api/customer/list",
            "POST /api/user/login",
        }

        sel_rm = await update_workbench_selection_tool(
            app.state.database,
            {
                "project_id": project_id,
                "mode": "remove",
                "endpoint_keys": ["POST /api/user/login"],
            },
        )
        assert sel_rm["selected_endpoint_keys"] == ["GET /api/customer/list"]

        # 协同测试显式限定 endpoint_keys 时须通过 on_form_patch 立刻同步前端勾选框
        emitted_patches: list[dict] = []
        narrow_res = await run_workbench_collaborative_test(
            app.state.acceptance_runs,
            app.state.database,
            {
                "project_id": project_id,
                "endpoint_keys": ["POST /api/user/login"],
                "cases_per_endpoint": 1,
            },
            on_form_patch=lambda p: emitted_patches.append(dict(p)),
        )
        assert narrow_res.get("stage") == "execution_completed", narrow_res
        assert any(
            p.get("action") == "selection_updated"
            and p.get("selected_endpoint_keys") == ["POST /api/user/login"]
            for p in emitted_patches
        ), emitted_patches

        # select_all 恢复全选
        sel_all = await update_workbench_selection_tool(
            app.state.database,
            {"project_id": project_id, "mode": "select_all"},
        )
        assert sel_all["ok"] is True
        assert len(sel_all["selected_endpoint_keys"]) == 3
        assert sel_all["form_patch"]["unchecked_endpoints_by_url"][target_id] == []

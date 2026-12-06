"""End-to-end tests for cases, try-run, scenarios, 10-category acceptance, and recovery."""

from __future__ import annotations

import asyncio
import contextlib
import socket
import textwrap

import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import update

from api_agent.acceptance.models import AcceptanceRun


def _build_mock_crm_app() -> FastAPI:
    """构造本地闭环测试用 CRM 目标服务，覆盖鉴权、搜索、详情、校验、异常泄露与故障替身。"""
    app = FastAPI()
    customers: list[dict] = [
        {"id": 101, "name": "张明", "email": "zm@example.com", "status": "active"},
        {"id": 102, "name": "李华", "email": "lh@example.com", "status": "potential"},
    ]

    @app.post("/api/user/login")
    async def login(request: Request):
        body = await request.json()
        if body.get("email") == "admin@example.com" and body.get("password") == "123456":
            return {"code": "200", "data": {"token": "crm-live-token-xyz"}}
        return JSONResponse({"code": "401", "msg": "invalid credentials"}, status_code=401)

    @app.get("/api/customer/list")
    async def customer_list(request: Request, keyword: str = ""):
        token = request.headers.get("token") or request.headers.get("authorization")
        if token not in {"crm-live-token-xyz", "Bearer crm-live-token-xyz"}:
            return JSONResponse({"code": "401", "msg": "unauthorized"}, status_code=401)
        matched = [
            c for c in customers if not keyword or keyword in c["name"] or keyword in c["email"]
        ]
        return {"code": "200", "data": {"list": matched, "total": len(matched)}}

    @app.get("/api/customer/broken-list")
    async def broken_list():
        # Deliberately omits expected /data/list while returning HTTP 200
        return {"code": "200", "data": {"total": 0}}

    @app.get("/api/customer/{customer_id}")
    async def customer_detail(customer_id: int, request: Request):
        token = request.headers.get("token") or request.headers.get("authorization")
        if token not in {"crm-live-token-xyz", "Bearer crm-live-token-xyz"}:
            return JSONResponse({"code": "401", "msg": "unauthorized"}, status_code=401)
        for item in customers:
            if item["id"] == customer_id:
                return {"code": "200", "data": item}
        return JSONResponse({"code": "404", "msg": "customer not found"}, status_code=404)

    @app.post("/api/customer")
    async def create_customer(request: Request):
        body = await request.json()
        name = body.get("name")
        if name is None or name == "":
            return JSONResponse(
                {"code": "400", "msg": "name is required", "field": "name"},
                status_code=400,
            )
        return {"code": "200", "data": {"id": 201, "name": name}}

    @app.put("/api/customer/{customer_id}")
    async def update_customer(customer_id: int, request: Request):
        body = await request.json()
        if "status" not in body:
            return JSONResponse(
                {
                    "code": "500",
                    "msg": (
                        "java.sql.SQLIntegrityConstraintViolationException: "
                        "Column 'status' cannot be null"
                    ),
                },
                status_code=200,
            )
        return {"code": "200", "data": {"id": customer_id, "status": body["status"]}}

    @app.get("/api/fault-probe")
    async def fault_probe(request: Request):
        if request.headers.get("x-fault-mode") == "503":
            return JSONResponse({"degraded": True, "source": "cache"}, status_code=503)
        return {"degraded": False, "source": "live"}

    return app


@contextlib.asynccontextmanager
async def _running_crm_server():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    config = uvicorn.Config(_build_mock_crm_app(), host="127.0.0.1", port=port, log_level="error")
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
    raise AssertionError(f"acceptance run {run_id} did not finish in time")


CRM_SPEC = textwrap.dedent(
    """\
    openapi: 3.0.3
    info:
      title: Mock CRM
      version: "1.0.0"
    paths:
      /api/user/login:
        post:
          tags: [鉴权]
          summary: 登录
          requestBody:
            required: true
            content:
              application/json:
                schema:
                  type: object
                  required: [email, password]
                  properties:
                    email: { type: string, example: admin@example.com }
                    password: { type: string, example: "123456" }
          responses:
            "200":
              description: OK
      /api/customer/list:
        get:
          tags: [客户]
          summary: 客户搜索
          security:
            - TokenAuth: []
          parameters:
            - name: keyword
              in: query
              schema: { type: string }
              example: "张"
          responses:
            "200":
              description: OK
              content:
                application/json:
                  schema:
                    type: object
                    required: [code, data]
                    properties:
                      code: { type: string }
                      data:
                        type: object
                        properties:
                          list: { type: array, items: { type: object } }
                          total: { type: integer }
      /api/customer/broken-list:
        get:
          tags: [客户]
          summary: 缺字段客户搜索
          responses:
            "200":
              description: OK
      /api/customer/{id}:
        get:
          tags: [客户]
          summary: 客户详情
          security:
            - TokenAuth: []
          parameters:
            - name: id
              in: path
              required: true
              schema: { type: integer }
              example: 101
          responses:
            "200":
              description: OK
        put:
          tags: [客户]
          summary: 更新客户
          responses:
            "200":
              description: OK
      /api/customer:
        post:
          tags: [客户]
          summary: 创建客户
          requestBody:
            required: true
            content:
              application/json:
                schema:
                  type: object
                  required: [name]
                  properties:
                    name: { type: string, minLength: 1, maxLength: 32, example: "王五" }
          responses:
            "200":
              description: OK
      /api/fault-probe:
        get:
          tags: [依赖]
          summary: 依赖降级探针
          responses:
            "200":
              description: OK
    """
)


@pytest.mark.asyncio
async def test_phase1_to_phase4_acceptance_closed_loop(client, app, monkeypatch):
    """完整闭环验收：导入 → 草稿修订 → 试跑/变量链 → 多轮验收/性能/故障/重启恢复。"""
    monkeypatch.setenv("CRM_ACCEPT_TOKEN", "crm-live-token-xyz")
    app.state.settings.target_auth_env_vars = ["CRM_ACCEPT_TOKEN"]

    async with _running_crm_server() as origin:
        app.state.settings.target_allowed_origins = [origin]

        # 1. Import OpenAPI catalog & create project + environment
        committed = await client.post(
            "/api/projects/import/openapi/commit",
            json={
                "project_name": "CRM-Acceptance",
                "filename": "crm.yaml",
                "content": CRM_SPEC,
                "default_origin": origin,
                "default_environment_name": "Local CRM",
            },
        )
        assert committed.status_code == 201
        project_id = committed.json()["project"]["id"]

        envs = (await client.get(f"/api/projects/{project_id}/environments")).json()["items"]
        env_id = envs[0]["id"]
        # Attach auth_ref via append-only environment update (v2)
        env_v2 = await client.put(
            f"/api/environments/{env_id}",
            json={
                "expected_version": 1,
                "origin": origin,
                "allowed_methods": ["GET", "POST", "PUT", "DELETE"],
                "path_templates": [
                    "/api/user/login",
                    "/api/customer/list",
                    "/api/customer/broken-list",
                    "/api/customer/{id}",
                    "/api/customer",
                    "/api/fault-probe",
                ],
                "auth_ref": {
                    "kind": "header",
                    "env_var": "CRM_ACCEPT_TOKEN",
                    "header_name": "token",
                },
                "replay_policy": {"allow_replay": False, "allow_non_idempotent": False},
                "sensitive_field_rules": ["/data/token"],
            },
        )
        assert env_v2.status_code == 200
        assert env_v2.json()["current_version"] == 2

        # 2. Generate deterministic data & drafts (functional + validation + exception)
        drafts_res = await client.post(
            f"/api/projects/{project_id}/drafts/generate",
            json={
                "endpoint_keys": ["GET /api/customer/list", "POST /api/customer"],
                "categories": ["functional", "validation", "exception"],
                "use_agent": False,
                "save_as_drafts": True,
            },
        )
        assert drafts_res.status_code == 200
        drafts_body = drafts_res.json()
        assert len(drafts_body["drafts"]) >= 4
        # Verify missing / null / empty_string distinction in generated negative variants
        neg_mutations = {
            item["mutation"]
            for item in drafts_body["data_samples"]["POST /api/customer"]["negative"]
        }
        assert {"missing", "null", "empty_string", "wrong_type"} <= neg_mutations

        # Approve the functional case for GET /api/customer/list
        func_draft = next(
            d
            for d in drafts_body["drafts"]
            if d["endpoint_key"] == "GET /api/customer/list" and d["category"] == "functional"
        )
        approved = await client.post(
            f"/api/projects/{project_id}/cases/{func_draft['id']}/approve",
            json={"approval_status": "approved", "clear_needs_review": True},
        )
        assert approved.status_code == 200
        assert approved.json()["version"] == 2
        assert approved.json()["approval_status"] == "approved"

        # 3. Interactive Try-Run on endpoint
        try_ep = await client.post(
            f"/api/projects/{project_id}/try-run",
            json={
                "mode": "endpoint",
                "environment_id": env_id,
                "request_spec": {
                    "method": "GET",
                    "path": "/api/customer/list",
                    "query": {"keyword": "张"},
                    "assertions": [
                        {"kind": "status", "expected": 200},
                        {"kind": "json_equals", "pointer": "/data/total", "expected": 1},
                    ],
                },
            },
        )
        assert try_ep.status_code == 200
        assert try_ep.json()["status"] == "passed"
        assert try_ep.json()["executions"][0]["http_status"] == 200

        # 4. Create multi-step business scenario: Login -> Search -> Detail
        sc_res = await client.post(
            f"/api/projects/{project_id}/scenarios",
            json={
                "name": "登录→搜索→查看详情",
                "categories": ["workflow"],
                "variables": {"search_kw": "张"},
                "steps": [
                    {
                        "step_id": "login",
                        "name": "登录获取 Token",
                        "endpoint_key": "POST /api/user/login",
                        "request_spec": {
                            "method": "POST",
                            "path": "/api/user/login",
                            "body": {"email": "admin@example.com", "password": "123456"},
                            "assertions": [
                                {"kind": "status", "expected": 200},
                                {"kind": "json_exists", "pointer": "/data/token"},
                            ],
                            "extract": [
                                {
                                    "name": "crm_token",
                                    "source": "json",
                                    "pointer": "/data/token",
                                    "sensitive": True,
                                }
                            ],
                        },
                    },
                    {
                        "step_id": "search",
                        "name": "搜索客户并提取 ID",
                        "endpoint_key": "GET /api/customer/list",
                        "request_spec": {
                            "method": "GET",
                            "path": "/api/customer/list",
                            "query": {"keyword": "{{search_kw}}"},
                            "headers": {"token": "{{crm_token}}"},
                            "depends_on": ["login"],
                            "assertions": [
                                {"kind": "status", "expected": 200},
                                {"kind": "json_exists", "pointer": "/data/list/0/id"},
                            ],
                            "extract": [
                                {
                                    "name": "customer_id",
                                    "source": "json",
                                    "pointer": "/data/list/0/id",
                                }
                            ],
                        },
                    },
                    {
                        "step_id": "detail",
                        "name": "按提取的客户 ID 查详情",
                        "endpoint_key": "GET /api/customer/{id}",
                        "request_spec": {
                            "method": "GET",
                            "path": "/api/customer/{{customer_id}}",
                            "headers": {"token": "{{crm_token}}"},
                            "depends_on": ["search"],
                            "assertions": [
                                {"kind": "status", "expected": 200},
                                {
                                    "kind": "json_equals",
                                    "pointer": "/data/name",
                                    "expected": "张明",
                                },
                            ],
                        },
                    },
                ],
            },
        )
        assert sc_res.status_code == 201
        scenario_id = sc_res.json()["id"]

        # Try-run scenario directly
        try_sc = await client.post(
            f"/api/projects/{project_id}/try-run",
            json={"mode": "scenario", "environment_id": env_id, "scenario_id": scenario_id},
        )
        assert try_sc.status_code == 200
        assert try_sc.json()["status"] == "passed"
        assert len(try_sc.json()["executions"]) == 3

        # Configure extended test profile (auth matrix + fault stub + perf tiers)
        prof_res = await client.put(
            f"/api/projects/{project_id}/profiles",
            json={
                "environment_id": env_id,
                "auth_matrix": [
                    {
                        "name": "未登录匿名",
                        "role_kind": "unauthenticated",
                        "auth_kind": "none",
                        "expected_status": 401,
                    },
                    {
                        "name": "过期会话",
                        "role_kind": "expired",
                        "auth_kind": "header",
                        "header_name": "token",
                        "expected_status": 401,
                    },
                    {
                        "name": "管理员角色",
                        "role_kind": "role_a",
                        "auth_kind": "header",
                        "header_name": "token",
                        "env_var": "CRM_ACCEPT_TOKEN",
                        "expected_status": 200,
                    },
                ],
                "fault_stubs": [
                    {
                        "name": "上游 503 降级读缓存",
                        "endpoint_key": "GET /api/fault-probe",
                        "fault_type": "http_error",
                        "inject_headers": {"x-fault-mode": "503"},
                        "expected_status": 503,
                        "max_latency_ms": 2000,
                        "expected_degraded_pointer": "/degraded",
                        "expected_degraded_value": True,
                    }
                ],
                "perf_config": {
                    "tiers": [2, 4],
                    "requests_per_tier": 6,
                    "max_p95_ms": 2000,
                    "max_p99_ms": 3000,
                    "max_error_rate": 0.05,
                    "min_rps": 1.0,
                },
            },
        )
        assert prof_res.status_code == 200

        # 5. Launch full PASSING acceptance run across functional/workflow/auth/fault/perf.
        start_pass = await client.post(
            f"/api/projects/{project_id}/acceptance-runs",
            json={
                "name": "CRM 核心闭环验收",
                "environment_id": env_id,
                "endpoint_keys": ["GET /api/customer/list", "GET /api/fault-probe"],
                "scenario_ids": [scenario_id],
                "categories": ["functional", "workflow", "auth", "dependency_fault", "performance"],
                "required_categories": [
                    "functional",
                    "workflow",
                    "auth",
                    "dependency_fault",
                    "performance",
                ],
                "allow_writes": True,
                "budget": {"max_rounds": 2, "max_target_requests": 80, "max_model_calls": 0},
            },
        )
        assert start_pass.status_code == 202
        pass_run_id = start_pass.json()["id"]

        pass_detail = await _wait_run_done(client, pass_run_id)
        assert pass_detail["status"] == "completed"
        failed_ev = [e for e in pass_detail["evidence"] if e["passed"] is not True]
        missing_ev = pass_detail["missing_evidence"]
        assert pass_detail["verdict"] == "passed", f"failed={failed_ev} missing={missing_ev}"
        assert pass_detail["performance_report"]["highest_passing_tier"] == 4
        assert len(pass_detail["performance_report"]["tiers"]) == 2
        assert pass_detail["summary_metrics"]["failed_assertions"] == 0

        # Edit the approved case AFTER run -> historical run evidence still references v2!
        edited = await client.put(
            f"/api/projects/{project_id}/cases/{func_draft['id']}",
            json={"name": "已修改的新名字 v3"},
        )
        assert edited.status_code == 200
        assert edited.json()["version"] == 3
        versions = (
            await client.get(f"/api/projects/{project_id}/cases/{func_draft['id']}/versions")
        ).json()
        assert [v["version"] for v in versions] == [3, 2, 1]
        historical_detail = (await client.get(f"/api/acceptance-runs/{pass_run_id}")).json()
        hist_case_ev = [
            e for e in historical_detail["evidence"] if e["case_id"] == func_draft["id"]
        ]
        assert hist_case_ev and all(e["case_version"] == 2 for e in hist_case_ev)

        # 6. Failure acceptance run: broken-list missing /data/list + PUT leaking SQL stacktrace
        # -> triggers Round 1 control follow-up & FAIL verdict.
        broken_case = (
            await client.post(
                f"/api/projects/{project_id}/cases",
                json={
                    "endpoint_key": "GET /api/customer/broken-list",
                    "name": "客户搜索必须返回 /data/list",
                    "category": "functional",
                    "approval_status": "approved",
                    "request_spec": {
                        "method": "GET",
                        "path": "/api/customer/broken-list",
                        "assertions": [
                            {"kind": "status", "expected": 200},
                            {"kind": "json_exists", "pointer": "/data/list"},
                        ],
                    },
                },
            )
        ).json()
        leak_case = (
            await client.post(
                f"/api/projects/{project_id}/cases",
                json={
                    "endpoint_key": "PUT /api/customer/{id}",
                    "name": "更新客户缺 status 禁止泄露 SQL 堆栈",
                    "category": "exception",
                    "approval_status": "approved",
                    "request_spec": {
                        "method": "PUT",
                        "path": "/api/customer/101",
                        "body": {"name": "缺状态"},
                        "assertions": [{"kind": "status", "expected": 200}],
                        "check_no_stacktrace": True,
                    },
                },
            )
        ).json()

        start_fail = await client.post(
            f"/api/projects/{project_id}/acceptance-runs",
            json={
                "name": "缺陷捕获与多轮补测验证",
                "environment_id": env_id,
                "case_ids": [broken_case["id"], leak_case["id"]],
                "categories": ["functional", "exception"],
                "required_categories": ["functional", "exception"],
                "allow_writes": True,
                "budget": {
                    "max_rounds": 3,
                    "max_target_requests": 30,
                    "max_model_calls": 0,
                    "enable_agent_followups": True,
                },
            },
        )
        assert start_fail.status_code == 202
        fail_detail = await _wait_run_done(client, start_fail.json()["id"])
        assert fail_detail["verdict"] == "failed"
        # Round 0 + automatic Round 1 control follow-up on GET /api/customer/broken-list
        assert len(fail_detail["rounds"]) >= 2
        assert fail_detail["rounds"][1]["kind"] == "agent_followup"
        failed_kinds = {e["kind"] for e in fail_detail["evidence"] if e["passed"] is False}
        assert "json_exists" in failed_kinds
        assert "no_stacktrace_leak" in failed_kinds
        # No raw auth secret leaked in report or markdown
        md_res = await client.get(f"/api/acceptance-runs/{fail_detail['id']}/report")
        assert md_res.status_code == 200
        assert "crm-live-token-xyz" not in md_res.text
        assert "不通过" in md_res.text

        # 7. Insufficient Evidence when required category lacks prerequisite (single catalog ver).
        start_insuff = await client.post(
            f"/api/projects/{project_id}/acceptance-runs",
            json={
                "name": "缺少基线契约证据不足验证",
                "environment_id": env_id,
                "endpoint_keys": ["GET /api/customer/list"],
                "categories": ["functional", "compatibility"],
                "required_categories": ["functional", "compatibility"],
                "budget": {"max_rounds": 1, "max_target_requests": 20, "max_model_calls": 0},
            },
        )
        assert start_insuff.status_code == 202
        insuff_detail = await _wait_run_done(client, start_insuff.json()["id"])
        assert insuff_detail["verdict"] == "insufficient_evidence"
        assert any(m["category"] == "compatibility" for m in insuff_detail["missing_evidence"])

        # 8. Startup interruption recovery never re-sends in-flight runs
        async with app.state.database.session() as session:
            await session.execute(
                update(AcceptanceRun)
                .where(AcceptanceRun.id == pass_run_id)
                .values(status="running")
            )
            await session.commit()
        recovered = await app.state.acceptance_runs.recover()
        assert recovered == 1
        rec_detail = (await client.get(f"/api/acceptance-runs/{pass_run_id}")).json()
        assert rec_detail["status"] == "interrupted"
        assert rec_detail["stop_reason"] == "service_restarted"

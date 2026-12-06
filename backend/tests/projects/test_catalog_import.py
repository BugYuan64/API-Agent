"""Tests for unified OpenAPI/source catalog import, version diff, review flags, and overview."""

from __future__ import annotations

import textwrap

import pytest

CRM_OPENAPI_V1 = textwrap.dedent(
    """\
    openapi: 3.0.3
    info:
      title: CRM 接口契约
      version: "1.0.0"
    servers:
      - url: http://127.0.0.1:8088
    paths:
      /api/user/login:
        post:
          tags: [鉴权]
          summary: 管理员登录
          requestBody:
            required: true
            content:
              application/json:
                schema:
                  type: object
                  required: [email, password]
                  properties:
                    email: { type: string, format: email, example: admin@example.com }
                    password: { type: string, minLength: 6, example: "123456" }
          responses:
            "200":
              description: 登录成功
              content:
                application/json:
                  schema:
                    type: object
                    required: [code, data]
                    properties:
                      code: { type: string, example: "200" }
                      data:
                        type: object
                        properties:
                          token: { type: string }
      /api/customer/list:
        get:
          tags: [客户]
          summary: 客户搜索
          security:
            - TokenHeader: []
          parameters:
            - name: keyword
              in: query
              required: false
              schema: { type: string, maxLength: 50 }
              example: "张"
          responses:
            "200":
              description: 查询成功
              content:
                application/json:
                  schema:
                    type: object
                    required: [code, data]
                    properties:
                      code: { type: string, example: "200" }
                      data:
                        type: object
                        properties:
                          list: { type: array, items: { type: object } }
                          total: { type: integer }
      /api/customer/{id}:
        get:
          tags: [客户]
          summary: 客户详情
          security:
            - TokenHeader: []
          parameters:
            - name: id
              in: path
              required: true
              schema: { type: integer, minimum: 1 }
              example: 101
          responses:
            "200":
              description: 详情成功
    """
)

CRM_OPENAPI_V2 = textwrap.dedent(
    """\
    openapi: 3.0.3
    info:
      title: CRM 接口契约 v2
      version: "2.0.0"
    servers:
      - url: http://127.0.0.1:8088
    paths:
      /api/user/login:
        post:
          tags: [鉴权]
          summary: 管理员登录
          requestBody:
            required: true
            content:
              application/json:
                schema:
                  type: object
                  required: [email, password]
                  properties:
                    email: { type: string, format: email }
                    password: { type: string, minLength: 6 }
          responses:
            "200":
              description: 登录成功
      /api/customer/list:
        get:
          tags: [客户]
          summary: 客户搜索
          security:
            - TokenHeader: []
          parameters:
            - name: keyword
              in: query
              required: true
              schema: { type: string, maxLength: 50 }
            - name: pageSize
              in: query
              required: false
              schema: { type: integer, minimum: 1 }
          responses:
            "200":
              description: 查询成功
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
                          items: { type: array, items: { type: object } }
      /api/order/create:
        post:
          tags: [订单]
          summary: 创建订单
          responses:
            "201":
              description: 创建成功
    """
)


@pytest.mark.asyncio
async def test_openapi_import_preview_commit_diff_and_review_flagging(client):
    """验证 OpenAPI 预览、生效建项、版本差异、受影响用例标待复核及首页卡片聚合。"""
    preview = await client.post(
        "/api/projects/import/openapi/preview",
        json={"filename": "crm.yaml", "content": CRM_OPENAPI_V1},
    )
    assert preview.status_code == 200
    body = preview.json()
    assert body["endpoint_count"] == 3
    assert body["diff"]["added_count"] == 3
    assert body["server_url"] == "http://127.0.0.1:8088"
    tags = {ep["tag"] for ep in body["endpoints"]}
    assert {"鉴权", "客户"} <= tags

    commit_v1 = await client.post(
        "/api/projects/import/openapi/commit",
        json={
            "project_name": "CRM 系统",
            "project_description": "客户关系管理核心接口",
            "filename": "crm.yaml",
            "content": CRM_OPENAPI_V1,
            "default_environment_name": "Docker 测试",
        },
    )
    assert commit_v1.status_code == 201
    project_id = commit_v1.json()["project"]["id"]
    assert commit_v1.json()["catalog"]["version"] == 1

    # Save a case bound to GET /api/customer/list and a scenario referencing GET /api/customer/{id}
    case_res = await client.post(
        f"/api/projects/{project_id}/cases",
        json={
            "endpoint_key": "GET /api/customer/list",
            "name": "客户列表基础搜索",
            "category": "functional",
            "approval_status": "approved",
            "request_spec": {
                "method": "GET",
                "path": "/api/customer/list",
                "query": {"keyword": "张"},
                "assertions": [{"kind": "status", "expected": 200}],
            },
        },
    )
    assert case_res.status_code == 201
    case_id = case_res.json()["id"]

    sc_res = await client.post(
        f"/api/projects/{project_id}/scenarios",
        json={
            "name": "搜索并查看客户详情",
            "categories": ["workflow"],
            "steps": [
                {
                    "step_id": "detail",
                    "name": "查看客户详情",
                    "endpoint_key": "GET /api/customer/{id}",
                    "request_spec": {
                        "method": "GET",
                        "path": "/api/customer/101",
                        "assertions": [{"kind": "status", "expected": 200}],
                    },
                }
            ],
        },
    )
    assert sc_res.status_code == 201

    # Re-import v2: customer/list changed (keyword required), customer/{id} removed,
    # order/create added.
    preview_v2 = await client.post(
        "/api/projects/import/openapi/preview",
        json={"project_id": project_id, "filename": "crm-v2.yaml", "content": CRM_OPENAPI_V2},
    )
    assert preview_v2.status_code == 200
    diff_p = preview_v2.json()["diff"]
    assert diff_p["added_count"] == 1
    assert diff_p["changed_count"] >= 1
    assert any(
        item["key"] == "GET /api/customer/list"
        and item["change_type"] == "changed"
        and item["breaking"]
        for item in diff_p["items"]
    )
    assert diff_p["removed_count"] == 1
    assert diff_p["breaking_count"] >= 2
    assert diff_p["impacted_case_count"] == 1
    assert diff_p["impacted_scenario_count"] == 1

    commit_v2 = await client.post(
        "/api/projects/import/openapi/commit",
        json={"project_id": project_id, "filename": "crm-v2.yaml", "content": CRM_OPENAPI_V2},
    )
    assert commit_v2.status_code == 201
    assert commit_v2.json()["catalog"]["version"] == 2
    assert commit_v2.json()["diff"]["impacted_case_count"] == 1

    # Bound case and scenario should now be marked needs_review
    cases_after = (await client.get(f"/api/projects/{project_id}/cases")).json()
    assert len(cases_after) == 1
    assert cases_after[0]["id"] == case_id
    assert cases_after[0]["needs_review"] is True
    assert "v2" in cases_after[0]["review_reason"]

    scenarios_after = (await client.get(f"/api/projects/{project_id}/scenarios")).json()
    assert scenarios_after[0]["needs_review"] is True

    # Diff API between v1 and v2
    diff_api = await client.get(
        f"/api/projects/{project_id}/catalogs/diff?from_version=1&to_version=2"
    )
    assert diff_api.status_code == 200
    assert diff_api.json()["removed_count"] == 1

    # Homepage overview card aggregation
    overview = await client.get("/api/projects/overview")
    assert overview.status_code == 200
    cards = overview.json()["items"]
    assert len(cards) == 1
    card = cards[0]
    assert card["name"] == "CRM 系统"
    assert card["endpoint_count"] == 3
    assert card["latest_catalog_version"] == 2
    assert card["needs_review_cases_count"] == 1
    assert card["environments_count"] == 1
    assert card["last_acceptance_verdict"] == "none"

    # Deleting project cleans up all cascaded records cleanly
    deleted = await client.delete(f"/api/projects/{project_id}")
    assert deleted.status_code == 204
    assert (await client.get("/api/projects/overview")).json()["items"] == []


@pytest.mark.asyncio
async def test_source_directory_scan_preview_commit_security_and_confirm(client, tmp_path):
    """验证本机源码目录扫描（FastAPI 路由候选 + 待核对标记 + 源码安全检查 + 人工确认）。"""
    sample_repo = tmp_path / "demo-crm-src"
    sample_repo.mkdir()
    (sample_repo / "app.py").write_text(
        textwrap.dedent(
            """\
            from fastapi import FastAPI, APIRouter

            app = FastAPI()
            customer_router = APIRouter(prefix="/api/customer")

            @customer_router.get("/list")
            def list_customers(keyword: str = ""):
                query = "SELECT * FROM customers WHERE name = '" + keyword + "'"
                return {"code": "200", "data": {"list": []}}

            @customer_router.get("/{customer_id}")
            def get_customer(customer_id: int):
                return {"code": "200", "data": {"id": customer_id}}

            app.include_router(customer_router)
            """
        ),
        encoding="utf-8",
    )

    # Non-local host must be rejected by require_local_browser guard
    blocked = await client.post(
        "/api/projects/import/source/preview",
        json={"directory": str(sample_repo), "enrich_with_agent": False},
        headers={"Host": "evil.example"},
    )
    assert blocked.status_code == 403

    local_headers = {"Host": "127.0.0.1:8010"}
    preview = await client.post(
        "/api/projects/import/source/preview",
        json={"directory": str(sample_repo), "enrich_with_agent": False},
        headers=local_headers,
    )
    assert preview.status_code == 200
    data = preview.json()
    assert data["source_type"] == "source_scan"
    assert data["endpoint_count"] == 2
    assert data["pending_review_count"] == 2
    keys = {ep["key"] for ep in data["endpoints"]}
    assert keys == {"GET /api/customer/list", "GET /api/customer/{customer_id}"}
    # Static security scan catches string-concat SQL
    sql_rules = [f for f in data["security_findings"] if f["rule_id"] == "SEC-SQL-BINDING"]
    assert any(f["status"] == "failed" for f in sql_rules)

    commit = await client.post(
        "/api/projects/import/source/commit",
        json={
            "project_name": "CRM 源码项目",
            "directory": str(sample_repo),
            "enrich_with_agent": False,
            "default_origin": "http://127.0.0.1:8088",
        },
        headers=local_headers,
    )
    assert commit.status_code == 201
    project_id = commit.json()["project"]["id"]

    # Confirm one endpoint manually
    confirmed = await client.patch(
        f"/api/projects/{project_id}/catalogs/1/confirm",
        json={
            "endpoint_key": "GET /api/customer/list",
            "review_status": "confirmed",
            "summary": "客户分页搜索",
            "tag": "客户",
            "auth_required": True,
        },
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["pending_review_count"] == 1
    ep_list = [e for e in confirmed.json()["endpoints"] if e["key"] == "GET /api/customer/list"][0]
    assert ep_list["review_status"] == "confirmed"
    assert ep_list["summary"] == "客户分页搜索"
    assert ep_list["auth_required"] is True

"""Security, boundary, and correctness regression tests from the full code audit."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from api_agent.acceptance.evaluators import (
    execute_case_batch,
    run_readonly_sqlite_validator,
)
from api_agent.acceptance.runner import _parse_max_model_calls
from api_agent.acceptance.skills import (
    TestSkillService as SkillService,
)
from api_agent.acceptance.skills import (
    TestSkillUpdate as SkillUpdate,
)
from api_agent.assistant.registry import AssistantToolRegistry, ToolExecutionContext
from api_agent.execution.schemas import Assertion, RequestCase
from api_agent.execution.service import ExecutionService
from api_agent.infrastructure.api import ApiError
from api_agent.infrastructure.config import Settings
from api_agent.infrastructure.logging import RedactingJsonFormatter
from api_agent.projects.catalog_parser import diff_catalogs, parse_openapi_catalog
from api_agent.projects.catalog_schemas import CatalogEndpoint
from api_agent.tasks.tools import _prepare_spec


def _make_sample_sqlite(path: Path) -> Path:
    conn = sqlite3.connect(path)
    try:
        conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute("INSERT INTO items (name) VALUES ('alpha'), ('beta')")
        conn.commit()
    finally:
        conn.close()
    return path


def test_sqlite_validator_enforces_opt_in_allowlist_and_forbidden_dirs(tmp_path: Path):
    allowed_dir = tmp_path / "allowed"
    allowed_dir.mkdir()
    forbidden_dir = allowed_dir / "internal"
    forbidden_dir.mkdir()
    other_dir = tmp_path / "outside"
    other_dir.mkdir()

    ok_db = _make_sample_sqlite(allowed_dir / "target.db")
    forbidden_db = _make_sample_sqlite(forbidden_dir / "api_agent.db")
    outside_db = _make_sample_sqlite(other_dir / "outside.db")

    validator_base = {
        "name": "count items",
        "query_sql": "SELECT COUNT(*) FROM items",
        "expected_value": 2,
    }

    # 1. Disabled by default when allowed_sqlite_dirs is empty/None
    res_disabled = run_readonly_sqlite_validator({**validator_base, "sqlite_path": str(ok_db)})
    assert res_disabled["passed"] is None
    assert res_disabled["error_kind"] == "sqlite_validator_disabled"

    # 2. Forbidden directory (e.g. API-Agent's own DB dir) rejected even under allowed parent
    res_forbidden = run_readonly_sqlite_validator(
        {**validator_base, "sqlite_path": str(forbidden_db)},
        allowed_sqlite_dirs=[allowed_dir],
        forbidden_dirs=[forbidden_dir],
    )
    assert res_forbidden["passed"] is False
    assert res_forbidden["error_kind"] == "sqlite_path_forbidden"

    # 3. Outside allowed_sqlite_dirs rejected
    res_outside = run_readonly_sqlite_validator(
        {**validator_base, "sqlite_path": str(outside_db)},
        allowed_sqlite_dirs=[allowed_dir],
    )
    assert res_outside["passed"] is False
    assert res_outside["error_kind"] == "sqlite_path_not_allowed"

    # 4. Allowed target DB executes read-only SELECT and passes assertion
    res_ok = run_readonly_sqlite_validator(
        {**validator_base, "sqlite_path": str(ok_db)},
        allowed_sqlite_dirs=[allowed_dir],
        forbidden_dirs=[forbidden_dir],
    )
    assert res_ok["passed"] is True
    assert res_ok["actual"] == 2


@pytest.mark.asyncio
async def test_execute_case_batch_preserves_strict_environment_scope_and_cap(tmp_path: Path):
    settings = Settings(
        database_url=f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
        artifact_dir=tmp_path / "artifacts",
        target_allowed_origins=["http://127.0.0.1:9999"],
    )
    exec_svc = ExecutionService(settings)

    ok_assert = [Assertion(kind="status", expected=200)]

    # Disallowed method POST when environment only allows GET must be rejected under strict_scope
    res_scope = await execute_case_batch(
        execution_service=exec_svc,
        origin="http://127.0.0.1:9999",
        allowed_methods=["GET"],
        path_templates=["/items"],
        auth_ref=None,
        variables={},
        requests=[RequestCase(id="c1", method="POST", path="/items", assertions=ok_assert)],
        strict_scope=True,
    )
    assert res_scope["status"] == "error"
    assert res_scope["error_kind"] != ""

    # Exceeding 50 requests returns explicit too_many_requests instead of silent truncation
    too_many = [
        RequestCase(id=f"c{i}", method="GET", path="/items", assertions=ok_assert)
        for i in range(51)
    ]
    res_cap = await execute_case_batch(
        execution_service=exec_svc,
        origin="http://127.0.0.1:9999",
        allowed_methods=["GET"],
        path_templates=["/items"],
        auth_ref=None,
        variables={},
        requests=too_many,
        strict_scope=True,
    )
    assert res_cap["status"] == "error"
    assert res_cap["error_kind"] == "too_many_requests"


def test_cyclic_openapi_ref_parses_without_recursion_error():
    cyclic_spec = {
        "openapi": "3.0.3",
        "info": {"title": "Cyclic Tree API", "version": "1.0.0"},
        "paths": {
            "/nodes": {
                "post": {
                    "summary": "Create tree node",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/TreeNode"}
                            }
                        },
                    },
                    "responses": {"200": {"description": "OK"}},
                }
            }
        },
        "components": {
            "schemas": {
                "TreeNode": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "parent": {"$ref": "#/components/schemas/TreeNode"},
                        "children": {
                            "type": "array",
                            "items": {"$ref": "#/components/schemas/TreeNode"},
                        },
                    },
                }
            }
        },
    }
    title, _server, endpoints, _warnings, _digest = parse_openapi_catalog(
        json.dumps(cyclic_spec), filename="cyclic.json"
    )
    assert title == "Cyclic Tree API"
    assert len(endpoints) == 1
    assert endpoints[0].key == "POST /nodes"


def test_diff_catalogs_isolates_services_and_counts_breaking_changes():
    svc_a = CatalogEndpoint(
        key="GET /items/{id}",
        service_key="svc_a",
        service_name="Service A",
        method="GET",
        path="/items/{id}",
        summary="A items",
    )
    svc_b = CatalogEndpoint(
        key="GET /items/{itemId}",
        service_key="svc_b",
        service_name="Service B",
        method="GET",
        path="/items/{itemId}",
        summary="B items",
    )
    # Different services sharing a path skeleton must not trigger a false conflict
    diff_multi = diff_catalogs([], [svc_a, svc_b], from_version=None, to_version=1)
    assert diff_multi.breaking_count == 0
    assert not any(c.change_type == "conflict" for c in diff_multi.items)

    # Same service with duplicate conflicting path skeleton increments breaking_count
    svc_a_dup = svc_b.model_copy(update={"service_key": "svc_a", "service_name": "Service A"})
    diff_conflict = diff_catalogs([svc_a], [svc_a, svc_a_dup], from_version=1, to_version=2)
    assert diff_conflict.breaking_count >= 1
    assert any(c.change_type == "conflict" for c in diff_conflict.items)


def test_ephemeral_key_origin_check_supports_camelcase_base_url():
    ctx = ToolExecutionContext(
        scope="model_testing",
        run_id="run-1",
        agent=SimpleNamespace(),  # type: ignore[arg-type]
        settings_context={"baseUrl": "https://api.allowed.example/v1"},
        ephemeral_api_key="sk-ephemeral-secret-123456",
    )
    assert AssistantToolRegistry._can_inject_ephemeral_key(
        {"base_url": "https://api.allowed.example/v1/models"}, ctx
    )
    assert not AssistantToolRegistry._can_inject_ephemeral_key(
        {"base_url": "https://attacker.example/v1"}, ctx
    )


def test_tasks_prepare_spec_prevents_ai_write_escalation():
    spec = _prepare_spec(
        {"origin": "http://127.0.0.1:8081", "allow_writes": True},
        settings_context={"allow_writes": False},
    )
    assert spec.allow_writes is False

    spec_camel = _prepare_spec(
        {"origin": "http://127.0.0.1:8081", "allow_writes": True},
        settings_context={"settings": {"allowWrites": False}},
    )
    assert spec_camel.allow_writes is False


def test_parse_max_model_calls_preserves_explicit_zero():
    assert _parse_max_model_calls({"max_model_calls": 0}) == 0
    assert _parse_max_model_calls({"max_model_calls": None}) == 6
    assert _parse_max_model_calls({}) == 6
    assert _parse_max_model_calls({"max_model_calls": 3}) == 3


@pytest.mark.asyncio
async def test_cannot_disable_or_unset_sole_default_system_skill(app):
    async with app.state.database.session() as session:
        svc = SkillService(session)
        default_skill = await svc.ensure_default_system_skill()

        with pytest.raises(ApiError) as err_disable:
            await svc.update_skill(default_skill.id, SkillUpdate(enabled=False))
        assert err_disable.value.status_code == 400
        assert err_disable.value.code == "cannot_disable_default_system_skill"

        with pytest.raises(ApiError) as err_unset:
            await svc.update_skill(default_skill.id, SkillUpdate(is_default=False))
        assert err_unset.value.status_code == 400
        assert err_unset.value.code == "cannot_unset_sole_default_system_skill"


def test_redacting_formatter_covers_vendor_keys_and_preserves_evidence_ids():
    fmt = RedactingJsonFormatter()
    sample = (
        "google=AIzaSyD1234567890abcdef1234567890abcdef "
        "gh=ghp_1234567890abcdef1234567890 "
        "aws=AKIAIOSFODNN7EXAMPLE "
        "ev=r0:login-wrong-password:a0=500 "
        "kv=auth:password:TopSecret999"
    )
    cleaned = fmt.redact_text(sample)
    assert "AIzaSyD1234567890abcdef1234567890abcdef" not in cleaned
    assert "ghp_1234567890abcdef1234567890" not in cleaned
    assert "AKIAIOSFODNN7EXAMPLE" not in cleaned
    assert "TopSecret999" not in cleaned
    assert "r0:login-wrong-password:a0=500" in cleaned


@pytest.mark.asyncio
async def test_spa_index_sets_no_cache_headers(tmp_path):
    """SPA 回落的 index.html 必须禁用缓存，避免重新构建前端后浏览器继续沿用旧版入口脚本。"""
    import httpx

    from api_agent.infrastructure.config import Settings
    from api_agent.main import create_app

    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    html = "<!doctype html><html><body>ok</body></html>"
    (dist / "index.html").write_text(html, encoding="utf-8")

    spa_app = create_app(
        Settings(
            database_path=tmp_path / "spa.db",
            frontend_root=dist,
            llm_mode="disabled",
        )
    )
    async with spa_app.router.lifespan_context(spa_app):
        transport = httpx.ASGITransport(app=spa_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8010") as http:
            resp = await http.get("/projects")
            assert resp.status_code == 200
            cache_control = resp.headers.get("cache-control", "").lower()
            assert "no-cache" in cache_control
            assert "no-store" in cache_control


def test_assistant_persona_prompts_use_agent_name():
    """助手人设提示词与多 Agent 协同提示词统一使用 Agent，不残留旧称「小Y」。"""
    from api_agent.acceptance.multi_agent import CASE_GENERATOR_SUBAGENT_PROMPT
    from api_agent.assistant.runner import _SCOPE_PROMPTS, AssistantRunManager

    dummy_mgr = object.__new__(AssistantRunManager)
    for scope in ("console", "websocket", "tasks", "model_testing", "workbench"):
        prompt = dummy_mgr._build_system_prompt(scope, "")
        assert "「Agent」" in prompt
        assert "小Y" not in prompt
        assert "小Y" not in _SCOPE_PROMPTS[scope]
    assert "小Y" not in CASE_GENERATOR_SUBAGENT_PROMPT

"""Regression tests for backend correctness, privacy, concurrency, and SQLite optimizations."""

from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest
from sqlalchemy import text
from support.local_server import LocalServer

from api_agent.agent.store import AgentStore
from api_agent.console.models import ConsoleRequestRecord
from api_agent.execution.native import NativeHttpEngine
from api_agent.execution.report import decode_stream
from api_agent.execution.schemas import ExecutionPlan
from api_agent.infrastructure.config import load_settings
from api_agent.infrastructure.database import Database
from api_agent.infrastructure.history import (
    PREVIEW_LIMIT,
    sanitize_console,
    sanitize_stream_event,
)
from api_agent.infrastructure.http import bounded_send
from api_agent.infrastructure.live import (
    EventNotifier,
    await_task_done,
    clamp_float,
    clamp_int,
    merge_headers_ci,
    reject_non_finite_json,
)
from api_agent.infrastructure.logging import REDACTED, RedactingJsonFormatter, is_sensitive_field
from api_agent.knowledge.service import KnowledgeBaseService, KnowledgeError
from api_agent.streams.models import StreamEventRecord
from api_agent.tasks.documents import recognize
from api_agent.tasks.executor import evaluate
from api_agent.tasks.schemas import Check


async def test_bounded_send_allows_empty_204_with_gzip_header():
    """204 空正文即便携带 Content-Encoding: gzip 也不应误报 truncated_gzip。"""

    class EmptyStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            if False:
                yield b""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(204, headers={"Content-Encoding": "gzip"}, stream=EmptyStream())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        response = await bounded_send(
            client,
            client.build_request("DELETE", "http://127.0.0.1/items/1"),
            max_bytes=1024,
        )
    assert response.status_code == 204
    assert response.content == b""


async def test_bounded_send_sse_deadline_clamps_observation_window():
    """外层 deadline 紧贴 SSE 观察窗口时，应平滑收尾并保留已采集事件而非触发外层超时。"""

    class SlowSseStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"event: ping\ndata: first\n\n"
            await asyncio.sleep(0.05)
            yield b"event: ping\ndata: second\n\n"
            await asyncio.sleep(5.0)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=SlowSseStream(),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        deadline = time.monotonic() + 0.25
        async with asyncio.timeout(0.35):
            response = await bounded_send(
                client,
                client.build_request("GET", "http://127.0.0.1/events"),
                max_bytes=64 * 1024,
                sse_options=(20, 5000),
                deadline=deadline,
            )
    sse = response.extensions.get("sse")
    assert sse is not None
    assert sse["stop_reason"] == "observation_complete"
    assert [evt["data"] for evt in sse["events"]] == ["first", "second"]


def test_task_executor_json_equals_distinguishes_bool_and_int():
    """tasks/executor json_equals 应与 json_equal 一致：拒绝 True==1 且接受 1==1.0。"""
    evidence = {"response": {"status": 200, "body": json.dumps({"flag": True, "count": 1.0})}}

    bool_vs_int = evaluate(
        Check(kind="json_equals", pointer="/flag", expected=1),
        evidence,
    )
    assert bool_vs_int["passed"] is False

    int_vs_float = evaluate(
        Check(kind="json_equals", pointer="/count", expected=1),
        evidence,
    )
    assert int_vs_float["passed"] is True


async def test_native_engine_content_type_actual_and_non_finite_json():
    """原生引擎应对 content_type 输出实际观察头，并拒收 NaN JSON 而不崩溃。"""
    server = await LocalServer().start()
    try:
        plan = ExecutionPlan.model_validate(
            {
                "origin": server.base_url,
                "allowed_methods": ["GET"],
                "path_templates": ["/json"],
                "requests": [
                    {
                        "id": "ct-check",
                        "method": "GET",
                        "path": "/json",
                        "assertions": [{"kind": "content_type", "expected": "application/json"}],
                    }
                ],
            }
        )
        result = await NativeHttpEngine().run(plan, {})
        assert result.status == "passed"
        assertion = result.executions[0].assertions[0]
        assert assertion.passed is True
        assert isinstance(assertion.actual, str) and "application/json" in assertion.actual
    finally:
        await server.stop()

    with pytest.raises(ValueError, match="Non-standard JSON constant"):
        json.loads('{"value": NaN}', parse_constant=reject_non_finite_json)


def test_report_decode_stream_preserves_plain_text_and_decodes_base64():
    """decode_stream 不应把 true/pong/OKAY 误解成乱码，同时保留合法 base64 还原。"""
    for plain in ("true", "null", "pong", "OKAY"):
        text_val, _size, truncated = decode_stream(plain)
        assert text_val == plain
        assert truncated is False

    decoded_text, size, truncated = decode_stream("aGVsbG8=")
    assert decoded_text == "hello"
    assert size == 5
    assert truncated is False


def test_privacy_sensitive_field_preserves_boolean_flags_and_redacts_ws_credentials():
    """is_sensitive_field 保留 has_*_api_key 布尔标志，并脱敏真凭据与 ws/wss 嵌入密码。"""
    assert is_sensitive_field("has_api_key", True) is False
    assert is_sensitive_field("has_custom_api_key", False) is False
    assert is_sensitive_field("x-auth-token", "tok_live_secret_123456") is True
    assert is_sensitive_field("client_secret", "sec_live_123456") is True

    cleaned = RedactingJsonFormatter().redact(
        {
            "has_api_key": True,
            "has_custom_api_key": False,
            "x-auth-token": "tok_live_secret_123456",
            "ws_url": "wss://alice:s3cr3tPass@example.com/ws",
        }
    )
    assert cleaned["has_api_key"] is True
    assert cleaned["has_custom_api_key"] is False
    assert cleaned["x-auth-token"] == REDACTED
    assert "s3cr3tPass" not in cleaned["ws_url"]
    assert "wss://" in cleaned["ws_url"]


def test_history_sanitization_scrubs_cross_boundary_secrets_and_stream_events():
    """跨 8KiB 截断边界的秘密与 WebSocket 文本事件载荷都必须脱敏，二进制事件保留原样。"""
    secret = "sk-live-CrossBoundarySecretValue9876543210"
    padding = "a" * (PREVIEW_LIMIT - 20)
    full_body = json.dumps({"pad": padding, "api_key": secret})
    record = ConsoleRequestRecord(
        id="rec-boundary",
        method="POST",
        url="http://127.0.0.1/api",
        request_headers={},
        body_mode="none",
        ok=True,
        status_code=200,
        elapsed_ms=10.0,
        response_headers={},
        response_preview=full_body[:PREVIEW_LIMIT],
        response_bytes=len(full_body),
    )
    sanitize_console(record, full_response=full_body)
    assert secret not in (record.response_preview or "")
    assert "CrossBoundary" not in (record.response_preview or "")

    text_event = StreamEventRecord(
        session_id="ws-1",
        sequence=1,
        direction="in",
        kind="text",
        data='{"token": "tok_ws_live_secret_9999", "note": "Bearer bearer_live_secret_8888"}',
        data_bytes=80,
        elapsed_ms=5,
    )
    changed_text = sanitize_stream_event(text_event)
    assert changed_text is True
    assert "tok_ws_live_secret_9999" not in (text_event.data or "")
    assert "bearer_live_secret_8888" not in (text_event.data or "")

    binary_event = StreamEventRecord(
        session_id="ws-1",
        sequence=2,
        direction="in",
        kind="binary",
        data="AQIDBA==",
        data_bytes=4,
        elapsed_ms=6,
    )
    assert sanitize_stream_event(binary_event) is False
    assert binary_event.data == "AQIDBA=="


def test_documents_recognize_yaml_with_unquoted_iso_date():
    """未加引号的 YAML ISO 日期（如 info.version: 2026-01-01）应保持字符串并完成本地识别。"""
    spec = """
openapi: 3.0.3
info:
  title: Date Spec
  version: 2026-01-01
paths:
  /health:
    get:
      summary: Health check
      responses:
        '200':
          description: ok
"""
    catalog = recognize(spec)
    assert catalog is not None
    assert catalog.format == "openapi"
    assert catalog.title == "Date Spec"
    assert len(catalog.endpoints) == 1


async def test_live_primitives_notifier_non_cancelling_wait_headers_and_clamps():
    """验证 EventNotifier 无丢失唤醒、await_task_done 不取消后台任务、大小写头合并与安全收敛。"""
    notifier = EventNotifier()
    w1 = notifier.snapshot()
    w2 = notifier.snapshot()
    notifier.notify()
    assert w1.is_set() and w2.is_set()
    assert not notifier.snapshot().is_set()

    completed = asyncio.Event()

    async def background_work():
        await asyncio.sleep(0.05)
        completed.set()

    bg = asyncio.create_task(background_work())
    waiter = asyncio.create_task(await_task_done(bg))
    await asyncio.sleep(0.01)
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    await bg
    assert completed.is_set()

    merged = merge_headers_ci(
        {"Content-Type": "text/plain", "X-A": "1"},
        {"content-type": "application/json"},
    )
    assert merged == {"X-A": "1", "content-type": "application/json"}

    assert clamp_int(True, 5, 1, 10) == 5
    assert clamp_int("99", 5, 1, 10) == 10
    assert clamp_float(False, 2.5, 1.0, 5.0) == 2.5
    assert clamp_float(float("nan"), 2.5, 1.0, 5.0) == 2.5
    assert clamp_float(float("inf"), 2.5, 1.0, 5.0) == 2.5


async def test_knowledge_service_cross_origin_key_guard_and_non_finite_embedding(tmp_path):
    """复用主 LLM 端点时跨源自定义密钥不得发往主端点，且非有限向量数值必须被拒绝。"""
    service = KnowledgeBaseService(load_settings(env_file=None, project_root=tmp_path))
    llm_fallback = {"base_url": "https://llm.example.com/v1", "api_key": "sk-llm-only-secret"}

    _url, effective_key_cross, _model = service._effective_connection(
        {
            "use_llm_endpoint": True,
            "base_url": "https://other-embed.example.org/v1",
            "api_key": "sk-other-origin-key",
            "model": "text-embedding-3-small",
        },
        llm_fallback,
    )
    assert effective_key_cross == "sk-llm-only-secret"

    _url, effective_key_same, _model = service._effective_connection(
        {
            "use_llm_endpoint": True,
            "base_url": "https://llm.example.com/v1",
            "api_key": "sk-same-origin-override",
            "model": "text-embedding-3-small",
        },
        llm_fallback,
    )
    assert effective_key_same == "sk-same-origin-override"

    class FakeResponse:
        status_code = 200

        def json(self):
            return {"data": [{"index": 0, "embedding": [0.1, float("nan"), 0.3]}]}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            return FakeResponse()

    import api_agent.knowledge.service as knowledge_module

    original_client = knowledge_module.httpx.AsyncClient
    knowledge_module.httpx.AsyncClient = FakeClient  # type: ignore[assignment]
    try:
        with pytest.raises(KnowledgeError) as exc_info:
            await service.embed_texts(
                ["hello"],
                base_url="https://embed.example.com/v1",
                api_key="sk-test",
                model="text-embedding-3-small",
            )
        assert exc_info.value.code == "embedding_invalid_response"
    finally:
        knowledge_module.httpx.AsyncClient = original_client


def test_agent_store_recover_skips_corrupt_artifacts(tmp_path):
    """损坏或非法命名的遗留 JSON 文件不应导致 AgentStore 启动恢复崩溃。"""
    store = AgentStore(tmp_path)
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "not-a-uuid.json").write_text("{broken", encoding="utf-8")
    (tmp_path / "12345678-1234-5678-1234-567812345678.json").write_text(
        "{not valid json", encoding="utf-8"
    )
    store.recover()


async def test_database_wal_mode_and_performance_indexes(tmp_path):
    """迁移后的 SQLite 数据库应启用 WAL 模式并具备 0009 性能索引。"""
    cfg = load_settings(env_file=None, project_root=tmp_path)
    db = Database(cfg)
    db.migrate()
    try:
        async with db.session() as session:
            mode = (await session.execute(text("PRAGMA journal_mode"))).scalar_one()
            assert str(mode).lower() == "wal"

            rows = (
                (await session.execute(text("SELECT name FROM sqlite_master WHERE type = 'index'")))
                .scalars()
                .all()
            )
            index_names = set(rows)
            expected = {
                "ix_console_requests_created_id",
                "ix_console_requests_status",
                "ix_console_request_cases_order",
                "ix_executions_created_id",
                "ix_stream_sessions_parent_created",
                "ix_stream_sessions_parent_order",
                "ix_model_test_runs_created_id",
                "ix_model_test_runs_status",
                "ix_assistant_messages_thread_order",
            }
            assert expected.issubset(index_names)
    finally:
        await db.dispose()

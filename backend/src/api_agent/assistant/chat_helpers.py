"""助手补全与当前测试快照的共享辅助模块。

从 ``api_agent.tasks.chat`` 迁移出的活跃工具定义、消息校验模型、快照构造与流式补全，
不依赖任何 ``api_agent.tasks.*`` 模块，供助手注册表与运行器复用。
"""

from __future__ import annotations

import json
from contextlib import aclosing
from typing import Any, Literal

from pydantic import Field

from api_agent.agent.service import AgentError
from api_agent.infrastructure.api import ApiInput
from api_agent.llm.schemas import (
    ChatCompletionRequest,
    ChatMessage,
    FunctionDefinition,
    ToolDefinition,
)

MAX_CURRENT_TEST_BYTES = 65_536
MAX_TOOL_RESULT_CHARS = 14_000

READ_CURRENT_TEST_TOOL = ToolDefinition(
    type="function",
    function=FunctionDefinition(
        name="read_current_test_result",
        description=(
            "读取当前测试页面（接口测试 HTTP/SSE、长连接 WebSocket、大模型测试或项目测试工作台）"
            "的实时请求参数、响应状态码、响应头、正文、错误信息、事件流及断言结果。"
            "当用户询问当前测试结果、接口为什么报错、状态码或响应含义、超时原因或如何解决时"
            "必须调用此工具。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "include_body": {
                    "type": "boolean",
                    "description": "是否包含响应正文或事件详情，默认 true。",
                }
            },
        },
    ),
)


class ReviewMessage(ApiInput):
    """A conversation turn, with no tools or client-provided system messages."""

    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=16000)


def _task_record_evidence(record: dict[str, Any] | None) -> dict[str, Any] | None:
    if record is None:
        return None
    return {
        "title": record.get("title"),
        "status": record["status"],
        "stage": record.get("stage"),
        "error_kind": record.get("error_kind"),
        "summary": (record.get("summary") or "")[:6000],
        "results": [
            {
                key: item.get(key)
                for key in ("name", "protocol", "status", "reason", "assertions")
                if key in item
            }
            for item in record.get("results", [])[:40]
        ],
    }


def build_current_test_tool_payload(
    current_test: dict[str, Any] | None,
    record: dict[str, Any] | None,
    agent_context,
    *,
    include_body: bool = True,
) -> dict[str, Any]:
    """构造脱敏、有界的当前测试页读取工具返回体。"""
    payload: dict[str, Any] = {}
    if current_test is not None:
        agent_context.learn(current_test)
        cleaned = agent_context.clean(current_test)
        if not include_body and isinstance(cleaned, dict):
            cleaned = dict(cleaned)
            resp = cleaned.get("response")
            if isinstance(resp, dict) and "body" in resp:
                cleaned["response"] = {**resp, "body": "[omitted by tool argument]"}
            if "events" in cleaned and isinstance(cleaned["events"], list):
                cleaned["events"] = cleaned["events"][:5]
        payload["current_page"] = cleaned

    record_evidence = _task_record_evidence(record)
    if record_evidence is not None:
        agent_context.learn(record_evidence)
        payload["task_record"] = agent_context.clean(record_evidence)

    has_result = bool(
        (isinstance(current_test, dict) and current_test.get("has_result"))
        or record_evidence is not None
    )
    payload["has_result"] = has_result
    if not has_result:
        payload["note"] = (
            "当前测试页尚未产生已完成的测试响应结果（可能仅填写了请求草稿或已清除显示）。"
        )

    serialized = json.dumps(payload, ensure_ascii=False)
    if len(serialized) > MAX_TOOL_RESULT_CHARS:
        return {
            "has_result": has_result,
            "truncated": True,
            "preview": serialized[:MAX_TOOL_RESULT_CHARS],
        }
    return payload


async def _stream_completion_turn(
    agent,
    messages: list[ChatMessage],
    publish,
    model=None,
    *,
    tools: list[ToolDefinition] | None = None,
) -> tuple[str, list]:
    """执行一轮支持流式正文和工具调用的补全；返回 ``(完整脱敏文本, tool_calls)``。"""
    text = ""
    previous = ""
    flushed_until = 0
    redacted_chunks: list[str] = []
    emitted_tool_calls = []
    request = ChatCompletionRequest(
        messages=messages,
        model=model,
        tools=tools,
        tool_choice="auto" if tools else None,
        max_tokens=3500,
        temperature=0.2,
    )
    async with aclosing(agent.client.stream_completion(request)) as stream:
        async for event in stream:
            kind = event.get("type")
            if kind == "tool_calls":
                emitted_tool_calls = event.get("tool_calls") or []
                break
            if kind == "text":
                delta = event.get("delta", "")
                if not delta:
                    continue
                text += delta
                if len(text) > 32000:
                    raise AgentError("model_response_error")
                boundary = text.rfind("\n")
                if boundary >= flushed_until and "\n" in delta:
                    redacted_chunks.append(agent.context.text(text[flushed_until:boundary]))
                    flushed_until = boundary
                    current = "".join(redacted_chunks).strip()
                    if current and current != previous:
                        await publish(current)
                        previous = current
    if flushed_until < len(text):
        redacted_chunks.append(agent.context.text(text[flushed_until:]))
    cleaned_text = "".join(redacted_chunks).strip()
    return cleaned_text, emitted_tool_calls


__all__ = [
    "MAX_CURRENT_TEST_BYTES",
    "MAX_TOOL_RESULT_CHARS",
    "READ_CURRENT_TEST_TOOL",
    "ReviewMessage",
    "build_current_test_tool_payload",
    "_stream_completion_turn",
]

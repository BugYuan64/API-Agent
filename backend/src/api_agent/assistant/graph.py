"""助手多跳工具循环的 LangGraph 状态机组装。

调度：llm_turn -> (execute_tools -> llm_turn)* -> summarize_after_limit -> END。
节点只做状态增量；补全、工具执行、上下文与帧广播由调用方注入的协程负责，
保持既有 NDJSON 帧序列、脱敏与取消语义不变。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from api_agent.llm.schemas import ChatMessage, ToolCall


class AssistantGraphState(TypedDict, total=False):
    """LangGraph 状态通道：仅承载跳间路由所需的引用与增量。"""

    messages: list[ChatMessage]
    hop: int
    max_hops: int
    tools_enabled: bool
    pending_tool_calls: list[ToolCall]
    turn_text: str
    final_text: str
    primary_workbench_run_id: str | None


CompletionTurnFn = Callable[[list[ChatMessage]], Awaitable[tuple[str, list[ToolCall], bool]]]
ExecuteToolsFn = Callable[
    [list[ToolCall], AssistantGraphState], Awaitable[tuple[list[ChatMessage], str | None]]
]


def _route_after_llm(state: AssistantGraphState) -> str:
    pending = state.get("pending_tool_calls") or []
    if not pending:
        return END
    if state.get("hop", 0) < state.get("max_hops", 0):
        return "execute_tools"
    return "summarize_after_limit"


def _route_after_tools(state: AssistantGraphState) -> str:
    if state.get("hop", 0) < state.get("max_hops", 0):
        return "llm_turn"
    return "summarize_after_limit"


def build_assistant_graph(
    *,
    run_completion_turn,
    execute_tool_calls,
    on_after_tools: Callable[[], Any] | None = None,
):
    """编译助手多跳状态图；三个协程由运行器注入，节点不闭包业务状态。"""
    builder = StateGraph(AssistantGraphState)

    async def llm_turn(state: AssistantGraphState) -> dict[str, Any]:
        text, tool_calls, fell_back = await run_completion_turn(
            state["messages"], use_tools=state.get("tools_enabled", False)
        )
        update: dict[str, Any] = {
            "turn_text": text,
            "pending_tool_calls": list(tool_calls or []),
        }
        if fell_back:
            update["tools_enabled"] = False
        if not update["pending_tool_calls"]:
            update["final_text"] = text
        return update

    async def execute_tools(state: AssistantGraphState) -> dict[str, Any]:
        pending = state.get("pending_tool_calls") or []
        tool_messages, primary_run_id = await execute_tool_calls(pending, state)
        new_messages: list[ChatMessage] = [
            *state["messages"],
            ChatMessage(
                role="assistant",
                content=state.get("turn_text") or None,
                tool_calls=pending,
            ),
            *tool_messages,
        ]
        existing_primary = state.get("primary_workbench_run_id")
        update: dict[str, Any] = {
            "messages": new_messages,
            "hop": state.get("hop", 0) + 1,
            "pending_tool_calls": [],
            "primary_workbench_run_id": primary_run_id or existing_primary,
        }
        if on_after_tools is not None:
            result = on_after_tools()
            if hasattr(result, "__await__"):
                await result
        return update

    async def summarize_after_limit(state: AssistantGraphState) -> dict[str, Any]:
        text, _, _ = await run_completion_turn(state["messages"], use_tools=False)
        return {"final_text": text}

    builder.add_node("llm_turn", llm_turn)
    builder.add_node("execute_tools", execute_tools)
    builder.add_node("summarize_after_limit", summarize_after_limit)

    builder.add_edge(START, "llm_turn")
    builder.add_conditional_edges(
        "llm_turn",
        _route_after_llm,
        {
            "execute_tools": "execute_tools",
            "summarize_after_limit": "summarize_after_limit",
            END: END,
        },
    )
    builder.add_conditional_edges(
        "execute_tools",
        _route_after_tools,
        {
            "llm_turn": "llm_turn",
            "summarize_after_limit": "summarize_after_limit",
        },
    )
    builder.add_edge("summarize_after_limit", END)
    return builder.compile()


async def run_assistant_graph(
    *,
    messages: list[ChatMessage],
    max_hops: int,
    tools_enabled: bool,
    run_completion_turn,
    execute_tool_calls,
    on_after_tools: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """以 LangGraph 驱动机器人式工具循环并返回最终状态。"""
    graph = build_assistant_graph(
        run_completion_turn=run_completion_turn,
        execute_tool_calls=execute_tool_calls,
        on_after_tools=on_after_tools,
    )
    initial_state: AssistantGraphState = {
        "messages": messages,
        "hop": 0,
        "max_hops": max_hops,
        "tools_enabled": tools_enabled,
        "pending_tool_calls": [],
        "turn_text": "",
        "final_text": "",
        "primary_workbench_run_id": None,
    }
    return await graph.ainvoke(initial_state, config={"recursion_limit": max_hops * 3 + 10})


__all__ = [
    "AssistantGraphState",
    "build_assistant_graph",
    "run_assistant_graph",
]

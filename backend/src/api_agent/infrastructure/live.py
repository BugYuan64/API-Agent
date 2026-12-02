"""Shared async lifecycle, streaming, header, and coercion primitives.

作用：集中多个业务模块（console、streams、tasks、llm、assistant、execution）重复实现的
流响应清理、后台任务收尾、安全回调派发、大小写无关头合并、边界收敛与非有限 JSON 拒收，
避免各处副本出现细微行为分歧（如缺 `aclosing`、漏判 `bool`/`isfinite`、事件竞争丢失）。
"""

from __future__ import annotations

import asyncio
import inspect
import math
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from typing import Any

from fastapi.responses import StreamingResponse


class ClosingStreamingResponse(StreamingResponse):
    """在客户端提前断开或发送异常时强制关闭异步生成器的流式响应。

    说明：仅关闭本次 HTTP 观察生成器以回收本地订阅器与缓冲区；
    各后台运行器的生命周期独立于观察流，不会被观察者断开而取消。
    """

    async def stream_response(self, send) -> None:
        async with aclosing(self.body_iterator):
            await super().stream_response(send)


class EventNotifier:
    """基于事件对象替换的无丢失广播通知器。

    实现：每次 ``notify()`` 唤醒当前全部等待者后立即替换为新的 ``asyncio.Event``，
    避免多个并发读协程共享同一 ``Event`` 时因 ``clear()`` 竞态丢失唤醒信号。
    """

    def __init__(self) -> None:
        self._event = asyncio.Event()

    def snapshot(self) -> asyncio.Event:
        """获取当前轮次用于等待的 ``asyncio.Event``。"""
        return self._event

    def notify(self) -> None:
        """唤醒当前所有等待者并切换到新的事件对象。"""
        previous = self._event
        self._event = asyncio.Event()
        previous.set()


async def await_task_done(task: asyncio.Task[Any] | None) -> None:
    """事件驱动等待后台任务结束；调用方被取消时绝不取消后台任务本身。"""
    if task is None or task.done():
        return
    done = asyncio.Event()
    task.add_done_callback(lambda _completed: done.set())
    if task.done():
        done.set()
    await done.wait()


async def invoke_callback(callback: Callable[..., Any] | None, *args: Any, **kwargs: Any) -> Any:
    """安全调用同步或异步回调；未提供回调时直接返回 ``None``。"""
    if callback is None:
        return None
    result = callback(*args, **kwargs)
    if inspect.isawaitable(result):
        return await result
    return result


def clamp_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    """把输入安全收敛到 ``[minimum, maximum]`` 整数范围；拒绝 ``bool`` 与非法类型。"""
    if isinstance(value, bool) or value is None:
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, parsed))


def clamp_float(value: Any, default: float, minimum: float, maximum: float) -> float:
    """把输入安全收敛到有限浮点区间；拒绝 ``bool``、``NaN``、``Inf`` 与非法类型。"""
    if isinstance(value, bool) or value is None:
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(parsed):
        return default
    return max(minimum, min(maximum, parsed))


def merge_headers_ci(
    base: dict[str, str] | None,
    override: dict[str, str] | None,
) -> dict[str, str]:
    """按头名大小写无关合并两份请求头，后者覆盖前者，防止同头不同大小写触发重复报错。"""
    merged: dict[str, str] = {}
    key_map: dict[str, str] = {}
    for source in (base or {}, override or {}):
        for raw_key, value in source.items():
            lowered = str(raw_key).lower()
            existing = key_map.get(lowered)
            if existing is not None and existing != raw_key:
                merged.pop(existing, None)
            key_map[lowered] = raw_key
            merged[raw_key] = value
    return merged


def reject_non_finite_json(token: str) -> Any:
    """供 ``json.loads(..., parse_constant=...)`` 拒绝非 RFC 8259 的 ``NaN``/``Infinity``。"""
    raise ValueError(f"Non-standard JSON constant: {token}")


def ndjson_response(iterator: AsyncIterator[str]) -> ClosingStreamingResponse:
    """构造带禁缓冲头与自动关闭生成器的 NDJSON 流响应。"""
    return ClosingStreamingResponse(
        iterator,
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


__all__ = [
    "ClosingStreamingResponse",
    "EventNotifier",
    "await_task_done",
    "clamp_float",
    "clamp_int",
    "invoke_callback",
    "merge_headers_ci",
    "ndjson_response",
    "reject_non_finite_json",
]

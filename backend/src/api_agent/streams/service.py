"""Own bounded WebSocket sessions and coordinate their lifecycle and evidence."""

import asyncio
import base64
import itertools
import time
from typing import Any

import anyio
import httpx

from api_agent.infrastructure.orm import as_utc, new_id, utc_now
from api_agent.infrastructure.outcomes import outcome_for, transport_error_kind
from api_agent.infrastructure.privacy import Context
from api_agent.streams.repository import StreamRepository
from api_agent.streams.schemas import StreamStart
from api_agent.streams.state import (
    MAX_EVENT_CHARS,
    ActiveStream,
    StreamEvent,
    serialize_event,
    serialize_stream,
)
from api_agent.streams.transport import (
    NoRedirectConnect,
    StreamLimitExceeded,
)

_WS_FLUSH_BATCH_SIZE = 20
_WS_FLUSH_INTERVAL_SECONDS = 0.25


class StreamManager:
    """管理本进程内的长连接会话：启动、停止、增量读取与落库。

    作用：WebSocket 是长时间运行的异步任务，不能挂在单个 HTTP 请求上；
    本类持有它们并把事件暴露成可轮询的时间线，使界面刷新后仍可回看。
    实现：``active`` 保存未结束会话，``history`` 保存已结束但仍在内存中的会话
    （供刚结束时的快速回看），超过容量的历史会话只从数据库读取。
    """

    def __init__(self, database, settings):
        """保存数据库与配置，并初始化会话表。

        实现：启动名额在第一次 await 前预留；上限与时长来自配置。
        """
        self.database = database
        self.repository = StreamRepository(database)
        self.repo = self.repository
        self.settings = settings
        self.active: dict[str, ActiveStream] = {}
        self.history: dict[str, ActiveStream] = {}
        self.max_history = 20
        self._ephemeral_ids: set[str] = set()
        self._session_meta: dict[str, dict[str, Any]] = {}

    async def start(
        self,
        payload: StreamStart,
        allowed_origins: list[str] | None = None,
        *,
        persist_history: bool = True,
        source: str = "manual",
        title: str | None = None,
        badge: str | None = None,
        parent_session_id: str | None = None,
        round_index: int = 1,
        case_index: int = 0,
        case_label: str | None = None,
        cooldown_ms: int = 500,
        total_rounds: int = 1,
    ) -> ActiveStream:
        """校验目标后启动一个长连接会话。

        作用：这是唯一的启动入口，范围裁定（合法目标地址 + 可选允许列表）在此生效。
        实现：先限制并发会话数（避免界面误开大量连接把本机端口耗尽），
        在 ``persist_history=True`` 时预写会话行（状态 connecting），
        ``persist_history=False`` 时仅在内存中执行与收集事件而不污染历史表；
        最后把真正的连接过程交给后台任务，使接口能立刻返回会话 ID。
        """
        if len(self.active) >= self.settings.stream_max_sessions:
            raise ValueError("stream_session_limit")
        from api_agent.infrastructure.targets import validate_target

        origins = (
            self.settings.target_allowed_origins if allowed_origins is None else allowed_origins
        )
        schemes = frozenset({"http", "https", "ws", "wss"})
        parsed, origin = validate_target(payload.url, origins, schemes)
        url = _canonical_stream_url(parsed)
        safe_url = Context().text(url)
        effective_source = "ai" if parent_session_id and source == "manual" else source
        stream = ActiveStream(
            id=new_id(), kind=payload.kind, url=safe_url, max_events=payload.max_events
        )
        self.active[stream.id] = stream
        self._session_meta[stream.id] = {
            "persist_history": persist_history,
            "source": effective_source,
            "title": title,
            "badge": badge,
            "parent_session_id": parent_session_id,
            "round_index": round_index,
            "case_index": case_index,
            "case_label": case_label,
            "cooldown_ms": cooldown_ms,
            "total_rounds": total_rounds,
        }
        if not persist_history:
            self._ephemeral_ids.add(stream.id)
        try:
            if persist_history:
                has_custom_meta = (
                    effective_source != "manual"
                    or title is not None
                    or badge is not None
                    or parent_session_id is not None
                    or round_index != 1
                    or case_index != 0
                    or case_label is not None
                    or cooldown_ms != 500
                    or total_rounds != 1
                )
                if has_custom_meta:
                    await self._persist_new(
                        stream,
                        payload,
                        origin,
                        raw_url=url,
                        source=effective_source,
                        title=title,
                        badge=badge,
                        parent_session_id=parent_session_id,
                        round_index=round_index,
                        case_index=case_index,
                        case_label=case_label,
                        cooldown_ms=cooldown_ms,
                        total_rounds=total_rounds,
                    )
                elif url != safe_url:
                    await self._persist_new(stream, payload, origin, raw_url=url)
                else:
                    await self._persist_new(stream, payload, origin)
            stream.task = asyncio.create_task(
                self._run(stream, payload, url), name=f"stream-{stream.kind}-{stream.id[:8]}"
            )
        except BaseException:
            self.active.pop(stream.id, None)
            self._ephemeral_ids.discard(stream.id)
            self._session_meta.pop(stream.id, None)
            raise
        return stream

    async def stop(self, session_id: str, *, reason: str = "client_stopped") -> ActiveStream | None:
        """结束一个会话并等待收尾完成。

        作用：调用方拿到的返回值应当是终态，否则界面会显示“已停止”但状态仍是 open。
        实现：设置 ``stop_reason="client_stopped"`` 后取消任务，再 ``await`` 该任务——
        任务的 ``finally`` 负责落库与状态归一，因此等到它结束就说明证据已经写完。
        已结束的会话直接返回，重复请求幂等。等待设 5 秒上限，
        避免目标侧不响应时把 HTTP 请求一直挂住。
        """
        stream = self.active.get(session_id) or self.history.get(session_id)
        if stream is None:
            return None
        if stream.finished and stream.id not in self.active:
            return stream
        was_finished = stream.finished
        if not was_finished:
            stream.stop_reason = reason
        task = stream.task
        if task is not None and not task.done():
            # A terminal task may already be committing its last evidence.
            # Cancelling that finally block would interrupt the owned teardown.
            if not was_finished:
                task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=5)
            except (TimeoutError, asyncio.CancelledError):
                pass
            except Exception:  # noqa: BLE001 - 收尾异常已由任务自身记录
                pass
        # A task cancelled before its first instruction never enters _run's
        # try/finally. The reserved slot and persisted row still need retiring.
        if task is not None and task.done() and stream.id in self.active:
            if not stream.finished:
                stream.finish("cancelled", reason)
            await self._flush(stream, final=True)
            self._retire_stream(stream)
        return stream

    async def shutdown(self) -> None:
        """应用关闭时回收所有在跑的会话。

        实现：先请求停止再逐个 ``await`` 任务（吞掉取消异常），
        确保没有任务在事件循环关闭后还持有连接。
        """
        await asyncio.gather(
            *(
                self.stop(stream.id, reason="service_shutdown")
                for stream in list(self.active.values())
            ),
            return_exceptions=True,
        )
        # stop() bounds an HTTP caller's wait. Application shutdown must also
        # join tasks still finalizing after that grace period, before DB disposal.
        await asyncio.gather(
            *(stream.task for stream in list(self.active.values()) if stream.task is not None),
            return_exceptions=True,
        )

    async def recover(self) -> int:
        """Close persisted connections lost with the previous process."""
        return await self.repository.recover()

    def forget(self, session_id: str) -> None:
        """把已删除的会话从内存索引中移除。

        作用：删除接口在数据库里删掉记录后，若内存的 ``history`` 还留着同一 ID，
        列表与详情仍会读到一条“已删除”的会话，用户会以为删除没生效。
        实现：只清索引，不碰任务——调用方必须已先 ``stop`` 完成收尾；
        这里即便某条仍在跑也直接丢弃引用，避免删除后继续被读到。
        """
        self.active.pop(session_id, None)
        self.history.pop(session_id, None)
        self._ephemeral_ids.discard(session_id)
        self._session_meta.pop(session_id, None)

    def find(self, session_id: str) -> ActiveStream | None:
        """按 ID 在活跃与近期历史中查找会话。

        实现：先查 ``active`` 再查 ``history``；都不在时返回 None，
        由调用方决定回落数据库还是返回 404。
        """
        return self.active.get(session_id) or self.history.get(session_id)

    def is_active(self, session_id: str) -> bool:
        """判断指定会话当前是否仍在活跃表中运行。"""
        return session_id in self.active

    def session_meta(self, session_id: str) -> dict[str, Any]:
        """读取内存会话的附加元数据（来源、标题、标签、父会话等）。"""
        return dict(self._session_meta.get(session_id) or {})

    def active_sessions(self) -> list[dict[str, Any]]:
        """列出当前活跃的顶层手动长连接会话（排除内部无持久化探针与 AI 子用例）。"""
        items: list[dict[str, Any]] = []
        for stream in list(self.active.values()):
            if stream.id in self._ephemeral_ids:
                continue
            meta = self._session_meta.get(stream.id) or {}
            if meta.get("parent_session_id") is not None:
                continue
            items.append(
                {
                    "id": stream.id,
                    "kind": "manual",
                    "source": meta.get("source", "manual"),
                    "url": Context().text(stream.url),
                    "title": meta.get("title"),
                    "badge": meta.get("badge"),
                    "status": stream.status,
                    "stage": "streaming",
                    "current_round": meta.get("round_index", 1),
                    "total_rounds": meta.get("total_rounds", 1),
                    "completed_cases": 0,
                    "total_cases": 1,
                    "cooldown_ms": meta.get("cooldown_ms", 500),
                    "cooldown_remaining_ms": None,
                    "opened_at": as_utc(stream.opened_at),
                }
            )
        return items

    async def send_text(self, session_id: str, message: str) -> int:
        """向一个 WebSocket 会话发送文本消息。

        作用：长连接测试里“发一条再收一条”是常见验证手法，
        没有这个能力就只能测只读流。
        实现：仅 WebSocket 且状态为 open 时可发；消息长度上限 64KiB；
        发送成功后本地也记一条 ``direction="out"`` 的事件，便于时间线对齐。
        """
        stream = self.find(session_id)
        if stream is None:
            raise ValueError("stream_not_found")
        if stream.kind != "websocket":
            raise ValueError("stream_not_sendable")
        if len(message) > MAX_EVENT_CHARS:
            raise ValueError("stream_message_too_large")
        await self._send_text(stream, message)
        return stream.event_count

    async def _send_text(self, stream: ActiveStream, message: str) -> None:
        """发送一条文本消息，并在发送前与接收侧共享同一份事件预算。

        实现：先取锁、检查状态与剩余额度，再 ``send`` 并本地记账，
        这样“发送”与“收到回显”不会各自越过上限。
        ``connection.close()`` 必须在**释放锁之后**执行——关闭握手需要
        等待接收协程退出，而接收协程可能正等这把锁，持锁关闭会互相卡死。
        """
        connection = None
        limit_hit = False
        async with stream.event_lock:
            if stream.status != "open" or stream.websocket is None:
                raise ValueError("stream_not_open")
            if stream.event_count >= stream.max_events:
                # 已在终态或额度耗尽：不再排队等待传输层，直接判冲突。
                stream.finish("closed", "limits_exceeded")
                raise ValueError("stream_event_limit")
            # 持锁跨越 send，先占用本条目名额并记录出站证据，
            # 避免回显抢在同一窗口内把接收事件插到前面。
            connection = stream.websocket
            if getattr(getattr(connection, "protocol", None), "state", None) is not None:
                # websockets 15 的 Protocol.state 在关闭流程开始后即为 CLOSING；
                # 此时 send() 会挂在写队列上长期不返回（Windows 上尤其明显），
                # 因此必须先判状态，再决定是否发送。
                try:
                    from websockets.protocol import State

                    if connection.protocol.state is not State.OPEN:
                        raise ValueError("stream_not_open")
                except ImportError:  # pragma: no cover - 旧版本无 State 枚举
                    pass
            try:
                await connection.send(message)
            except Exception as error:  # noqa: BLE001
                from websockets.exceptions import ConnectionClosed

                if isinstance(error, (ConnectionClosed, OSError)):
                    # 发送失败不占用事件额度，交给读循环记录真实关闭原因。
                    raise ValueError("stream_not_open") from None
                raise
            stream.sent_count += 1
            stream.append("text", message, direction="out")
            limit_hit = stream.event_count >= stream.max_events
            if limit_hit:
                stream.finish("closed", "limits_exceeded")
        await self._flush(stream)
        if limit_hit and connection is not None:
            # 锁已释放：此时关闭不会与接收协程争锁。
            # 关闭握手可能等对端回应，因此不阻塞调用方——发送路径只负责
            # 发起断开；真正的收尾与落库由读循环的 finally 完成。
            self._close_connection_soon(stream, connection)

    @staticmethod
    def _slice_events_after(stream: ActiveStream, after: int) -> list:
        """利用严格单调连续序号实现 O(k) 增量切片，避免每次轮询线性扫描全部历史帧。"""
        events = stream.events
        if not events or events[-1].sequence <= after:
            return []
        first_seq = events[0].sequence
        if after < first_seq:
            return list(events)
        expected_offset = after - first_seq + 1
        if 0 <= expected_offset < len(events) and events[expected_offset].sequence == after + 1:
            return list(itertools.islice(events, expected_offset, None))
        return [event for event in events if event.sequence > after]

    async def read(
        self, session_id: str, after: int, wait_ms: int = 0
    ) -> tuple[ActiveStream | None, list, bool]:
        """增量读取时间线，可短暂等待新事件（长轮询）。

        作用：让界面用 200ms～2s 的轮询就获得接近实时的体验，
        比再开一条浏览器 WebSocket 更简单，也不会突破本机的连接预算。
        实现：先取 ``sequence > after`` 的事件；若为空且会话未结束，
        最多等 ``wait_ms`` 让 ``notify`` 置位后重取一次——只在有事件或结束时返回，
        避免无意义的空轮询占满请求。
        """
        stream = self.find(session_id)
        if stream is None:
            return None, [], False
        wait_event = stream.notifier.snapshot()
        events = self._slice_events_after(stream, after)
        if not events and not stream.finished and wait_ms > 0:
            try:
                await asyncio.wait_for(wait_event.wait(), timeout=wait_ms / 1000)
            except TimeoutError:
                pass
            events = self._slice_events_after(stream, after)
        return stream, events, stream.finished

    async def _run(self, stream: ActiveStream, payload: StreamStart, url: str) -> None:
        """会话主体：按类型连接、读事件、按上限收尾并落库。

        实现：连接 WebSocket 并记录逐帧证据；
        用独立任务在 ``max_duration_ms`` 后取消本任务，实现总时长上限；
        ``finally`` 统一做收尾——结束状态、落库、移入历史，
        保证无论成功、异常还是被取消，证据都不会丢。
        """
        limit = None
        try:
            limit = asyncio.create_task(
                _cancel_after(stream, payload.max_duration_ms / 1000),
                name=f"stream-limit-{stream.id[:8]}",
            )
            await self._run_websocket(stream, payload, url)
        except StreamLimitExceeded:
            stream.finish("closed", "limits_exceeded")
        except asyncio.CancelledError:
            if stream.stop_reason == "client_stopped":
                stream.finish("cancelled", "client_stopped")
            elif stream.stop_reason == "deadline_exceeded":
                stream.finish("closed", "deadline_exceeded")
            elif stream.stop_reason == "service_shutdown":
                stream.finish("cancelled", "service_shutdown")
            else:
                stream.finish("cancelled", "cancelled")
        except Exception as error:  # noqa: BLE001 - 会话异常必须落成证据而不是 500
            if not stream.error_kind:
                if isinstance(error, (TimeoutError, httpx.TimeoutException)):
                    stream.error_kind = "request_timeout"
                elif isinstance(error, (httpx.HTTPError, OSError)):
                    stream.error_kind = transport_error_kind(error)
                else:
                    stream.error_kind = "stream_failed"
            stream.error_message = outcome_for("error", stream.error_kind).message
            stream.finish(
                "error", stream.stop_reason or "stream_failed", error_kind=stream.error_kind
            )
        finally:
            if limit is not None:
                limit.cancel()
            stream.websocket = None
            stream.signal_change()
            with anyio.CancelScope(shield=True):
                if limit is not None:
                    await asyncio.gather(limit, return_exceptions=True)
                if stream.close_task is not None and not stream.close_task.done():
                    await asyncio.gather(stream.close_task, return_exceptions=True)
                await self._flush(stream, final=True)
            self._retire_stream(stream)

    def _retire_stream(self, stream: ActiveStream) -> None:
        """把已完成会话从活跃表移出；移入近期内存历史前脱敏 URL、关闭原因与非二进制事件。"""
        is_ephemeral = stream.id in self._ephemeral_ids
        is_child = bool((self._session_meta.get(stream.id) or {}).get("parent_session_id"))
        self.active.pop(stream.id, None)
        if not is_ephemeral and not is_child:
            ctx = Context()
            stream.url = ctx.text(stream.url)
            if stream.close_reason:
                stream.close_reason = ctx.text(stream.close_reason)
            if stream.error_message:
                stream.error_message = ctx.text(stream.error_message)
            for event in stream.events:
                if event.event_name:
                    event.event_name = ctx.text(event.event_name)
                if event.kind != "binary" and event.data:
                    scrubbed = ctx.body(event.data, "json")
                    event.data = scrubbed if scrubbed is not None else ""
            self.history[stream.id] = stream
            self._trim_history()
        else:
            self._session_meta.pop(stream.id, None)
        self._ephemeral_ids.discard(stream.id)

    async def _run_websocket(self, stream: ActiveStream, payload: StreamStart, url: str) -> None:
        """建立 WebSocket 连接并逐帧记录。

        实现：用 ``websockets`` 客户端；握手成功的判定来自连接对象本身，
        服务端拒绝（如 401/404）会抛 ``InvalidStatus``，这里读其响应状态码记为
        ``handshake_rejected``；握手成功后置 open 并记录协商到的子协议。
        按消息分片记接收字节；整体期限与客户端心跳管理等待，
        不取消半条消息后重新 recv；达到字节上限立即关闭。
        二进制帧按 base64 记录（保证文本可读且可还原）。
        """
        from websockets.exceptions import ConnectionClosed, InvalidStatus, InvalidURI, PayloadTooBig

        headers = dict(payload.headers)
        try:
            connection = await NoRedirectConnect(
                url,
                additional_headers=headers,
                subprotocols=payload.subprotocols or None,
                open_timeout=payload.connect_timeout_ms / 1000,
                ping_interval=payload.ping_interval_ms / 1000 or None,
                ping_timeout=payload.ping_interval_ms / 1000 or 20,
                close_timeout=3,
                max_size=self.settings.stream_max_bytes,
                max_queue=1,
                proxy=True if self.settings.trust_system_proxy else None,
                compression="deflate",
            )
        except InvalidStatus as error:
            stream.http_status = getattr(error.response, "status_code", None)
            stream.append("error", f"Handshake rejected with HTTP {stream.http_status}")
            stream.error_kind = "handshake_rejected"
            stream.finish("error", "handshake_rejected")
            return
        except (InvalidURI, ValueError):
            stream.error_kind = "invalid_url"
            stream.error_message = outcome_for("error", "invalid_url").message
            stream.finish("error", "connect_failed", error_kind="invalid_url")
            return
        except TimeoutError:
            stream.error_kind = "connect_timeout"
            stream.error_message = "The WebSocket handshake did not complete before the timeout"
            stream.finish("error", "connect_timeout", error_kind="connect_timeout")
            return
        except Exception as error:  # noqa: BLE001 - 连接失败必须落成证据
            stream.error_kind = (
                "tls_error" if transport_error_kind(error) == "tls_error" else "connect_failed"
            )
            stream.error_message = outcome_for("error", stream.error_kind).message
            stream.finish("error", "connect_failed", error_kind=stream.error_kind)
            return

        stream.websocket = connection
        stream.status = "open"
        stream.opened_at = utc_now()
        stream.subprotocol = connection.subprotocol
        stream.append(
            "open",
            "WebSocket handshake complete"
            + (f" (subprotocol={connection.subprotocol})" if connection.subprotocol else ""),
        )
        self._notify_status(stream)
        if self._limits_hit(stream, payload):
            stream.finish("closed", "limits_exceeded")
            await connection.close()
            return
        await self._flush(stream)
        if payload.send:
            stream.send_task = asyncio.create_task(
                self._send_scheduled(stream, payload),
                name=f"stream-send-{stream.id[:8]}",
            )
        last_flush = time.monotonic()
        try:
            while True:
                # Do not cancel a partially consumed message and then resume recv.
                # The session deadline and the library's keepalive own timeouts.
                buffer = bytearray()
                binary = None
                async for fragment in connection.recv_streaming():
                    if binary is None:
                        binary = isinstance(fragment, bytes)
                    raw = fragment if isinstance(fragment, bytes) else fragment.encode()
                    size = len(raw)
                    remaining = self.settings.stream_max_bytes - stream.byte_count
                    stream.byte_count += min(size, remaining)
                    if size > remaining:
                        raise StreamLimitExceeded
                    buffer.extend(raw)
                if binary is None:
                    continue
                message = bytes(buffer) if binary else buffer.decode()
                async with stream.event_lock:
                    if stream.finished:
                        return
                    if isinstance(message, bytes):
                        # 仅对预览所需前缀做 base64 编码（49155 字节 → 65540 字符 > 64KiB），
                        # 保留准确的 truncated 标志同时避免 8MiB 二进制帧产生 10.7MiB 临时字符串。
                        preview_raw = message[:49155]
                        stream.append(
                            "binary",
                            base64.b64encode(preview_raw).decode("ascii"),
                            raw_bytes=len(message),
                        )
                    else:
                        stream.append("text", message)
                    if self._limits_hit(stream, payload):
                        stream.finish("closed", "limits_exceeded")
                        return
                    should_flush = (
                        len(stream.pending) >= _WS_FLUSH_BATCH_SIZE
                        or time.monotonic() - last_flush >= _WS_FLUSH_INTERVAL_SECONDS
                    )
                if should_flush:
                    await self._flush(stream)
                    last_flush = time.monotonic()
                connection.protocol.max_size = self.settings.stream_max_bytes - stream.byte_count
        except ConnectionClosed as error:
            if isinstance(connection.protocol.parser_exc, PayloadTooBig):
                stream.finish("closed", "limits_exceeded")
                return
            # 关闭帧的码与原因挂在 ``rcvd`` 上；``.code``/``.reason`` 在 websockets 15 已弃用。
            received = error.rcvd
            stream.close_code = received.code if received is not None else None
            stream.close_reason = ((received.reason if received is not None else "") or "")[
                :300
            ] or None
            if stream.close_code is None:
                label = "no close frame"
            elif stream.close_code == 1000:
                label = "normal"
            else:
                label = f"code {stream.close_code}"
            async with stream.event_lock:
                if not stream.finished:
                    stream.append("close", f"Target closed the connection ({label})")
                    stream.finish("closed", "target_closed")
        finally:
            if stream.send_task is not None and not stream.send_task.done():
                stream.send_task.cancel()
                with anyio.CancelScope(shield=True):
                    await asyncio.gather(stream.send_task, return_exceptions=True)
            try:
                await connection.close()
            except Exception:  # noqa: BLE001 - 关闭阶段的异常不影响证据
                pass

    async def _send_scheduled(self, stream: ActiveStream, payload: StreamStart) -> None:
        """按设定间隔把预置消息依次发给目标。

        实现：首条立即发（便于立刻验证“发一条收一条”），后续按 ``send_interval_ms`` 间隔；
        目标已关闭或会话结束时提前退出。
        当目标在我们等待间隔期间就关闭了连接，``websocket.send`` 会抛 ``ConnectionClosed``；
        这种情况是**预期内的收尾**，不该被当成用户可见的错误事件——
        否则时间线会多出一条「Send failed: received 1000」噪声，掩盖真正的关闭原因。
        只有非关闭类的发送异常才记录。
        """

        async def _record_send_error() -> None:
            async with stream.event_lock:
                if stream.finished:
                    return
                stream.append("error", "Send failed")
            await self._flush(stream)

        try:
            for index, message in enumerate(payload.send):
                if index and payload.send_interval_ms:
                    await asyncio.sleep(payload.send_interval_ms / 1000)
                if stream.status != "open" or stream.websocket is None:
                    return
                try:
                    await self._send_text(stream, message)
                except Exception as error:
                    # 连接已关闭（ConnectionClosed 及其子类）：静默退出，收尾由读循环记录。
                    from websockets.exceptions import ConnectionClosed

                    if isinstance(error, ConnectionClosed):
                        return
                    if isinstance(error, ValueError) and str(error) in {
                        "stream_not_open",
                        "stream_event_limit",
                    }:
                        return
                    await _record_send_error()
                    return
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 其余异常只记录安全摘要，不掩盖读循环
            await _record_send_error()

    def _limits_hit(self, stream: ActiveStream, payload: StreamStart) -> bool:
        """判断是否触发事件数或字节数上限。

        实现：任一上限达到即返回 True，由调用方以 ``limits_exceeded`` 收尾——
        与“目标主动关闭”区分开，避免把本服务的主动停止误报成目标行为。
        """
        return (
            stream.event_count >= payload.max_events
            or stream.byte_count >= self.settings.stream_max_bytes
        )

    def _notify_status(self, stream: ActiveStream) -> None:
        """唤醒轮询等待者（状态变化时无需等待超时即可返回）。

        实现：通过事件替换广播，避免多个并发长轮询读协程之间发生 clear 竞态。
        """
        stream.signal_change()

    def _close_connection_soon(self, stream: ActiveStream, connection) -> None:
        """在不阻塞调用方的前提下发起关闭。

        作用：额度耗尽时要主动断开，但关闭握手可能等待对端回应；
        让发送 API 为一次关闭挂起数秒会拖慢界面并放大并发争用。
        实现：起一个短生命周期任务去关闭，异常吞掉——
        会话终态与证据已经由 ``finish`` 记录，关闭失败不改写结论。
        """

        async def close() -> None:
            """在有界任务中关闭 socket；关闭错误不覆盖已有结束原因。"""
            try:
                await asyncio.wait_for(connection.close(), timeout=5)
            except (TimeoutError, asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

        if stream.close_task is None or stream.close_task.done():
            stream.close_task = asyncio.create_task(close(), name=f"stream-close-{stream.id[:8]}")

    def _trim_history(self) -> None:
        """限制内存中保留的历史会话数量。

        实现：按结束时间新到旧保留 ``max_history`` 个，
        更早的会话仍可从数据库读取，因此丢弃内存副本不影响可用性。
        """
        while len(self.history) > self.max_history:
            oldest = next(iter(self.history))
            self.history.pop(oldest, None)
            self._session_meta.pop(oldest, None)
            self._ephemeral_ids.discard(oldest)

    async def _persist_new(
        self,
        stream: ActiveStream,
        payload: StreamStart,
        origin: str,
        *,
        raw_url: str | None = None,
        source: str = "manual",
        title: str | None = None,
        badge: str | None = None,
        parent_session_id: str | None = None,
        round_index: int = 1,
        case_index: int = 0,
        case_label: str | None = None,
        cooldown_ms: int = 500,
        total_rounds: int = 1,
    ) -> None:
        """委托存储层预写会话；持久化失败时不得开始目标连接。"""
        await self.repository.create(
            stream,
            payload,
            origin,
            raw_url=raw_url,
            source=source,
            title=title,
            badge=badge,
            parent_session_id=parent_session_id,
            round_index=round_index,
            case_index=case_index,
            case_label=case_label,
            cooldown_ms=cooldown_ms,
            total_rounds=total_rounds,
        )

    async def _flush(self, stream: ActiveStream, *, final: bool = False) -> None:
        """委托事务写入；非持久化探针跳过写库，final=True 在无新事件时也提交终态。"""
        if stream.id in self._ephemeral_ids:
            stream.pending.clear()
            return
        await self.repository.flush(stream, final=final)


async def _cancel_after(stream: ActiveStream, seconds: float) -> None:
    """在总时长到达时取消读循环，实现时间上限。

    实现：先 ``sleep`` 再判断是否仍在跑；设置 ``stop_reason`` 后取消任务，
    使 ``_run`` 的取消分支能区分“超时”和“用户停止”。
    """
    try:
        await asyncio.sleep(seconds)
    except asyncio.CancelledError:
        return
    if stream.task is not None and not stream.task.done():
        stream.stop_reason = "deadline_exceeded"
        stream.task.cancel()


def _canonical_stream_url(parsed) -> str:
    """Normalize an authorized HTTP/WS address into its WebSocket transport URL."""
    from api_agent.infrastructure.targets import format_host_literal

    literal = format_host_literal(parsed.hostname or "")
    netloc = literal + (f":{parsed.port}" if parsed.port is not None else "")
    scheme = parsed.scheme.lower()
    scheme = {"http": "ws", "https": "wss"}.get(scheme, scheme)
    return f"{scheme}://{netloc}{parsed.path or '/'}" + (f"?{parsed.query}" if parsed.query else "")


__all__ = [
    "StreamEvent",
    "ActiveStream",
    "StreamManager",
    "StreamStart",
    "serialize_event",
    "serialize_stream",
]

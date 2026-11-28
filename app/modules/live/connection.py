"""One client socket (B08 plan §3.2, §3.6): its send queue and sender task, the receive loop, close codes.

- **Sending**: the hub only ever appends ready text to a socket's bounded queue (one serialization per
  message per drop, shared by every socket); the socket's own task writes it out, so a slow client delays
  nobody else. A full queue (`GATEWAY_SEND_QUEUE_MAX`: the client reads too slowly) closes it with 1013.
- **Receiving**: frames over 4,096 bytes → 1009; more than `GATEWAY_CLIENT_MSG_LIMIT` messages per
  `GATEWAY_CLIENT_MSG_WINDOW_S` → 1008; anything that isn't a client message is ignored (B01). `ping` → `pong`
  in order with the socket's other messages; `sub` runs as its own task (a snapshot read never holds up
  pings); `unsub` at once.
- **Connecting**: the one-time ticket (`?ticket=`) is redeemed first (none, or not valid → 4401; Redis
  failing → 1013), then the hub admits the socket (its caps, the session check, the user's channel).
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import time
import uuid
from collections import deque
from typing import TYPE_CHECKING, Final, Protocol

from starlette.websockets import WebSocket

from app.modules.live.messages import (
    CLOSE_POLICY,
    CLOSE_TICKET,
    CLOSE_TOO_BIG,
    CLOSE_TRY_AGAIN,
    MAX_MESSAGE_BYTES,
    Ping,
    Sub,
    Unsub,
    parse_client,
)
from app.modules.live.tickets import TicketClaims, TicketStore
from app.shared.config import Settings
from app.shared.logging import get_logger

if TYPE_CHECKING:
    from app.modules.live.hub import Hub, Subscription

log = get_logger(__name__)

CLOSE_WAIT_S: Final = 2.0  # how long a closing socket's task may take to send its close frame
_ids = itertools.count(1)


class Transport(Protocol):
    async def send_text(self, data: str) -> None: ...

    async def close(self, code: int) -> None: ...


class WebSocketTransport:
    def __init__(self, ws: WebSocket) -> None:
        self._ws = ws

    async def send_text(self, data: str) -> None:
        await self._ws.send_text(data)

    async def close(self, code: int) -> None:
        await self._ws.close(code=code)


class Conn:
    """One admitted socket as the hub sees it."""

    def __init__(self, transport: Transport, claims: TicketClaims, *, queue_max: int) -> None:
        self.id = next(_ids)
        self.user_id: uuid.UUID = claims.user_id  # every ticket has a session (B21a)
        self.session_id: uuid.UUID = claims.session_id
        self.subs: dict[uuid.UUID, Subscription] = {}
        self.pending: set[uuid.UUID] = (
            set()
        )  # drops whose first `sub` is on its way (it counts toward the cap)
        self.not_found = 0  # `error NOT_FOUND` answers so far (a budget: B08 security review)
        self.last_you: dict[uuid.UUID, int] = {}  # per drop: the seq of the last `you` sent
        self.user_channel_held = False
        self.closing = False
        self.close_code: int | None = None
        self._transport = transport
        self._queue: deque[str] = deque()
        self._queue_max = queue_max
        self._wake = asyncio.Event()

    @property
    def queued(self) -> int:
        return len(self._queue)

    def is_open(self) -> bool:
        """Not closing. A call, not an attribute read: it can change across any `await`."""
        return not self.closing

    def send(self, text: str) -> None:
        if self.closing:
            return
        if len(self._queue) >= self._queue_max:
            log.info("live_slow_client_closed", conn_id=self.id)
            self.close(CLOSE_TRY_AGAIN)
            return
        self._queue.append(text)
        self._wake.set()

    def close(self, code: int) -> None:
        """Close with `code` as soon as possible; whatever is still queued is dropped."""
        if self.closing:
            return
        self.closing = True
        self.close_code = code
        self._queue.clear()
        self._wake.set()

    async def run_sender(self) -> None:
        try:
            while not self.closing:
                if not self._queue:
                    self._wake.clear()
                    await self._wake.wait()
                    continue
                await self._transport.send_text(self._queue.popleft())
        except Exception:  # the client is gone: the receive loop ends too
            self.closing = True
            return
        if self.close_code is not None:
            with contextlib.suppress(Exception):
                await self._transport.close(self.close_code)


class MessageBudget:
    """At most `limit` client messages per `window_s` (a fixed window that starts at the first message)."""

    def __init__(self, limit: int, window_s: float) -> None:
        self._limit = limit
        self._window_s = window_s
        self._start = 0.0
        self._count = 0

    def take(self, now: float) -> bool:
        if now - self._start >= self._window_s:
            self._start, self._count = now, 0
        self._count += 1
        return self._count <= self._limit


def _log_failure(task: asyncio.Task[None]) -> None:
    """A `sub` task's exception is retrieved (never "exception was never retrieved") and logged by type."""
    if not task.cancelled() and (exc := task.exception()) is not None:
        log.error("live_sub_failed", error=type(exc).__name__)


async def serve(ws: WebSocket, hub: Hub, tickets: TicketStore, settings: Settings) -> None:
    """The `/v1/live` handler: redeem the ticket, admit, then read client messages until the socket closes."""
    await ws.accept()
    ticket = ws.query_params.get("ticket")
    try:
        claims = None if ticket is None else await tickets.redeem(ticket)
    except Exception as exc:  # Redis down or slow
        log.warning("live_ticket_redeem_failed", error=type(exc).__name__)
        await ws.close(code=CLOSE_TRY_AGAIN)
        return
    if claims is None:
        await ws.close(code=CLOSE_TICKET)
        return
    conn = Conn(WebSocketTransport(ws), claims, queue_max=settings.gateway_send_queue_max)
    refused = await hub.admit(conn)
    if refused is not None:
        await ws.close(code=refused)
        return
    sender = asyncio.create_task(conn.run_sender(), name=f"live-send-{conn.id}")
    tasks: set[asyncio.Task[None]] = set()
    budget = MessageBudget(settings.gateway_client_msg_limit, settings.gateway_client_msg_window_s)
    try:
        while not conn.closing:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                break
            text, data = message.get("text"), message.get("bytes")
            size = len(text.encode("utf-8")) if text is not None else len(data or b"")
            if size > MAX_MESSAGE_BYTES:
                conn.close(CLOSE_TOO_BIG)
                break
            if not budget.take(time.monotonic()):
                conn.close(CLOSE_POLICY)
                break
            parsed = None if text is None else parse_client(text)
            if isinstance(parsed, Ping):
                hub.pong(conn, parsed.t0)
            elif isinstance(parsed, Sub):
                task = asyncio.create_task(hub.sub(conn, parsed.drop_id))
                tasks.add(task)
                task.add_done_callback(tasks.discard)
                task.add_done_callback(_log_failure)
            elif isinstance(parsed, Unsub):
                hub.unsub(conn, parsed.drop_id)
    except Exception as exc:  # a receive on a socket the client already dropped
        log.debug("live_receive_ended", error=type(exc).__name__)
    finally:
        hub.release(conn)
        for task in tasks:
            task.cancel()
        if conn.closing and conn.close_code is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(sender, timeout=CLOSE_WAIT_S)
        sender.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await sender

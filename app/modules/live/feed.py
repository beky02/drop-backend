"""The gateway's event feed: one Redis pub/sub connection per process (B08 plan §3.3, §3.5, D12; ADR-014).

- `subscribe(channel)` returns once Redis has **confirmed** the subscription. On one connection a message for
  a channel can't arrive before that confirmation, so once it returns the hub knows every later message on the
  channel reaches it, and only then reads a snapshot.
- Pub/sub delivers at most once: a broken connection loses what was published meanwhile. So a connection that
  fails is never reused or silently resubscribed (redis-py's own reconnect would hide the loss): the feed
  reports `on_down`, connects again with backoff, subscribes every channel it had, waits for the
  confirmations, then reports `on_up`. The hub resyncs every socket after that.
- A connection that hangs (a half-open TCP connection) is found by pings: one goes out when nothing arrived
  for `ping_every_s`; no answer within `dead_after_s` → down.
- The handler's callbacks run on the reader task and must not block.

Nothing here publishes: the relay (engine process) is the only publisher (CLAUDE.md rule 6).
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from typing import Any, Final, Protocol

from redis.asyncio import Redis
from redis.asyncio.client import PubSub
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff

from app.shared.errors import safe_error_fields
from app.shared.logging import get_logger

log = get_logger(__name__)

PING_TOKEN: Final = b"drop-live-feed"


class FeedDownError(Exception):
    """The feed is down (or a subscription wasn't confirmed in time): the caller answers 1013."""


class FeedHandler(Protocol):
    def on_message(self, channel: str, data: bytes) -> None: ...

    def on_down(self) -> None: ...

    def on_up(self) -> None: ...


class Feed(Protocol):
    @property
    def up(self) -> bool: ...

    def start(self, handler: FeedHandler) -> None: ...

    async def stop(self) -> None: ...

    async def subscribe(self, channel: str) -> None: ...

    async def unsubscribe(self, channel: str) -> None: ...


def _retrieve(task: asyncio.Future[Any]) -> None:
    """Done callback: read a failed future's exception so asyncio never reports it as unretrieved."""
    if not task.cancelled():
        task.exception()


class RedisFeed:
    def __init__(
        self,
        url: str,
        *,
        timeout_s: float = 2.0,
        ping_every_s: float = 1.0,
        dead_after_s: float = 3.0,
        backoff_s: tuple[float, float] = (0.1, 1.0),
        client_factory: Callable[[], Redis] | None = None,
    ) -> None:
        self._url = url
        self._timeout_s = timeout_s
        self._ping_every_s = ping_every_s
        self._dead_after_s = dead_after_s
        self._backoff = backoff_s
        self._factory = client_factory or self._default_client
        self._handler: FeedHandler | None = None
        self._wanted: set[str] = set()
        self._requested: set[str] = set()  # SUBSCRIBE sent, confirmation not seen yet
        self._confirmed: set[str] = set()
        self._waiters: dict[str, asyncio.Future[None]] = {}
        self._pubsub: PubSub | None = None
        self._up = False
        self._stopping = False
        self._task: asyncio.Task[None] | None = None
        self._up_event = asyncio.Event()

    def _default_client(self) -> Redis:
        # No retries: a failed connection is the feed's to replace, never redis-py's to resubscribe silently.
        client: Redis = Redis.from_url(
            self._url,
            socket_connect_timeout=self._timeout_s,
            socket_timeout=self._timeout_s,
            socket_keepalive=True,
            retry=Retry(NoBackoff(), 0),
        )
        return client

    @property
    def up(self) -> bool:
        return self._up

    def start(self, handler: FeedHandler) -> None:
        self._handler = handler
        self._task = asyncio.create_task(self._run(), name="live-feed")

    async def wait_up(self, timeout_s: float) -> bool:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._up_event.wait(), timeout=timeout_s)
        return self._up

    async def stop(self) -> None:
        self._stopping = True
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    # ------------------------------------------------------------------ subscriptions
    async def subscribe(self, channel: str) -> None:
        self._wanted.add(channel)
        if channel in self._confirmed:
            return
        pubsub = self._pubsub
        if not self._up or pubsub is None:
            raise FeedDownError("the feed is down")
        waiter = self._waiters.get(channel)
        if waiter is None:
            waiter = asyncio.get_running_loop().create_future()
            waiter.add_done_callback(_retrieve)
            self._waiters[channel] = waiter
        if channel not in self._requested:
            self._requested.add(channel)
            try:
                await pubsub.subscribe(channel)
            except Exception as exc:
                self._requested.discard(channel)
                raise FeedDownError("SUBSCRIBE failed") from exc
        try:
            await asyncio.wait_for(asyncio.shield(waiter), timeout=self._timeout_s)
        except TimeoutError:
            raise FeedDownError("the subscription wasn't confirmed in time") from None

    async def unsubscribe(self, channel: str) -> None:
        self._wanted.discard(channel)
        self._confirmed.discard(channel)
        self._requested.discard(channel)
        pubsub = self._pubsub
        if self._up and pubsub is not None:
            with contextlib.suppress(Exception):  # a broken connection drops every subscription anyway
                await pubsub.unsubscribe(channel)

    # ------------------------------------------------------------------ the reader
    async def _run(self) -> None:
        delay = self._backoff[0]
        while not self._stopping:
            client: Redis | None = None
            pubsub: PubSub | None = None
            try:
                client = self._factory()
                pubsub = client.pubsub()
                early = await asyncio.wait_for(self._open(pubsub), timeout=self._timeout_s)
                self._pubsub = pubsub
                self._up = True
                self._up_event.set()
                delay = self._backoff[0]
                log.info("live_feed_up", channels=len(self._confirmed))
                self._handler_call("on_up")
                for message in early:
                    self._dispatch(message)
                    await asyncio.sleep(0)  # see `_read`
                await self._read(pubsub)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # any failure: this connection is done
                log.warning("live_feed_error", **safe_error_fields(exc))
            finally:
                was_up = self._up
                self._up = False
                self._up_event.clear()
                self._pubsub = None
                self._fail_waiters()
                if pubsub is not None:
                    with contextlib.suppress(Exception):
                        await pubsub.aclose()  # type: ignore[no-untyped-call]
                if client is not None:
                    with contextlib.suppress(Exception):
                        await client.aclose()
                if was_up and not self._stopping:
                    log.warning("live_feed_down")
                    self._handler_call("on_down")
            if not self._stopping:
                await asyncio.sleep(delay)
                delay = min(delay * 2, self._backoff[1])

    async def _open(self, pubsub: PubSub) -> list[dict[str, Any]]:
        """Connect and subscribe every wanted channel; return the data messages read before the last
        confirmation (delivered right after `on_up`)."""
        await pubsub.connect()  # type: ignore[no-untyped-call]
        wanted = set(self._wanted)
        if not wanted:
            return []
        self._requested = set(wanted)
        await pubsub.subscribe(*sorted(wanted))
        early: list[dict[str, Any]] = []
        while not (self._wanted & wanted) <= self._confirmed:
            message = await pubsub.get_message(timeout=self._timeout_s)
            if message is None:
                raise FeedDownError("subscriptions weren't confirmed")
            if message["type"] == "message":
                early.append(message)
            else:
                self._dispatch(message)
        gone = wanted - self._wanted  # unsubscribed while this connection was opening
        if gone:
            await pubsub.unsubscribe(*sorted(gone))
        return early

    async def _read(self, pubsub: PubSub) -> None:
        loop = asyncio.get_running_loop()
        last_rx = loop.time()
        ping_sent: float | None = None
        while not self._stopping:
            message = await pubsub.get_message(timeout=min(self._ping_every_s, 0.5))
            now = loop.time()
            if message is None:
                if ping_sent is not None and now - ping_sent > self._dead_after_s:
                    raise FeedDownError("no answer to a ping")
                if ping_sent is None and now - last_rx >= self._ping_every_s:
                    await pubsub.ping(PING_TOKEN)
                    ping_sent = now
                continue
            last_rx, ping_sent = now, None
            self._dispatch(message)
            # Yield after every message. Messages already buffered come out of `get_message` without
            # yielding, so a burst would fill every socket's queue before any socket's sender ran, and the hub
            # would close healthy clients as slow. With a yield, only a client that reads slowly fills up.
            await asyncio.sleep(0)

    def _dispatch(self, message: dict[str, Any]) -> None:
        kind = message.get("type")
        channel = message.get("channel")
        name = channel.decode() if isinstance(channel, bytes) else str(channel)
        if kind == "message":
            data = message.get("data")
            if isinstance(data, bytes) and name in self._wanted:
                self._handler_call("on_message", name, data)
        elif kind == "subscribe":
            self._requested.discard(name)
            if name in self._wanted:
                self._confirmed.add(name)
            waiter = self._waiters.pop(name, None)
            if waiter is not None and not waiter.done():
                waiter.set_result(None)

    def _fail_waiters(self) -> None:
        for waiter in self._waiters.values():
            if not waiter.done():
                waiter.set_exception(FeedDownError("the feed went down"))
        self._waiters.clear()
        self._requested.clear()
        self._confirmed.clear()

    def _handler_call(self, name: str, *args: Any) -> None:
        if self._handler is None:
            return
        try:
            getattr(self._handler, name)(*args)
        except Exception as exc:  # a handler bug must never take the feed down with it
            log.error("live_feed_handler_failed", callback=name, **safe_error_fields(exc))

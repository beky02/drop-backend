"""`live.feed.RedisFeed` with a fake redis-py pub/sub (B08 concurrency review, HIGH).

A connection that dropped, or whose write failed, is never used again: the hub hears `on_down`, a new
connection is opened and every channel subscribed on it, then `on_up`; nothing goes through redis-py's silent
reconnect. Also the SUBSCRIBE counting: a `subscribe` after an `unsubscribe` with a SUBSCRIBE still in flight
waits for its own confirmation.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.modules.live.feed import FeedDownError, RedisFeed


class FakeConnection:
    def __init__(self) -> None:
        self.is_connected = True
        self.deregistered: list[Any] = []

    def deregister_connect_callback(self, callback: Any) -> None:
        self.deregistered.append(callback)


class FakePubSub:
    def __init__(self, hold_confirmations: bool = False) -> None:
        self.connection: FakeConnection | None = None
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.sent: list[tuple[str, tuple[str, ...]]] = []
        self.fail_writes = False
        self.hold = hold_confirmations
        self.held: list[dict[str, Any]] = []
        self.closed = False

    def on_connect(self, _: Any) -> None:  # redis-py's resubscribe callback (must be deregistered)
        raise AssertionError("redis-py's silent resubscribe must never run")

    async def connect(self) -> None:
        self.connection = FakeConnection()

    async def subscribe(self, *channels: str) -> None:
        if self.fail_writes:
            raise ConnectionError("broken pipe")
        self.sent.append(("SUBSCRIBE", channels))
        for ch in channels:
            confirmation = {"type": "subscribe", "channel": ch.encode(), "data": 1}
            if self.hold:
                self.held.append(confirmation)
            else:
                self.queue.put_nowait(confirmation)

    async def unsubscribe(self, *channels: str) -> None:
        if self.fail_writes:
            raise ConnectionError("broken pipe")
        self.sent.append(("UNSUBSCRIBE", channels))

    def release(self) -> None:
        for confirmation in self.held:
            self.queue.put_nowait(confirmation)
        self.held.clear()

    async def ping(self, _: bytes) -> None:
        self.queue.put_nowait({"type": "pong", "channel": None, "data": b""})

    async def get_message(self, timeout: float) -> dict[str, Any] | None:  # noqa: ASYNC109 (redis-py API)
        try:
            return await asyncio.wait_for(self.queue.get(), timeout=timeout)
        except TimeoutError:
            return None

    def publish(self, channel: str, data: bytes) -> None:
        self.queue.put_nowait({"type": "message", "channel": channel.encode(), "data": data})

    async def aclose(self) -> None:
        self.closed = True


class FakeRedis:
    def __init__(self, pubsub: FakePubSub) -> None:
        self._pubsub = pubsub

    def pubsub(self) -> FakePubSub:
        return self._pubsub

    async def aclose(self) -> None:
        return None


class Handler:
    def __init__(self) -> None:
        self.events: list[str] = []
        self.messages: list[tuple[str, bytes]] = []

    def on_message(self, channel: str, data: bytes) -> None:
        self.messages.append((channel, data))

    def on_down(self) -> None:
        self.events.append("down")

    def on_up(self) -> None:
        self.events.append("up")


class Rig:
    def __init__(self) -> None:
        self.connections: list[FakePubSub] = []
        self.next_hold = False
        self.handler = Handler()
        self.feed = RedisFeed(
            "redis://fake", timeout_s=1.0, ping_every_s=0.05, dead_after_s=0.2, backoff_s=(0.01, 0.02),
            client_factory=self._factory,
        )  # fmt: skip

    def _factory(self) -> Any:
        pubsub = FakePubSub(hold_confirmations=self.next_hold)
        self.connections.append(pubsub)
        return FakeRedis(pubsub)

    @property
    def current(self) -> FakePubSub:
        return self.connections[-1]


async def _until(predicate: Any, within: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + within
    while not predicate():
        assert loop.time() < deadline, "timed out"
        await asyncio.sleep(0.01)


@pytest.fixture
async def rig() -> Any:
    r = Rig()
    r.feed.start(r.handler)
    assert await r.feed.wait_up(2.0)
    yield r
    await r.feed.stop()


async def test_messages_flow_on_a_confirmed_subscription(rig: Rig) -> None:
    await rig.feed.subscribe("drop:1")
    rig.current.publish("drop:1", b"{}")
    rig.current.publish("drop:9", b"{}")  # not subscribed: never reaches the hub
    await _until(lambda: len(rig.handler.messages) == 1)
    assert rig.handler.messages == [("drop:1", b"{}")]
    assert rig.current.connection is not None
    assert rig.current.connection.deregistered == [rig.current.on_connect]  # no silent resubscribe


async def test_a_dropped_connection_is_never_reused(rig: Rig) -> None:
    await rig.feed.subscribe("drop:1")
    first = rig.current
    assert first.connection is not None
    first.connection.is_connected = False  # redis-py would reconnect on the next read: we must not let it
    await _until(lambda: rig.handler.events == ["up", "down", "up"])
    assert len(rig.connections) == 2 and first.closed
    assert ("SUBSCRIBE", ("drop:1",)) in rig.current.sent  # re-subscribed on the new connection
    with pytest.raises(FeedDownError):
        rig.feed._check(first)  # type: ignore[arg-type]  # the old connection stays refused


async def test_a_failed_write_tears_the_connection_down(rig: Rig) -> None:
    await rig.feed.subscribe("drop:1")
    rig.current.fail_writes = True
    with pytest.raises(FeedDownError, match="SUBSCRIBE failed"):
        await rig.feed.subscribe("drop:2")
    await _until(lambda: rig.handler.events == ["up", "down", "up"])
    channels = [c for kind, chs in rig.current.sent if kind == "SUBSCRIBE" for c in chs]
    assert set(channels) == {"drop:1", "drop:2"}  # every wanted channel, on the new connection


async def test_a_failed_unsubscribe_tears_the_connection_down(rig: Rig) -> None:
    await rig.feed.subscribe("drop:1")
    await rig.feed.subscribe("drop:2")
    rig.current.fail_writes = True
    await rig.feed.unsubscribe("drop:2")  # never raises: a dropped connection drops every subscription
    await _until(lambda: rig.handler.events == ["up", "down", "up"])
    assert [c for kind, chs in rig.current.sent if kind == "SUBSCRIBE" for c in chs] == ["drop:1"]


async def test_a_resubscribe_waits_for_its_own_confirmation(rig: Rig) -> None:
    """SUBSCRIBE (in flight) → UNSUBSCRIBE → SUBSCRIBE: the first answer must not confirm the second
    `subscribe`; Redis runs them in order, so only the last answer means "subscribed"."""
    rig.current.hold = True
    first = asyncio.create_task(rig.feed.subscribe("drop:1"))
    await asyncio.sleep(0.01)
    first.cancel()
    await rig.feed.unsubscribe("drop:1")
    second = asyncio.create_task(rig.feed.subscribe("drop:1"))
    await asyncio.sleep(0.01)
    assert rig.current.sent == [
        ("SUBSCRIBE", ("drop:1",)),
        ("UNSUBSCRIBE", ("drop:1",)),
        ("SUBSCRIBE", ("drop:1",)),
    ]
    held = list(rig.current.held)
    rig.current.held.clear()
    rig.current.queue.put_nowait(held[0])  # the first SUBSCRIBE's answer
    await asyncio.sleep(0.05)
    assert not second.done()
    rig.current.queue.put_nowait(held[1])  # ours
    await asyncio.wait_for(second, timeout=1)


async def test_no_answer_to_a_ping_is_a_dead_connection(rig: Rig) -> None:
    async def no_pong(_: bytes) -> None:
        return None

    rig.current.ping = no_pong  # type: ignore[method-assign]
    await _until(lambda: rig.handler.events[:2] == ["up", "down"])

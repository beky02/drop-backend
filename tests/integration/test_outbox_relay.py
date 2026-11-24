"""B07 `modules/outbox` relay (TDD §5.4, ADR-006): committed rows → Redis channels in id order, at least once,
and a Redis outage never delays a close.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections import Counter
from datetime import timedelta
from typing import Any

import pytest
import structlog
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import to_ms
from app.modules.outbox.interface import RedisPublisher, channel_for, relay_once, run_relay
from app.shared.db import tx
from app.shared.outbox import DROPS_TOPIC, drop_topic, enqueue, user_topic
from tests._bidders import live_drop
from tests._db import DbUrls
from tests._engine import running_engine, wait_until

pytestmark = pytest.mark.slow


class FakePublisher:
    """Records what it published; fails while `down`, or after `fail_after` messages."""

    def __init__(self, *, delay_s: float = 0.0, fail_after: int | None = None) -> None:
        self.sent: list[tuple[str, str]] = []
        self.down = False
        self.delay_s = delay_s
        self.fail_after = fail_after

    async def publish(self, channel: str, message: str) -> None:
        if self.down or (self.fail_after is not None and len(self.sent) >= self.fail_after):
            raise ConnectionError("redis is down")
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        self.sent.append((channel, message))


async def _enqueue(engine: AsyncEngine, *events: tuple[str, dict[str, Any]]) -> list[int]:
    async with tx(engine) as conn:
        return [await enqueue(conn, topic, payload) for topic, payload in events]


async def _unpublished(engine: AsyncEngine) -> int:
    async with engine.connect() as conn:
        return int(
            (await conn.execute(text("SELECT count(*) FROM outbox WHERE published_at IS NULL"))).scalar_one()
        )


def test_channels() -> None:
    d, u = uuid.uuid4(), uuid.uuid4()
    assert channel_for(drop_topic(d)) == f"drop:{d}"
    assert channel_for(user_topic(u)) == f"user:{u}"
    assert channel_for(DROPS_TOPIC) == "drops"
    for bad in ("drop.", "user.", "nope", "dropsx"):
        with pytest.raises(ValueError, match="unknown outbox topic"):
            channel_for(bad)


async def test_relay_publishes_in_id_order_to_channels(app_engine: AsyncEngine, redis_url: str) -> None:
    drop, user = uuid.uuid4(), uuid.uuid4()
    events: list[tuple[str, dict[str, Any]]] = [
        (drop_topic(drop), {"type": "started", "dropId": str(drop), "seq": 0}),
        (user_topic(user), {"type": "you", "dropId": str(drop), "seq": 0, "balanceSantim": 500}),
        (DROPS_TOPIC, {"type": "drop.closed", "dropId": str(drop), "status": "NO_WINNER"}),
        (drop_topic(drop), {"type": "closed", "dropId": str(drop), "seq": 0, "winnerHandle": None}),
    ]
    redis = Redis.from_url(redis_url)
    pubsub = redis.pubsub()
    await pubsub.subscribe(f"drop:{drop}", f"user:{user}", "drops")
    for _ in range(3):
        await pubsub.get_message(timeout=1)  # the subscribe confirmations
    ids = await _enqueue(app_engine, *events)
    result = await relay_once(app_engine, RedisPublisher(redis, 1.0), batch=500)
    assert (result.claimed, result.published, result.failed) == (4, 4, False)
    received: list[tuple[str, Any]] = []
    while len(received) < 4:
        message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=2)
        assert message is not None, received
        received.append((message["channel"].decode(), json.loads(message["data"])))
    assert received == [(channel_for(t), p) for t, p in events]  # in id order, payload unchanged
    async with app_engine.connect() as conn:
        stamped = (
            await conn.execute(
                text("SELECT count(*) FROM outbox WHERE id = ANY(:ids) AND published_at >= created_at"),
                {"ids": ids},
            )
        ).scalar_one()
    assert stamped == 4
    await pubsub.aclose()
    await redis.aclose()


async def test_two_relays_skip_locked_publish_once(app_engine: AsyncEngine) -> None:
    ids = await _enqueue(
        app_engine,
        *[(DROPS_TOPIC, {"type": "drop.published", "dropId": str(uuid.uuid4())}) for _ in range(60)],
    )
    a, b = FakePublisher(delay_s=0.005), FakePublisher(delay_s=0.005)
    while await _unpublished(app_engine):
        await asyncio.gather(relay_once(app_engine, a, batch=10), relay_once(app_engine, b, batch=10))
    sent = Counter(m for _, m in a.sent + b.sent)
    assert len(sent) == len(ids) and set(sent.values()) == {1}  # each row by one relay, once
    assert a.sent and b.sent  # both took rows (SKIP LOCKED, not waiting)


async def test_failed_publish_marks_the_prefix_and_keeps_the_rest(app_engine: AsyncEngine) -> None:
    await _enqueue(app_engine, *[(DROPS_TOPIC, {"type": "drop.published", "n": i}) for i in range(5)])
    publisher = FakePublisher(fail_after=2)
    result = await relay_once(app_engine, publisher, batch=500)
    assert (result.published, result.failed) == (2, True)
    assert await _unpublished(app_engine) == 3
    publisher.fail_after = None
    assert (await relay_once(app_engine, publisher, batch=500)).published == 3
    assert [json.loads(m)["n"] for _, m in publisher.sent] == [0, 1, 2, 3, 4]  # order kept across the retry


async def test_redis_down_rows_wait_then_catch_up(app_engine: AsyncEngine) -> None:
    await _enqueue(app_engine, *[(DROPS_TOPIC, {"type": "drop.published", "n": i}) for i in range(3)])
    publisher = FakePublisher()
    publisher.down = True
    stop = asyncio.Event()
    with structlog.testing.capture_logs() as logs:
        task = asyncio.create_task(
            run_relay(app_engine, publisher, stop, batch=500, idle_s=0.01, retry_s=0.05)
        )
        await asyncio.sleep(0.4)  # several retries while down
        assert await _unpublished(app_engine) == 3
        publisher.down = False
        await wait_until(lambda: _none_left(app_engine), within=5, what="the relay to catch up")
        stop.set()
        await asyncio.wait_for(task, timeout=5)
    events = [e["event"] for e in logs]
    assert events.count("relay_redis_unavailable") == 1 and "relay_redis_back" in events  # one warning
    (down,) = [e for e in logs if e["event"] == "relay_redis_unavailable"]
    assert down["exc_type"] == "ConnectionError"  # an outage, told apart from an auth or ACL error
    assert "redis is down" not in str(down)  # the type, never the message (rule 11)
    assert all(
        "payload" not in e and "message" not in e for e in logs
    )  # rule 11: nothing of the events logged


async def _none_left(engine: AsyncEngine) -> bool:
    return await _unpublished(engine) == 0


async def test_unknown_topic_is_dropped_not_stuck(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        await conn.execute(
            text("INSERT INTO outbox (topic, payload) VALUES ('nonsense', '{\"type\": \"x\"}')")
        )
    await _enqueue(app_engine, (DROPS_TOPIC, {"type": "drop.published"}))
    publisher = FakePublisher()
    with structlog.testing.capture_logs() as logs:
        result = await relay_once(app_engine, publisher, batch=500)
    assert result.published == 2 and len(publisher.sent) == 1  # marked, not published; the next one went out
    assert [e["event"] for e in logs] == ["relay_unknown_topic"]


async def test_redis_down_never_delays_closes(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    """TDD §1.3: clock-critical work never needs Redis. With the relay failing, drops still close on time."""
    publisher = FakePublisher()
    publisher.down = True
    async with running_engine(clean_db, publisher=publisher) as eng:

        async def ticking() -> bool:
            return eng.leader.ticks > 0

        # B13a (review L-d): the drops come once the engine ticks, so its boot isn't inside their 1 s lag
        await wait_until(ticking, within=10, what="the engine's first tick")
        drops = [await live_drop(app_engine, deadline_in=timedelta(seconds=1 + i * 0.2)) for i in range(5)]

        async def closed() -> bool:
            async with app_engine.connect() as conn:
                n = (
                    await conn.execute(
                        text("SELECT count(*) FROM drops WHERE id = ANY(:d) AND status = 'NO_WINNER'"),
                        {"d": drops},
                    )
                ).scalar_one()
            return int(n) == len(drops)

        await wait_until(closed, within=10, what="the closes")
    async with app_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT o.created_at, d.deadline_at FROM outbox o JOIN drops d ON o.topic = 'drop.' || d.id "
                "WHERE d.id = ANY(:d) AND o.payload->>'type' = 'closed'"
            ),
            {"d": drops},
        )
        lags = [to_ms(r.created_at) - to_ms(r.deadline_at) for r in rows]
        unpublished = (
            await conn.execute(text("SELECT count(*) FROM outbox WHERE published_at IS NULL"))
        ).scalar_one()
    print(f"\nB13a: close lags after the deadline (ms) {sorted(lags)}")  # noqa: T201
    assert len(lags) == 5 and max(lags) < 1000, lags
    assert unpublished >= 5  # the events wait for Redis; the closes didn't

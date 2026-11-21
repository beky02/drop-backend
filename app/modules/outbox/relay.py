"""Outbox relay (TDD §5.4, ADR-006; B07): committed `outbox` rows → Redis pub/sub, in id order, at
least once.

    BEGIN;
    SELECT id, topic, payload FROM outbox WHERE published_at IS NULL
      ORDER BY id LIMIT 500 FOR UPDATE SKIP LOCKED;
    PUBLISH <channel> <payload> …   (stops at the first failure, or when the time budget is spent)
    UPDATE outbox SET published_at = clock_timestamp() WHERE id = ANY(<the ones published>);
    COMMIT;

- Topics → channels: `drop.<id>` → `drop:<id>` (public live events), `user.<id>` → `user:<id>`
  (private `you`), `drops` → `drops` (workers). The message is the stored payload unchanged; the
  gateway (B08) adds `serverTime`.
- The transaction holds only outbox row locks (never a drop, wallet or registration row), so
  publishing inside it blocks nobody: new events are plain inserts. `SKIP LOCKED` lets a second relay
  (two engines for a moment) take other rows instead of waiting, so each row is published by one relay.
- At least once: a relay that dies after PUBLISH and before COMMIT leaves its rows unpublished, and
  they go out again. Clients dedupe on `seq` (WS schema). A failed publish marks the prefix that went
  out and stops.
- Redis down: rows wait and the relay retries; one warning per outage, without payloads (rule 11). It
  runs as its own task in the engine process, so it never delays a close (TDD §1.3: clock-critical
  work never needs Redis).
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from dataclasses import dataclass
from typing import Final, Protocol

from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.shared.db import tx
from app.shared.errors import safe_error_fields
from app.shared.logging import get_logger
from app.shared.outbox import DROPS_TOPIC

log = get_logger(__name__)

_CLAIM: Final = text(
    "SELECT id, topic, payload::text AS payload FROM outbox WHERE published_at IS NULL "
    "ORDER BY id LIMIT :n FOR UPDATE SKIP LOCKED"
)
_MARK: Final = text("UPDATE outbox SET published_at = clock_timestamp() WHERE id = ANY(:ids)")
BATCH_BUDGET_S: Final = 2.0  # a slow-but-alive Redis can't keep a batch (and its row locks) open for long


def channel_for(topic: str) -> str:
    """The Redis channel of an outbox topic (`app.shared.outbox` names the topics)."""
    if topic == DROPS_TOPIC:
        return DROPS_TOPIC
    for prefix in ("drop.", "user."):
        if topic.startswith(prefix) and len(topic) > len(prefix):
            return f"{prefix[:-1]}:{topic[len(prefix) :]}"
    raise ValueError("unknown outbox topic")


class Publisher(Protocol):
    async def publish(self, channel: str, message: str) -> None: ...


class RedisPublisher:
    """`PUBLISH` with a timeout (`RELAY_REDIS_TIMEOUT_MS`): a hung Redis is an error, not a stuck relay."""

    def __init__(self, redis: Redis, timeout_s: float) -> None:
        self._redis = redis
        self._timeout_s = timeout_s

    async def publish(self, channel: str, message: str) -> None:
        await asyncio.wait_for(self._redis.publish(channel, message), timeout=self._timeout_s)


@dataclass(frozen=True, slots=True)
class RelayResult:
    claimed: int
    published: int
    failed: bool
    error: Exception | None = None  # the failed publish's error (logged with safe fields only)


async def relay_once(
    engine: AsyncEngine, publisher: Publisher, *, batch: int, budget_s: float = BATCH_BUDGET_S
) -> RelayResult:
    """Publish up to `batch` unpublished rows in id order and mark the ones that went out."""
    published: list[int] = []
    failed = False
    error: Exception | None = None
    started = time.monotonic()
    async with tx(engine) as conn:
        rows = list((await conn.execute(_CLAIM, {"n": batch})).all())
        for row in rows:
            try:
                channel = channel_for(row.topic)
            except ValueError:  # only a row written around `outbox.enqueue` can get here: drop it, loudly
                log.error("relay_unknown_topic", outbox_id=int(row.id))
                published.append(int(row.id))
                continue
            try:
                await publisher.publish(channel, row.payload)
            except Exception as exc:  # any publish failure: keep the rest for the next try
                failed = True
                error = exc
                break
            published.append(int(row.id))
            if time.monotonic() - started > budget_s:
                break
        if published:
            await conn.execute(_MARK, {"ids": published})
    return RelayResult(len(rows), len(published), failed, error)


async def run_relay(
    engine: AsyncEngine,
    publisher: Publisher,
    stop: asyncio.Event,
    *,
    batch: int,
    idle_s: float,
    retry_s: float = 1.0,
) -> None:
    """Relay until `stop`: at once while batches come back full, every `idle_s` when the outbox is empty,
    every `retry_s` while Redis (or the DB) fails. One warning per outage."""
    down = False
    while not stop.is_set():
        try:
            result = await relay_once(engine, publisher, batch=batch)
        except Exception as exc:  # the DB is down or busy: keep trying, never crash the engine
            log.warning("relay_db_error", **safe_error_fields(exc))
            await _wait(stop, retry_s)
            continue
        if result.failed:
            if not down:  # the error type tells an outage from an auth, ACL or TLS problem (one row or all)
                fields = safe_error_fields(result.error) if result.error is not None else {}
                log.warning("relay_redis_unavailable", **fields)
                down = True
            await _wait(stop, retry_s)
            continue
        if down:
            log.info("relay_redis_back")
            down = False
        if result.claimed < batch:
            await _wait(stop, idle_s)


async def _wait(stop: asyncio.Event, seconds: float) -> None:
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(stop.wait(), timeout=seconds)

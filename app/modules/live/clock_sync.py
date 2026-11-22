"""The gateway's estimate of the database clock: `serverTime` on every message (B08 plan §3.4, D8).

Deadlines are database times (ADR-002) and clients sync their countdown to `serverTime` (TDD §6.3), so
`serverTime` follows the database clock, not this host's. Every `GATEWAY_CLOCK_SYNC_S` the gateway times one
`SELECT clock_timestamp()`: offset = the DB time − the midpoint of the local send and receive; the
lowest-round-trip sample of the last 6 wins (NTP's rule; the engine estimates its timers the same way). Until
the first sample the local wall clock stands in. Display only: nothing here decides a deadline.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Final

from app.core.clock import from_ms
from app.core.hashchain import iso_ms
from app.shared.errors import safe_error_fields
from app.shared.logging import get_logger

log = get_logger(__name__)

KEEP_SAMPLES: Final = 6


def wall_ms() -> float:
    return time.time() * 1000


def mono_ms() -> float:
    return time.monotonic() * 1000


class DbClock:
    """DB time = this process's monotonic clock + the best offset, so a wall-clock step on this host can't
    shift `serverTime` (concurrency review). Until the first sample, the wall clock stands in."""

    def __init__(
        self,
        wall: Callable[[], float] = wall_ms,
        mono: Callable[[], float] = mono_ms,
        keep: int = KEEP_SAMPLES,
    ) -> None:
        self._wall = wall
        self._mono = mono
        self._samples: deque[tuple[float, float]] = deque(maxlen=keep)  # (round trip ms, DB − monotonic ms)

    def add_sample(self, sent_ms: float, db_ms: float, received_ms: float) -> None:
        """One timed read of the DB clock, in ms (`sent_ms` and `received_ms` on the monotonic clock)."""
        rtt = received_ms - sent_ms
        if rtt < 0:  # never on a monotonic clock; a bad sample is useless anyway
            return
        self._samples.append((rtt, db_ms - (sent_ms + received_ms) / 2))

    @property
    def offset_ms(self) -> float:
        return min(self._samples)[1] if self._samples else 0.0

    @property
    def rtt_ms(self) -> float | None:
        return min(self._samples)[0] if self._samples else None

    def now_ms(self) -> int:
        if not self._samples:
            return int(self._wall())
        return int(self._mono() + self.offset_ms)

    def server_time(self) -> str:
        return iso_ms(from_ms(self.now_ms()))

    async def sample(self, read_db_ms: Callable[[], Awaitable[int]]) -> None:
        sent = self._mono()
        db = await read_db_ms()
        self.add_sample(sent, db, self._mono())


async def run_clock_sync(
    clock: DbClock, sample: Callable[[DbClock], Awaitable[None]], stop: asyncio.Event, *, every_s: float
) -> None:
    """`sample(clock)` at once, then every `every_s` until `stop` (`LiveSource.sample_clock` times the
    statement only). A failed read keeps the last estimate."""
    while not stop.is_set():
        try:
            await sample(clock)
        except Exception as exc:  # the DB is down or slow: keep the estimate, try again later
            log.warning("live_clock_sync_failed", **safe_error_fields(exc))
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=every_s)

"""The gateway's health (B30): a self-probe of the steps a socket takes, what `/readyz` and `/livez` read,
and the event loop's stalls.

On 2 Dec 2026 the staging gateway accepted sockets and sent nothing until a restart, while `/healthz` (a
constant answer) and `/readyz` (the feed and the socket cap) both said 200: a snapshot read hung on a dead
pooled connection, and every socket subscribing the drop waited on it. The reads are bounded now
(`source.py`); this module makes a gateway that still can't serve a socket visible, and replaceable without a
person.

- **The probe** (`SocketPathProbe.check`): the feed is up; a Redis round trip on the ticket store's pool (the
  redeem path, `TicketStore.ping`); a read through the snapshot path (`LiveSource.probe`: a snapshot permit,
  the pool, a read-only transaction). Each is bounded, and so is the whole check
  (`Settings.gateway_probe_timeout_s`). It runs every `GATEWAY_PROBE_S`, every second while failing (so
  readiness comes back soon), and once before the gateway serves. A check never raises; it records the outcome
  and logs a failure by step only (`safe_error_fields`: never a DSN, a ticket or a message), the first of a
  spell at once and then at most once per 10 s with the count.
- **`/readyz`** (`passing`, for a load balancer's routing): the last check passed and ended recently; a check
  that hangs past its bound is overdue, so not passing.
- **`/livez`** (`stuck`, Render's health check, which restarts after 60 s of failures): no check has passed
  for `GATEWAY_STUCK_AFTER_S` (counted from the start until the first pass). A Redis or Postgres blip shorter
  than that never reads as stuck, so it never restarts the gateway; a gateway that can't serve for that long
  is replaced (about 1.5 min with Render's 60 s).
- **Loop stalls** (`StallMeter`, `run_loop_watch`): a 0.5 s ticker; a wake-up at least 1 s late is a stall;
  at most one `live_loop_stalled` line per 10 s. The client replaces a socket whose pongs stop for 4–6 s, and
  a free Render instance has 0.1 CPU: this measures whether the loop starves (B30 part B).
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Callable
from typing import Any, Final

from app.modules.live.source import LiveSource
from app.modules.live.tickets import TicketStore
from app.shared.errors import safe_error_fields
from app.shared.logging import get_logger

log = get_logger(__name__)

RETRY_S: Final = 1.0  # while failing, check this often (at most `every_s`)
FAILED_LOG_S: Final = 10.0  # `live_probe_failed` at most this often during a spell (the first at once)
WATCH_EVERY_S: Final = 0.5
STALL_MS: Final = 1000.0
REPORT_S: Final = 10.0


class ProbeFailedError(Exception):
    """A step of the probe failed without an error of its own (the feed is down)."""


class SocketPathProbe:
    def __init__(
        self,
        feed_up: Callable[[], bool],
        tickets: TicketStore,
        source: LiveSource,
        *,
        every_s: float,
        timeout_s: float,
        stuck_after_s: float,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._feed_up = feed_up
        self._tickets = tickets
        self._source = source
        self._every_s = every_s
        self._timeout_s = timeout_s
        self._stuck_after_s = stuck_after_s
        self._mono = monotonic
        self._since = monotonic()  # the stuck window counts from here until the first pass
        self._last_ok: float | None = None
        self._last_done: float | None = None  # when the last check ended, passed or not
        self._ok = False
        self._failing_since: float | None = None
        self._failed_logged_at: float | None = None
        self._failures = 0  # failed checks since the last `live_probe_failed` line
        self._stuck_logged = False

    @property
    def passing(self) -> bool:
        """For `/readyz`: the last check passed, and it ended within one interval and one bound."""
        if not self._ok or self._last_done is None:
            return False
        return self._mono() - self._last_done <= self._every_s + self._timeout_s

    @property
    def stuck(self) -> bool:
        """For `/livez`: no check has passed for `stuck_after_s` (from the start until the first one)."""
        return self._mono() - (self._since if self._last_ok is None else self._last_ok) > self._stuck_after_s

    async def check(self) -> bool:
        """One probe of a socket's steps. Never raises (but a cancel); returns whether it passed."""
        step = "feed"
        try:
            async with asyncio.timeout(self._timeout_s):
                if not self._feed_up():
                    raise ProbeFailedError
                step = "tickets"
                await self._tickets.ping()
                step = "database"
                await self._source.probe()
        except Exception as exc:  # TimeoutError too: the step it reached is named
            self._failed(step, exc)
            return False
        self._passed()
        return True

    def _passed(self) -> None:
        now = self._mono()
        if self._failing_since is not None:
            log.info("live_probe_recovered", failed_for_s=round(now - self._failing_since, 1))
        self._ok, self._last_ok, self._last_done = True, now, now
        self._failing_since, self._stuck_logged = None, False
        self._failed_logged_at, self._failures = None, 0

    def _failed(self, step: str, exc: Exception) -> None:
        now = self._mono()
        self._ok, self._last_done = False, now
        if self._failing_since is None:
            self._failing_since = now
        self._failures += 1
        if self._failed_logged_at is None or now - self._failed_logged_at >= FAILED_LOG_S:
            log.warning(
                "live_probe_failed",
                step=step,
                failing_for_s=round(now - self._failing_since, 1),
                failures=self._failures,
                **safe_error_fields(exc),
            )
            self._failed_logged_at, self._failures = now, 0
        self.report_stuck()

    def report_stuck(self) -> bool:
        """`stuck`, and `live_stuck` logged once per stuck spell (after a failed check, or by `/livez` when
        the window passed between checks or during one that hangs)."""
        stuck = self.stuck
        if stuck and not self._stuck_logged:
            self._stuck_logged = True
            ref = self._since if self._last_ok is None else self._last_ok
            log.error(
                "live_stuck", since_pass_s=round(self._mono() - ref, 1), stuck_after_s=self._stuck_after_s
            )
        return stuck

    async def run(self, stop: asyncio.Event) -> None:
        """`check()` every `every_s` (every `RETRY_S` while failing) until `stop`. The lifespan runs the
        first."""
        while not stop.is_set():
            delay = self._every_s if self._ok else min(self._every_s, RETRY_S)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=delay)
            if not stop.is_set():
                await self.check()


class StallMeter:
    """Counts the ticker's late wake-ups (pure: the caller passes the monotonic time of each wake-up)."""

    def __init__(
        self,
        start: float,
        *,
        every_s: float = WATCH_EVERY_S,
        stall_ms: float = STALL_MS,
        report_s: float = REPORT_S,
    ) -> None:
        self._every_s = every_s
        self._stall_ms = stall_ms
        self._report_s = report_s
        self._due = start + every_s
        self._reported = start
        self._stalls = 0
        self._worst_ms = 0.0

    def tick(self, now: float) -> dict[str, Any] | None:
        """One wake-up at `now`; the fields of a `live_loop_stalled` line when one is due, else None."""
        late_ms = (now - self._due) * 1000
        self._due = now + self._every_s
        if late_ms >= self._stall_ms:
            self._stalls += 1
            self._worst_ms = max(self._worst_ms, late_ms)
        if not self._stalls or now - self._reported < self._report_s:
            return None
        report = {
            "stalls": self._stalls,
            "max_ms": int(self._worst_ms),
            "window_s": round(now - self._reported, 1),
        }
        self._reported, self._stalls, self._worst_ms = now, 0, 0.0
        return report


async def run_loop_watch(stop: asyncio.Event, *, monotonic: Callable[[], float] = time.monotonic) -> None:
    """Log the event loop's stalls (`StallMeter`) until `stop`."""
    meter = StallMeter(monotonic())
    while not stop.is_set():
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=WATCH_EVERY_S)
        report = meter.tick(monotonic())
        if report is not None:
            log.warning("live_loop_stalled", **report)

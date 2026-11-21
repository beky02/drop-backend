"""Drop engine process: `python -m app.entrypoints.engine` (TDD §5.3, §5.4; B07, ADR-012).

- **One leader.** A dedicated connection takes `pg_try_advisory_lock(42)`; a standby retries every
  `ENGINE_STANDBY_POLL_S` until it gets it. The lock belongs to the session: it is released when the
  process or that connection dies. Every tick checks the connection; if it is gone the engine steps
  down. Until it notices, another engine may already act: safe, because every action re-checks its
  state under the drop's `FOR UPDATE`.
- **Tick = the sweeper** (every `ENGINE_TICK_S`, first thing after taking the lead: "on boot, sweep
  first"). One read (`lifecycle.due_work`, on the DB clock) lists what is due before the next tick:
  funding gates, starts, closes and `phase.soon`. Due now → run at once; later → a one-shot timer (a
  close at the deadline + `ENGINE_CLOSE_DELAY_MS`, TDD §5.3). DB times become local times through the
  offset measured by that read.
- **Timers come from the DB, not the outbox** (plan D13): deadlines only move later (a bid never
  shortens the clock, a resume adds the pause), so a timer armed from an old deadline can only fire
  early; the close then finds "not due" under the lock and re-arms at the deadline it read. The next
  tick re-reads everything.
- **One action per drop at a time** (they would queue on the row anyway); at most
  `ENGINE_MAX_CONCURRENCY` at once. A lock timeout (55P03) or any error is logged with safe fields and
  retried at a later tick; the leader loop never dies of one drop.
- **The relay** (`modules/outbox`) runs as its own task: a Redis outage delays events, never a close.

Nothing here decides time with this process's clock: timers only say when to ask the database.
"""

from __future__ import annotations

import asyncio
import contextlib
import signal
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Final

from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import to_ms
from app.modules.lifecycle.interface import Action, Outcome, due_work, run_action
from app.modules.outbox.interface import Publisher, RedisPublisher, run_relay
from app.shared.config import Settings, get_settings
from app.shared.db import assert_deployment_env, create_engine
from app.shared.errors import safe_error_fields
from app.shared.logging import configure_logging, get_logger
from app.shared.observability import init_sentry, init_tracing

log = get_logger("engine")

LEADER_LOCK_KEY: Final = 42  # TDD §5.3 `pg_try_advisory_lock(42)` (the audit and grant locks use other keys)
_HORIZON_MARGIN_S: Final = 0.5  # arm timers for what is due before the next tick, plus this
# A "not due yet" answer re-arms at least this far ahead: if this process's estimate of the DB clock runs
# ahead of it, an early timer waits a little instead of spinning on the row until the DB clock catches up.
_REARM_FLOOR_MS: Final = 10


class Leader:
    """The leader's work: ticks, timers and the action tasks (the relay runs next to it)."""

    def __init__(self, engine: AsyncEngine, settings: Settings, engine_id: uuid.UUID) -> None:
        self._engine = engine
        self._settings = settings
        self._engine_id = engine_id
        self._sem = asyncio.Semaphore(settings.engine_max_concurrency)
        self._running: dict[uuid.UUID, asyncio.Task[None]] = {}  # drop → its action task
        self._queued: dict[uuid.UUID, set[Action]] = {}  # actions that came due while one ran for the drop
        self._timers: dict[tuple[Action, uuid.UUID], tuple[int, asyncio.TimerHandle]] = {}
        self._offset_ms = 0.0  # DB clock − this process's clock, measured every tick
        self.ticks = 0
        self.outcomes: list[Outcome] = []  # the latest outcomes (bounded), for tests and logs
        self._stopping = False  # set by `drain`: nothing is armed or launched after it

    # ------------------------------------------------------------------ the tick (the sweeper)
    async def tick(self) -> None:
        horizon = timedelta(seconds=self._settings.engine_tick_s + _HORIZON_MARGIN_S)
        sent = time.time()
        async with self._engine.connect() as conn:
            work = await due_work(conn, horizon)
        received = time.time()
        self._offset_ms = (
            to_ms(work.now) - (sent + received) * 500
        )  # DB time at the midpoint of the round trip
        self.ticks += 1
        for due in work.items:
            delay_ms = self._settings.engine_close_delay_ms if due.action == "close" else 0
            self.at_db_ms(due.action, due.drop_id, to_ms(due.at) + delay_ms)

    def at_db_ms(self, action: Action, drop_id: uuid.UUID, fire_db_ms: int) -> None:
        """Run `action` for `drop_id` when the DB clock reaches `fire_db_ms` (at once if it has)."""
        if self._stopping:
            return
        delay_s = (fire_db_ms - self._db_now_ms()) / 1000
        key = (action, drop_id)
        if delay_s <= 0:
            self._cancel_timer(key)
            self.launch(action, drop_id)
            return
        armed = self._timers.get(key)
        if armed is not None:
            if armed[0] == fire_db_ms:
                return
            armed[1].cancel()
        handle = asyncio.get_running_loop().call_later(delay_s, self._fire, action, drop_id)
        self._timers[key] = (fire_db_ms, handle)

    def _db_now_ms(self) -> float:
        """This process's estimate of the DB clock (for arming timers only; decisions read the DB)."""
        return time.time() * 1000 + self._offset_ms

    def _cancel_timer(self, key: tuple[Action, uuid.UUID]) -> None:
        armed = self._timers.pop(key, None)
        if armed is not None:
            armed[1].cancel()

    def _fire(self, action: Action, drop_id: uuid.UUID) -> None:
        self._timers.pop((action, drop_id), None)
        self.launch(action, drop_id)

    # ------------------------------------------------------------------ actions
    def launch(self, action: Action, drop_id: uuid.UUID) -> None:
        if self._stopping:
            return
        if drop_id in self._running:
            self._queued.setdefault(drop_id, set()).add(action)
            return
        self._running[drop_id] = asyncio.create_task(self._run(action, drop_id))

    async def _run(self, action: Action, drop_id: uuid.UUID) -> None:
        try:
            async with self._sem:
                outcome = await run_action(self._engine, action, drop_id, engine_id=self._engine_id)
            self._record(outcome)
        except Exception as exc:  # logged with safe fields only (rule 11); a later tick tries again
            log.error("engine_action_failed", action=action, drop_id=str(drop_id), **safe_error_fields(exc))
        finally:
            del self._running[drop_id]
            queued = self._queued.pop(drop_id, set())
            for again in sorted(queued):
                self.launch(again, drop_id)

    def _record(self, outcome: Outcome) -> None:
        self.outcomes.append(outcome)
        del self.outcomes[:-1000]
        fields = {"action": outcome.action, "drop_id": str(outcome.drop_id), "detail": outcome.detail}
        if outcome.result == "DONE":
            log.info("engine_action_done", drift_ms=outcome.drift_ms, **fields)
        elif outcome.result == "BUSY":
            log.warning("engine_action_busy", **fields)
        elif outcome.result == "NOT_DUE" and outcome.next_due is not None:
            delay_ms = self._settings.engine_close_delay_ms if outcome.action == "close" else 0
            horizon_ms = (self._settings.engine_tick_s + _HORIZON_MARGIN_S) * 1000
            now = self._db_now_ms()
            fire = max(to_ms(outcome.next_due) + delay_ms, int(now) + _REARM_FLOOR_MS)
            if fire - now <= horizon_ms:
                self.at_db_ms(outcome.action, outcome.drop_id, fire)  # else the next ticks pick it up

    async def drain(self) -> None:
        """Stop arming and wait for the running actions (a clean step-down or shutdown)."""
        self._stopping = True
        for _, handle in self._timers.values():
            handle.cancel()
        self._timers.clear()
        self._queued.clear()
        while self._running:
            await asyncio.gather(*self._running.values(), return_exceptions=True)


async def leader_loops(
    engine: AsyncEngine,
    publisher: Publisher | None,
    settings: Settings,
    stop: asyncio.Event,
    *,
    engine_id: uuid.UUID,
    lock_alive: Callable[[], Awaitable[bool]] | None = None,
    leader: Leader | None = None,
) -> Leader:
    """Run the leader's work until `stop` is set or `lock_alive()` says the leader lock is gone. Tests call it
    directly (two of them at once: criterion 3) with their own `stop`."""
    leader = leader or Leader(engine, settings, engine_id)
    relay_stop = asyncio.Event()
    relay = None
    if publisher is not None:
        relay = asyncio.create_task(
            run_relay(
                engine,
                publisher,
                relay_stop,
                batch=settings.relay_batch,
                idle_s=settings.relay_idle_ms / 1000,
            )
        )
    last_beat = time.monotonic()
    try:
        while not stop.is_set():
            if lock_alive is not None and not await lock_alive():
                log.warning("engine_leader_lock_lost", engine_id=str(engine_id))
                break
            try:
                await leader.tick()
            except Exception as exc:  # the DB is unreachable or busy: try again next tick
                log.warning("engine_tick_failed", **safe_error_fields(exc))
            if time.monotonic() - last_beat >= settings.engine_heartbeat_s:
                log.info("engine_heartbeat", engine_id=str(engine_id), ticks=leader.ticks)
                last_beat = time.monotonic()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=settings.engine_tick_s)
    finally:
        await leader.drain()
        relay_stop.set()
        if relay is not None:
            await asyncio.gather(relay, return_exceptions=True)
    return leader


async def run(stop: asyncio.Event, settings: Settings, *, engine_id: uuid.UUID | None = None) -> None:
    """Standby until the leader lock is ours, then lead until `stop` or the lock is lost; repeat."""
    engine_id = engine_id or uuid.uuid4()
    engine = create_engine(
        settings.database_url, pool_size=settings.engine_max_concurrency + 2, max_overflow=2
    )
    lock_engine = create_engine(settings.database_url, pool_size=1, max_overflow=0)
    redis = Redis.from_url(settings.redis_url, socket_timeout=settings.relay_redis_timeout_ms / 1000)
    publisher = RedisPublisher(redis, settings.relay_redis_timeout_ms / 1000)
    log.info("engine_started", engine_id=str(engine_id))
    try:
        async with engine.connect() as conn:
            await assert_deployment_env(conn, settings.drop_env)
        while not stop.is_set():
            try:
                await _lead_once(lock_engine, engine, publisher, settings, stop, engine_id)
            except Exception as exc:  # the lock connection broke: back to standby
                log.warning("engine_standby_error", **safe_error_fields(exc))
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=settings.engine_standby_poll_s)
    finally:
        await redis.aclose()
        await lock_engine.dispose()
        await engine.dispose()
        log.info("engine_stopped", engine_id=str(engine_id))


async def _lead_once(
    lock_engine: AsyncEngine,
    engine: AsyncEngine,
    publisher: Publisher,
    settings: Settings,
    stop: asyncio.Event,
    engine_id: uuid.UUID,
) -> None:
    async with lock_engine.connect() as lock_conn:
        got = (
            await lock_conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LEADER_LOCK_KEY})
        ).scalar()
        await lock_conn.commit()
        if not got:
            return  # another engine leads: stay on standby
        log.info("engine_leader_acquired", engine_id=str(engine_id))

        async def alive() -> bool:
            try:
                await lock_conn.execute(text("SELECT 1"))
                await lock_conn.commit()
            except Exception:  # the connection (and with it the session lock) is gone
                return False
            return True

        try:
            await leader_loops(engine, publisher, settings, stop, engine_id=engine_id, lock_alive=alive)
        finally:
            with contextlib.suppress(Exception):
                await lock_conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LEADER_LOCK_KEY})
                await lock_conn.commit()
            log.info("engine_leader_released", engine_id=str(engine_id))


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    init_sentry(settings, "engine")
    init_tracing(settings, "engine")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    await run(stop, settings)


if __name__ == "__main__":
    asyncio.run(main())

"""Drop engine process: `python -m app.entrypoints.engine` (TDD §5.3, §5.4; B07, ADR-012).

- **One leader.** A dedicated connection takes `pg_try_advisory_lock(42)`; a standby retries every
  `ENGINE_STANDBY_POLL_S` until it gets it. The lock belongs to the session: it is released when the
  process or that connection dies. The session asks Postgres to end it when the leader's host is gone
  (TCP keepalives and a user timeout) or the leader stops checking in (`ENGINE_LOCK_IDLE_TIMEOUT_S`), so
  a frozen or unplugged leader can't keep the lock for hours. Every tick checks the connection, with a
  time limit; if it is gone or hangs, the engine steps down. Until it notices, another engine may already
  act: safe, because every action re-checks its state under the drop's `FOR UPDATE`. A standby that sees
  work overdue logs `engine_work_overdue` with the lock holder's pid.
- **Tick = the sweeper** (every `ENGINE_TICK_S`, first thing after taking the lead: "on boot, sweep
  first"). One read (`lifecycle.due_work`, on the DB clock) lists what is due before the next tick:
  starts, closes and `phase.soon` (no funding gate since B25a). Due now → run at once; later → a one-shot
  timer (a close at the deadline + `ENGINE_CLOSE_DELAY_MS`, TDD §5.3). DB times become local times through
  the offset measured by that read.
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
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.clock import to_ms
from app.modules.lifecycle.interface import Action, Outcome, due_work, run_action
from app.modules.outbox.interface import Publisher, RedisPublisher, run_relay
from app.shared.config import Settings, get_settings
from app.shared.db import assert_deployment_env, create_engine, db_now_ms
from app.shared.errors import safe_error_fields
from app.shared.logging import configure_logging, get_logger
from app.shared.observability import init_sentry, init_tracing

log = get_logger("engine")

LEADER_LOCK_KEY: Final = 42  # TDD §5.3 `pg_try_advisory_lock(42)` (the audit and grant locks use other keys)
_HORIZON_MARGIN_S: Final = 0.5  # arm timers for what is due before the next tick, plus this
# A "not due yet" answer re-arms at least this far ahead: if this process's estimate of the DB clock runs
# ahead of it, an early timer waits a little instead of spinning on the row until the DB clock catches up.
_REARM_FLOOR_MS: Final = 10
_ALIVE_TIMEOUT_MIN_S: Final = 2.0  # a lock check slower than this (or 2 ticks) counts as a lost lock
_STALL_GRACE: Final = timedelta(seconds=10)  # on standby, work overdue by more than this is worth a warning
_STALL_WARN_EVERY_S: Final = 30.0
_LOCK_HOLDER: Final = text(
    "SELECT l.pid, a.usename FROM pg_locks l LEFT JOIN pg_stat_activity a ON a.pid = l.pid "
    "WHERE l.locktype = 'advisory' AND l.classid = 0 AND l.objid = :k AND l.objsubid = 1 AND l.granted"
)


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
        # DB clock − the event loop's monotonic clock (the one `call_later` uses), measured every tick; until
        # then the wall clock stands in
        self._offset_ms = (time.time() - time.monotonic()) * 1000
        self.ticks = 0
        self.outcomes: list[Outcome] = []  # the latest outcomes (bounded), for tests and logs
        self._stopping = False  # set by `drain`: nothing is armed or launched after it

    # ------------------------------------------------------------------ the tick (the sweeper)
    async def tick(self) -> None:
        horizon = timedelta(seconds=self._settings.engine_tick_s + _HORIZON_MARGIN_S)
        loop = asyncio.get_running_loop()
        async with self._engine.connect() as conn:
            work = await due_work(conn, horizon)
            # one warm round trip (the transaction is open, the statement prepared), on the monotonic clock:
            # the DB time at its midpoint. A wall-clock jump can't move a timer.
            sent = loop.time()
            db_now = await db_now_ms(conn)
            received = loop.time()
        self._offset_ms = to_ms(db_now) - (sent + received) * 500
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
        return asyncio.get_running_loop().time() * 1000 + self._offset_ms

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
    lock_engine = create_lock_engine(settings)
    redis = Redis.from_url(settings.redis_url, socket_timeout=settings.relay_redis_timeout_ms / 1000)
    publisher = RedisPublisher(redis, settings.relay_redis_timeout_ms / 1000)
    log.info("engine_started", engine_id=str(engine_id))
    try:
        async with engine.connect() as conn:
            await assert_deployment_env(conn, settings.drop_env)
        last_warned = float("-inf")
        while not stop.is_set():
            try:
                if not await _lead_once(lock_engine, engine, publisher, settings, stop, engine_id):
                    last_warned = await _warn_if_work_overdue(engine, last_warned)
            except Exception as exc:  # the lock connection broke: back to standby
                log.warning("engine_standby_error", **safe_error_fields(exc))
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=settings.engine_standby_poll_s)
    finally:
        await redis.aclose()
        await lock_engine.dispose()
        await engine.dispose()
        log.info("engine_stopped", engine_id=str(engine_id))


def lock_session_settings(settings: Settings) -> dict[str, str]:
    """Server settings of the leader-lock session. Postgres ends the session, and so frees lock 42, when the
    leader's host is gone without a FIN or RST (keepalives: about 11 s; unacknowledged data: 10 s) or when the
    leader stops checking in (every tick runs a statement; idle longer than `ENGINE_LOCK_IDLE_TIMEOUT_S`)."""
    return {
        "tcp_keepalives_idle": "5",
        "tcp_keepalives_interval": "2",
        "tcp_keepalives_count": "3",
        "tcp_user_timeout": "10000",
        "idle_session_timeout": str(int(settings.engine_lock_idle_timeout_s * 1000)),
    }


def create_lock_engine(settings: Settings) -> AsyncEngine:
    """One connection for the leader lock, with `lock_session_settings` (direct, session mode)."""
    return create_engine(
        settings.database_url, pool_size=1, max_overflow=0, server_settings=lock_session_settings(settings)
    )


def alive_timeout_s(settings: Settings) -> float:
    return max(_ALIVE_TIMEOUT_MIN_S, 2 * settings.engine_tick_s)


async def lock_alive(lock_conn: AsyncConnection, timeout_s: float) -> bool:
    """The leader lock's session answers within `timeout_s` (while it does, it holds the lock)."""
    try:
        async with asyncio.timeout(timeout_s):
            await lock_conn.execute(text("SELECT 1"))
            await lock_conn.commit()
    except Exception:  # gone or hanging: stop acting (Postgres frees the lock when it ends the session)
        return False
    return True


async def _lead_once(
    lock_engine: AsyncEngine,
    engine: AsyncEngine,
    publisher: Publisher,
    settings: Settings,
    stop: asyncio.Event,
    engine_id: uuid.UUID,
) -> bool:
    """Lead while the lock is ours; False at once when another session holds it."""
    timeout_s = alive_timeout_s(settings)
    async with lock_engine.connect() as lock_conn:
        got = (
            await lock_conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LEADER_LOCK_KEY})
        ).scalar()
        await lock_conn.commit()
        if not got:
            return False  # another session holds it: stay on standby
        log.info("engine_leader_acquired", engine_id=str(engine_id))

        async def alive() -> bool:
            return await lock_alive(lock_conn, timeout_s)

        try:
            await leader_loops(engine, publisher, settings, stop, engine_id=engine_id, lock_alive=alive)
        finally:
            released = False
            with contextlib.suppress(Exception):
                async with asyncio.timeout(timeout_s):
                    await lock_conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LEADER_LOCK_KEY})
                    await lock_conn.commit()
                    released = True
            if not released:  # a hanging session: drop it, and Postgres frees the lock when it ends
                with contextlib.suppress(Exception):
                    await lock_conn.invalidate()
            log.info("engine_leader_released", engine_id=str(engine_id), unlocked=released)
    return True


async def _warn_if_work_overdue(engine: AsyncEngine, last_warned: float) -> float:
    """On standby: work overdue by more than `_STALL_GRACE` means the session holding lock 42 isn't doing it
    (a hung leader, an action failing every tick, or another role holding the key). Warn at most every
    `_STALL_WARN_EVERY_S`, with the holder's pid and role (no personal data); returns when it last warned."""
    if time.monotonic() - last_warned < _STALL_WARN_EVERY_S:
        return last_warned
    async with engine.connect() as conn:
        work = await due_work(conn, timedelta(0))
        late = [work.now - d.at for d in work.items if work.now - d.at > _STALL_GRACE]
        if not late:
            return last_warned
        holder = (await conn.execute(_LOCK_HOLDER, {"k": LEADER_LOCK_KEY})).first()
    log.warning(
        "engine_work_overdue",
        overdue=len(late),
        oldest_overdue_ms=int(max(late).total_seconds() * 1000),
        holder_pid=None if holder is None else int(holder.pid),
        holder_role=None if holder is None else holder.usename,
    )
    return time.monotonic()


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

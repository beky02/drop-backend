"""What the gateway reads from the database (B08 plan §3.3–§3.5, D14), behind the `LiveSource` protocol the
hub uses (tests swap in a fake).

`DbLiveSource` runs everything on the gateway's engine: the read-only role on the primary
(`GATEWAY_DATABASE_URL`). At most `GATEWAY_READ_CONCURRENCY` reads run at once, so a connect storm queues here
instead of exhausting the pool. Snapshots and `you` payloads read in one REPEATABLE READ, READ ONLY
transaction each (`app.shared.db.snapshot`).

**Every read is bounded** (B30): it runs as its own task, its permit wait included, and its caller stops
waiting after `GATEWAY_READ_TIMEOUT_S` (`ReadTimeoutError`; the hub answers 1013). The server's
`statement_timeout` can't end a wait on a connection the server never answers (a pooled connection dropped
without a reset: asyncpg sets no TCP keepalive and `pool_pre_ping` has no timeout), and one such read used to
silence every socket subscribing its drop (the hub shares one read per drop). The caller doesn't wait for
the cancelled read's cleanup: SQLAlchemy finishes an `AsyncConnection`'s close even when cancelled. That
cleanup is bounded by the engine's asyncpg `command_timeout` (the gateway sets it: a ROLLBACK, a cancel's
acknowledgement and a close each wait at most that long), after which SQLAlchemy throws the connection out of
the pool, so its permit comes back and the next read gets a fresh connection. That needs asyncpg 0.32 or later
(`pyproject.toml`): 0.31 waits for a cancel's acknowledgement and in `close()` without a bound.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable, Coroutine, Iterable
from typing import Any, Final, Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import to_ms
from app.modules.auth.interface import live_sessions
from app.modules.bids.interface import you_payload
from app.modules.live.clock_sync import DbClock
from app.modules.live.snapshot import PublicSnapshot, read_public_snapshot
from app.modules.registrations.interface import counts, registered_among
from app.shared.db import db_now_ms, snapshot
from app.shared.logging import get_logger

log = get_logger(__name__)


class LiveSource(Protocol):
    async def snapshot(self, drop_id: uuid.UUID) -> PublicSnapshot | None: ...

    async def you(
        self, drop_id: uuid.UUID, user_id: uuid.UUID, snap: PublicSnapshot
    ) -> dict[str, Any] | None: ...

    async def registered_count(self, drop_id: uuid.UUID) -> tuple[int, int]: ...

    async def live_sessions(self, pairs: Iterable[tuple[uuid.UUID, uuid.UUID]]) -> set[uuid.UUID]: ...

    async def sample_clock(self, clock: DbClock) -> None: ...

    async def probe(self) -> None: ...


class ReadTimeoutError(TimeoutError):
    """A read on a socket's path outlived `GATEWAY_READ_TIMEOUT_S` (B30): the caller answers 1013."""


class SessionChecksWedgedError(Exception):
    """The probe's finding (B30): both session permits taken and none given back for twice the read bound."""


def _retrieve(task: asyncio.Future[Any]) -> None:
    """Done callback: read an abandoned read's exception, so asyncio never reports it as unretrieved."""
    if not task.cancelled():
        task.exception()


async def bounded[T](
    name: str, work: Callable[[], Coroutine[Any, Any, T]], timeout_s: float, keep: set[asyncio.Task[Any]]
) -> T:
    """`work()` as its own task, waited for at most `timeout_s`. At the bound the task is cancelled and
    `ReadTimeoutError` raised at once, without waiting for the task's cleanup (kept in `keep` until it ends,
    so it isn't collected mid-way). A caller that is cancelled cancels the task too."""
    task = asyncio.ensure_future(work())
    task.add_done_callback(_retrieve)  # whoever stops waiting, its exception is read
    try:
        await asyncio.wait({task}, timeout=timeout_s)
    finally:
        if not task.done():  # the bound passed, or the caller was cancelled: abandon it
            task.cancel()
            keep.add(task)
            task.add_done_callback(keep.discard)
    if not task.done():
        raise ReadTimeoutError(name)
    return task.result()


class TimeoutLog:
    """`live_read_timeout` at most once per `every_s` per read (a storm can time out thousands): the first at
    once, then the count since the last line (pure: the caller passes the monotonic time)."""

    def __init__(self, every_s: float = 10.0) -> None:
        self._every_s = every_s
        self._last: dict[str, float] = {}
        self._count: dict[str, int] = {}

    def record(self, name: str, now: float) -> int | None:
        """The count to log now, or None while within the interval."""
        self._count[name] = self._count.get(name, 0) + 1
        last = self._last.get(name)
        if last is not None and now - last < self._every_s:
            return None
        self._last[name] = now
        return self._count.pop(name)


_CLOCK = text("SELECT floor(extract(epoch FROM clock_timestamp()) * 1000)::bigint AS ms")


SESSION_READS: Final = 2  # session checks have their own permits: the connects' batch (B21g: one read at a
# time, `sessions.py`) on one, so the recheck always has the other


class DbLiveSource:
    def __init__(
        self,
        engine: AsyncEngine,
        *,
        concurrency: int,
        session_max_age_s: int,
        read_timeout_s: float,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._engine = engine
        self._sem = asyncio.Semaphore(concurrency)
        # A flood of snapshot or `you` reads must not hold up connects or the recheck that closes revoked
        # sessions (security review): they queue on their own permits.
        self._session_sem = asyncio.Semaphore(SESSION_READS)
        self._max_age_s = session_max_age_s
        self._timeout_s = read_timeout_s
        self._mono = monotonic
        self._abandoned: set[asyncio.Task[Any]] = set()  # timed-out reads still cleaning up
        self._timeouts = TimeoutLog()
        self._snapshot_path_ok_at: float | None = None  # when a snapshot or `you` read last succeeded
        self._sessions_moved_at = monotonic()  # when a session read last gave its permit back (or the start)

    async def _bounded[T](
        self, name: str, work: Callable[[], Coroutine[Any, Any, T]], *, snapshot_path: bool = False
    ) -> T:
        try:
            result = await bounded(name, work, self._timeout_s, self._abandoned)
        except TimeoutError as exc:  # our bound, or asyncpg's `command_timeout` inside the read (a dead
            # connection's ping or a statement): the same line, so a count of them sees both
            count = self._timeouts.record(name, self._mono())
            if count is not None:
                kind = "bound" if isinstance(exc, ReadTimeoutError) else "statement"
                log.warning("live_read_timeout", read=name, kind=kind, timeout_s=self._timeout_s, count=count)
            raise
        if snapshot_path:
            self._snapshot_path_ok_at = self._mono()
        return result

    @property
    def cleanups_pending(self) -> int:
        """Timed-out reads whose cleanup hasn't ended yet (each bounded by the engine's `command_timeout`)."""
        return len(self._abandoned)

    def storm_served(self) -> bool:
        """Every snapshot permit is taken and a snapshot or `you` read succeeded within the bound: the
        probe takes that as the snapshot path's evidence instead of queueing (`probe`)."""
        ok_at = self._snapshot_path_ok_at
        return self._sem.locked() and ok_at is not None and self._mono() - ok_at <= self._timeout_s

    def sessions_wedged(self) -> bool:
        """Both session permits are taken and none was given back for twice the read bound (a read gives up
        at the bound; its cleanup, bounded by `command_timeout`, then frees the permit). The probe checks the
        session path this way, without taking a permit itself: the recheck always has one
        (`SESSION_READS`)."""
        return self._session_sem.locked() and self._mono() - self._sessions_moved_at > 2 * self._timeout_s

    async def aclose(self, wait_s: float) -> None:
        """Shutdown: wait at most `wait_s` for timed-out reads' cleanups (each bounded by the engine's
        `command_timeout`), so their connections go back before the pool is disposed."""
        if self._abandoned:
            await asyncio.wait(set(self._abandoned), timeout=wait_s)

    async def snapshot(self, drop_id: uuid.UUID) -> PublicSnapshot | None:
        async def work() -> PublicSnapshot | None:
            async with self._sem, snapshot(self._engine) as conn:
                return await read_public_snapshot(conn, drop_id)

        return await self._bounded("snapshot", work, snapshot_path=True)

    async def you(
        self, drop_id: uuid.UUID, user_id: uuid.UUID, snap: PublicSnapshot
    ) -> dict[str, Any] | None:
        """The user's `you` (B06 `you_payload`, without `serverTime`), labelled with the snapshot's seq and
        leader, so it describes the state that snapshot shows (or later); None when the user has no ACTIVE
        registration in the drop (B21a: then the socket gets the lobby, or nothing before the start). A
        non-player costs this one indexed read, not the wallet and limits reads of a `you`."""

        async def work() -> dict[str, Any] | None:
            async with self._sem, snapshot(self._engine) as conn:
                if drop_id not in await registered_among(conn, user_id, [drop_id]):
                    return None
                now = await db_now_ms(conn)
                return await you_payload(
                    conn,
                    drop_id=drop_id,
                    user_id=user_id,
                    ladder=snap.ladder,
                    leader_user_id=snap.leader_user_id,
                    seq=snap.seq,
                    now=now,
                )

        return await self._bounded("you", work, snapshot_path=True)

    async def registered_count(self, drop_id: uuid.UUID) -> tuple[int, int]:
        """(the ACTIVE count, the DB clock in ms read just before it): the count is at least that recent."""

        async def work() -> tuple[int, int]:
            async with self._sem, self._engine.connect() as conn:
                now = await db_now_ms(conn)
                found = await counts(conn, [drop_id])
            return found[drop_id], to_ms(now)

        return await self._bounded("recount", work)

    async def live_sessions(self, pairs: Iterable[tuple[uuid.UUID, uuid.UUID]]) -> set[uuid.UUID]:
        wanted = list(pairs)

        async def work() -> set[uuid.UUID]:
            try:
                async with self._session_sem, self._engine.connect() as conn:
                    return await live_sessions(conn, wanted, max_age_s=self._max_age_s)
            finally:  # the permit is back (or was never taken): the session path moved
                self._sessions_moved_at = self._mono()

        return await self._bounded("sessions", work)

    async def sample_clock(self, clock: DbClock) -> None:
        """One timed read of the DB clock, around that statement only: the pool checkout and the
        transaction's BEGIN round trip happen first (`SELECT 1`), so they don't bias the offset."""

        async def work() -> None:
            async with self._engine.connect() as conn:
                await conn.execute(text("SELECT 1"))

                async def read() -> int:
                    return int((await conn.execute(_CLOCK)).scalar_one())

                await clock.sample(read)

        await self._bounded("clock", work)

    async def probe(self) -> None:
        """B30's self-probe of what a socket needs from the database.

        - **The session path** (the connects' checks and the recheck) by evidence: it fails when both
          session permits are taken and none was given back for twice the bound (`sessions_wedged`). It takes
          no permit of its own: one of the two is the recheck's (re-read MINOR), and with dead idle
          connections a probe read would hold it for seconds.
        - **The snapshot path** by a read: a snapshot permit, the pool, a REPEATABLE READ, READ ONLY
          transaction and one statement, bounded like the reads it stands for. When every snapshot permit is
          taken and a snapshot or `you` read succeeded within the bound (`storm_served`), that read is the
          evidence and the probe doesn't queue behind a connect storm (it would measure the queue, not a stuck
          gateway); permits held by reads that never finish show as no success, so the probe queues and fails.
        """

        async def snapshot_path() -> None:
            async with self._sem, snapshot(self._engine) as conn:
                await conn.execute(text("SELECT 1"))

        if self.sessions_wedged():
            raise SessionChecksWedgedError
        if not self.storm_served():
            await self._bounded("probe", snapshot_path)

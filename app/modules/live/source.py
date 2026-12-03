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
the cancelled read's cleanup either: SQLAlchemy finishes an `AsyncConnection`'s close even when cancelled, and
on a dead connection that is the asyncpg dialect's own 2 s before it terminates the connection, which then
leaves the pool, so the next read gets a fresh one.
"""

from __future__ import annotations

import asyncio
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
    try:
        await asyncio.wait({task}, timeout=timeout_s)
    finally:
        if not task.done():  # the bound passed, or the caller was cancelled: abandon it
            task.cancel()
            keep.add(task)
            task.add_done_callback(keep.discard)
            task.add_done_callback(_retrieve)
    if not task.done():
        log.warning("live_read_timeout", read=name, timeout_s=timeout_s)
        raise ReadTimeoutError(name)
    return task.result()


_CLOCK = text("SELECT floor(extract(epoch FROM clock_timestamp()) * 1000)::bigint AS ms")


SESSION_READS: Final = 2  # session checks have their own permits: the connects' batch (B21g: one read at a
# time, `sessions.py`) on one, so the recheck always has the other


class DbLiveSource:
    def __init__(
        self, engine: AsyncEngine, *, concurrency: int, session_max_age_s: int, read_timeout_s: float
    ) -> None:
        self._engine = engine
        self._sem = asyncio.Semaphore(concurrency)
        # A flood of snapshot or `you` reads must not hold up connects or the recheck that closes revoked
        # sessions (security review): they queue on their own permits.
        self._session_sem = asyncio.Semaphore(SESSION_READS)
        self._max_age_s = session_max_age_s
        self._timeout_s = read_timeout_s
        self._abandoned: set[asyncio.Task[Any]] = set()  # timed-out reads still cleaning up

    async def _bounded[T](self, name: str, work: Callable[[], Coroutine[Any, Any, T]]) -> T:
        return await bounded(name, work, self._timeout_s, self._abandoned)

    async def snapshot(self, drop_id: uuid.UUID) -> PublicSnapshot | None:
        async def work() -> PublicSnapshot | None:
            async with self._sem, snapshot(self._engine) as conn:
                return await read_public_snapshot(conn, drop_id)

        return await self._bounded("snapshot", work)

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

        return await self._bounded("you", work)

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
            async with self._session_sem, self._engine.connect() as conn:
                return await live_sessions(conn, wanted, max_age_s=self._max_age_s)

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
        """B30's self-probe of what a `sub` needs from the database: a snapshot permit, the pool, a REPEATABLE
        READ, READ ONLY transaction and one statement, bounded like the reads it stands for."""

        async def work() -> None:
            async with self._sem, snapshot(self._engine) as conn:
                await conn.execute(text("SELECT 1"))

        await self._bounded("probe", work)

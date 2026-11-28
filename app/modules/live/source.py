"""What the gateway reads from the database (B08 plan §3.3–§3.5, D14), behind the `LiveSource` protocol the
hub uses (tests swap in a fake).

`DbLiveSource` runs everything on the gateway's engine: the read-only role on the primary
(`GATEWAY_DATABASE_URL`). At most `GATEWAY_READ_CONCURRENCY` reads run at once, so a connect storm queues here
instead of exhausting the pool. Snapshots and `you` payloads read in one REPEATABLE READ, READ ONLY
transaction each (`app.shared.db.snapshot`).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterable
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


class LiveSource(Protocol):
    async def snapshot(self, drop_id: uuid.UUID) -> PublicSnapshot | None: ...

    async def you(
        self, drop_id: uuid.UUID, user_id: uuid.UUID, snap: PublicSnapshot
    ) -> dict[str, Any] | None: ...

    async def registered_count(self, drop_id: uuid.UUID) -> tuple[int, int]: ...

    async def live_sessions(self, pairs: Iterable[tuple[uuid.UUID, uuid.UUID]]) -> set[uuid.UUID]: ...

    async def sample_clock(self, clock: DbClock) -> None: ...


_CLOCK = text("SELECT floor(extract(epoch FROM clock_timestamp()) * 1000)::bigint AS ms")


SESSION_READS: Final = 2  # session checks have their own permits: the connects' batch (B21g: one read at a
# time, `sessions.py`) on one, so the recheck always has the other


class DbLiveSource:
    def __init__(self, engine: AsyncEngine, *, concurrency: int, session_max_age_s: int) -> None:
        self._engine = engine
        self._sem = asyncio.Semaphore(concurrency)
        # A flood of snapshot or `you` reads must not hold up connects or the recheck that closes revoked
        # sessions (security review): they queue on their own permits.
        self._session_sem = asyncio.Semaphore(SESSION_READS)
        self._max_age_s = session_max_age_s

    async def snapshot(self, drop_id: uuid.UUID) -> PublicSnapshot | None:
        async with self._sem, snapshot(self._engine) as conn:
            return await read_public_snapshot(conn, drop_id)

    async def you(
        self, drop_id: uuid.UUID, user_id: uuid.UUID, snap: PublicSnapshot
    ) -> dict[str, Any] | None:
        """The user's `you` (B06 `you_payload`, without `serverTime`), labelled with the snapshot's seq and
        leader, so it describes the state that snapshot shows (or later); None when the user has no ACTIVE
        registration in the drop (B21a: then the socket gets the lobby, or nothing before the start). A
        non-player costs this one indexed read, not the wallet and limits reads of a `you`."""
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

    async def registered_count(self, drop_id: uuid.UUID) -> tuple[int, int]:
        """(the ACTIVE count, the DB clock in ms read just before it): the count is at least that recent."""
        async with self._sem, self._engine.connect() as conn:
            now = await db_now_ms(conn)
            found = await counts(conn, [drop_id])
        return found[drop_id], to_ms(now)

    async def live_sessions(self, pairs: Iterable[tuple[uuid.UUID, uuid.UUID]]) -> set[uuid.UUID]:
        async with self._session_sem, self._engine.connect() as conn:
            return await live_sessions(conn, pairs, max_age_s=self._max_age_s)

    async def sample_clock(self, clock: DbClock) -> None:
        """One timed read of the DB clock, around that statement only: the pool checkout and the
        transaction's BEGIN round trip happen first (`SELECT 1`), so they don't bias the offset."""
        async with self._engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

            async def read() -> int:
                return int((await conn.execute(_CLOCK)).scalar_one())

            await clock.sample(read)

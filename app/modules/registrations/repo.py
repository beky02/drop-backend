"""SQL for `registrations` (modules/registrations owns the table). Fixed statements only (bandit B608).

Lock order (CLAUDE.md rule 3): the caller holds the drop row (`FOR SHARE` before its start time, `FOR UPDATE`
from it: B20a) before any statement here; the INSERT takes the registration row; `wallet.spend` then locks the
wallet and the spend counters. The one exception is `try_lock_join`, the join's first lock (before `lock_key`
and the drop), never waited for (B09l).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Final

from sqlalchemy import Row, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.shared.db import LOCK_TIMEOUT_SQLSTATE, sqlstate_of

# B09l (D1 = A): one join of a user to a drop at a time, in its own two-int advisory space ("JN"). A try:
# it never waits, so it can't queue joins (each holding a connection) or take part in a deadlock. The same
# `hashtext` collisions as the idempotency and top-up locks: a rare false "in progress" between two pairs.
JOIN_LOCK_NS: Final = 0x4A4E
_TRY_LOCK_JOIN: Final = text("SELECT pg_try_advisory_xact_lock(:ns, hashtext(:k))")
# `registered_at` is the decision time (the DB clock read after the drop lock), not the INSERT's own clock: a
# join before the start has registered_at < the drop's `started_at`, a live one (B20a) < the deadline it beat.
_INSERT: Final = text(
    "INSERT INTO registrations (drop_id, user_id, registered_at) VALUES (:d, :u, :at) "
    "ON CONFLICT (drop_id, user_id) DO NOTHING RETURNING registered_at"
)
# B20a: the clock of a join that holds the drop `FOR UPDATE` (from the start time on), read after that lock
# was granted (the drop's time floor comes with the lock itself since B21f), with the user's row
# `FOR KEY SHARE NOWAIT`: the INSERT's foreign-key check takes that lock anyway, and without NOWAIT it would
# wait behind the user's own rename (B16e holds the row `FOR UPDATE` through its unique check and its audit
# row) while every bid of the drop waits behind the join. A miss is 55P03.
_JOIN_CLOCK: Final = text(
    "WITH u AS MATERIALIZED (SELECT 1 AS one FROM users WHERE id = :u FOR KEY SHARE NOWAIT) "
    "SELECT date_trunc('milliseconds', clock_timestamp()) AS now, (SELECT count(*) FROM u) AS users_locked"
)
_GET: Final = text(
    "SELECT drop_id, user_id, registered_at, bids_used, spent_santim, entry_fee_santim, "
    "entry_ledger_entry_id, status FROM registrations WHERE drop_id = :d AND user_id = :u"
)
_GET_FOR_UPDATE: Final = text(
    "SELECT drop_id, user_id, registered_at, bids_used, spent_santim, entry_fee_santim, "
    "entry_ledger_entry_id, status FROM registrations WHERE drop_id = :d AND user_id = :u FOR UPDATE"
)
# B23b: the caller's own bid receipts in a drop (`MyDropState.bids`), oldest first. Read only, unlocked, in
# `GET /drops/{id}/me`'s snapshot. `bids` is the bids module's (only it writes the table); the read lives
# here as `support`'s `own_bids` and `public_log`'s reads do (plan D3: `bids.interface` from this module's
# service is an import cycle). `bids_drop_user_idx (drop_id, user_id)` or `UNIQUE (drop_id, user_id,
# bid_number)`: at most 10 rows (CHECK `bid_number BETWEEN 1 AND 10` and that UNIQUE); `:n` is the same 10,
# a belt. Only the receipt's columns: never the handle, the hashes or the ledger/token ids.
_MY_BIDS: Final = text(
    "SELECT id, seq, bid_number, fee_santim, paid_with, accepted_at FROM bids "
    "WHERE drop_id = :d AND user_id = :u ORDER BY seq LIMIT :n"
)
_SET_ENTRY: Final = text(
    "UPDATE registrations SET entry_fee_santim = :fee, entry_ledger_entry_id = :entry "
    "WHERE drop_id = :d AND user_id = :u AND entry_ledger_entry_id IS NULL"
)
_DELETE: Final = text("DELETE FROM registrations WHERE drop_id = :d AND user_id = :u")
# B06: the bid path. `bids_used = :n` only from `:n - 1` (counters only grow: 0003 guard); a token bid adds no
# money to `spent_santim` (balance fee 0).
# Always one row: the DB clock and the locked registration, if any. The caller holds the drop `FOR UPDATE`,
# and every other writer of this row takes the drop lock first (joins `FOR SHARE` before the start time,
# `FOR UPDATE` from it, B20a; the engine `FOR UPDATE`), so this lock never waits: the clock is read under the
# drop lock, after it was granted (ADR-002). The bid's floor (B15: its `now` is never earlier) comes with the
# drop lock since B21f, its stored time floor (`floor_at` of the drop lock), not from the last bid here.
_LOCK_FOR_BID: Final = text(
    "WITH r AS (SELECT bids_used, spent_santim, entry_fee_santim, status FROM registrations "
    "WHERE drop_id = :d AND user_id = :u FOR UPDATE) "
    "SELECT date_trunc('milliseconds', clock_timestamp()) AS now, r.bids_used, r.spent_santim, "
    "r.entry_fee_santim, r.status "
    "FROM (SELECT 1) AS one LEFT JOIN r ON true"
)
_RECORD_BID: Final = text(
    "UPDATE registrations SET bids_used = :n, spent_santim = spent_santim + :fee "
    "WHERE drop_id = :d AND user_id = :u AND bids_used = :prev AND status = 'ACTIVE'"
)
_COUNT_ACTIVE: Final = text("SELECT count(*) FROM registrations WHERE drop_id = :d AND status = 'ACTIVE'")
_COUNTS: Final = text(
    "SELECT drop_id, count(*) AS n FROM registrations WHERE drop_id = ANY(:ids) AND status = 'ACTIVE' "
    "GROUP BY drop_id"
)
# B36: the drop detail's two counts in one statement (one scan, so they always agree: concurrency MINOR 2):
# `registeredCount`, and `joinedLastHour`, the ACTIVE joins in `(now - 60 min, now]`, `now` the read's DB
# clock (the caller's, so the window's edge is the one `joinOpen` read). The primary key's `drop_id` prefix,
# as `_COUNTS`.
_DETAIL_COUNTS: Final = text(
    "SELECT count(*) AS n, count(*) FILTER (WHERE registered_at > CAST(:now AS timestamptz) - interval "
    "'60 minutes' AND registered_at <= CAST(:now AS timestamptz)) AS recent "
    "FROM registrations WHERE drop_id = :d AND status = 'ACTIVE'"
)
_REGISTERED_AMONG: Final = text(
    "SELECT drop_id FROM registrations WHERE user_id = :u AND drop_id = ANY(:ids) AND status = 'ACTIVE'"
)
# Fees collected per drop from the projections (entry fee + bid fees of ACTIVE registrations); the ledger is
# the source of truth and `modules/invariants` checks the projections against it nightly.
_STATS: Final = text(
    "SELECT drop_id, count(*) AS n, coalesce(sum(entry_fee_santim + spent_santim), 0) AS fees "
    "FROM registrations WHERE drop_id = ANY(:ids) AND status = 'ACTIVE' GROUP BY drop_id"
)


async def try_lock_join(conn: AsyncConnection, drop_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """The join gate (B09l): True if this transaction now holds it (until it ends), False if another join of
    this user to this drop holds it. The join's first lock: before `lock_key` and the drop."""
    params = {"ns": JOIN_LOCK_NS, "k": f"{drop_id}:{user_id}"}
    return bool((await conn.execute(_TRY_LOCK_JOIN, params)).scalar_one())


class UserRowBusyError(Exception):
    """B20a: the joining user's row is locked `FOR UPDATE` (a rename in flight), and a join holding the drop
    exclusively won't wait for it. The statement failed, so the transaction is aborted."""


async def join_clock(conn: AsyncConnection, user_id: uuid.UUID) -> datetime:
    """The DB clock for an exclusive join, with the user's row `FOR KEY SHARE NOWAIT`; `UserRowBusyError` if
    it is held."""
    try:
        row = (await conn.execute(_JOIN_CLOCK, {"u": user_id})).one()
    except DBAPIError as exc:
        if sqlstate_of(exc) == LOCK_TIMEOUT_SQLSTATE:
            raise UserRowBusyError from exc
        raise
    now: datetime = row.now
    return now


async def insert(
    conn: AsyncConnection, drop_id: uuid.UUID, user_id: uuid.UUID, at: datetime
) -> datetime | None:
    """The new registration's `registered_at`, or None if one already exists (TDD §5.5 ON CONFLICT)."""
    row = (await conn.execute(_INSERT, {"d": drop_id, "u": user_id, "at": at})).first()
    return None if row is None else row.registered_at


async def get(
    conn: AsyncConnection, drop_id: uuid.UUID, user_id: uuid.UUID, *, for_update: bool = False
) -> Row[Any] | None:
    stmt = _GET_FOR_UPDATE if for_update else _GET
    return (await conn.execute(stmt, {"d": drop_id, "u": user_id})).first()


async def my_bids(
    conn: AsyncConnection, drop_id: uuid.UUID, user_id: uuid.UUID, limit: int
) -> list[Row[Any]]:
    """B23b: `user_id`'s accepted bids in `drop_id`, oldest first (ascending `seq`), at most `limit`."""
    return list((await conn.execute(_MY_BIDS, {"d": drop_id, "u": user_id, "n": limit})).all())


async def set_entry(
    conn: AsyncConnection, drop_id: uuid.UUID, user_id: uuid.UUID, fee: int, entry_id: uuid.UUID
) -> None:
    result = await conn.execute(_SET_ENTRY, {"d": drop_id, "u": user_id, "fee": fee, "entry": entry_id})
    if result.rowcount != 1:  # pragma: no cover - the row was inserted unpaid in this transaction
        raise RuntimeError("registration to pay is missing or already paid")


async def delete(conn: AsyncConnection, drop_id: uuid.UUID, user_id: uuid.UUID) -> None:
    await conn.execute(_DELETE, {"d": drop_id, "u": user_id})


async def count_active(conn: AsyncConnection, drop_id: uuid.UUID) -> int:
    return int((await conn.execute(_COUNT_ACTIVE, {"d": drop_id})).scalar_one())


async def counts(conn: AsyncConnection, drop_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    rows = await conn.execute(_COUNTS, {"ids": drop_ids})
    return {r.drop_id: int(r.n) for r in rows}


async def detail_counts(conn: AsyncConnection, drop_id: uuid.UUID, now: datetime) -> tuple[int, int]:
    row = (await conn.execute(_DETAIL_COUNTS, {"d": drop_id, "now": now})).one()
    return int(row.n), int(row.recent)


async def registered_among(
    conn: AsyncConnection, user_id: uuid.UUID, drop_ids: list[uuid.UUID]
) -> set[uuid.UUID]:
    rows = await conn.execute(_REGISTERED_AMONG, {"u": user_id, "ids": drop_ids})
    return {r.drop_id for r in rows}


async def stats(conn: AsyncConnection, drop_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[int, int]]:
    rows = await conn.execute(_STATS, {"ids": drop_ids})
    return {r.drop_id: (int(r.n), int(r.fees)) for r in rows}


async def lock_for_bid(conn: AsyncConnection, drop_id: uuid.UUID, user_id: uuid.UUID) -> Row[Any]:
    return (await conn.execute(_LOCK_FOR_BID, {"d": drop_id, "u": user_id})).one()


async def record_bid(
    conn: AsyncConnection, drop_id: uuid.UUID, user_id: uuid.UUID, bid_number: int, balance_fee: int
) -> bool:
    params = {"d": drop_id, "u": user_id, "n": bid_number, "prev": bid_number - 1, "fee": balance_fee}
    return (await conn.execute(_RECORD_BID, params)).rowcount == 1


# B07: postpone / cancel refunds. ACTIVE registrations of the drop, locked in user-id order under the caller's
# drop lock: every refunding transaction then locks wallets in the same order (no deadlock between two).
_LOCK_FOR_REFUND: Final = text(
    "SELECT user_id, registered_at, entry_fee_santim, entry_ledger_entry_id FROM registrations "
    "WHERE drop_id = :d AND status = 'ACTIVE' ORDER BY user_id FOR UPDATE"
)
# 0003 guard: a paid row becomes REFUNDED only after its ENTRY_FEE_REFUND is booked (refund first).
_MARK_REFUNDED: Final = text(
    "UPDATE registrations SET status = 'REFUNDED' WHERE drop_id = :d AND user_id = :u AND status = 'ACTIVE'"
)


async def lock_for_refund(conn: AsyncConnection, drop_id: uuid.UUID) -> list[Row[Any]]:
    return list((await conn.execute(_LOCK_FOR_REFUND, {"d": drop_id})).all())


async def mark_refunded(conn: AsyncConnection, drop_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    return (await conn.execute(_MARK_REFUNDED, {"d": drop_id, "u": user_id})).rowcount == 1


# ------------------------------------------------------------------ B10: who to notify
_USER_IDS: Final = text(
    "SELECT user_id FROM registrations WHERE drop_id = :d AND status = :s ORDER BY user_id"
)


async def user_ids(conn: AsyncConnection, drop_id: uuid.UUID, status: str) -> list[uuid.UUID]:
    return [r.user_id for r in await conn.execute(_USER_IDS, {"d": drop_id, "s": status})]

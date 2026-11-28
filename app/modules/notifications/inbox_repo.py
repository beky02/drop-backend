"""SQL for the inbox: `inbox_notifications` and `inbox_outbid_progress` (modules/notifications owns them;
0019). Fixed statements only (bandit B608). No statement reads or stores a phone number or a mask (rule 11).

The OUTBID pass also reads `drops`, `bids` and `registrations` (plan D2: as `public_log` reads them), always
without a lock: a plain read never waits on, nor holds up, a bid's `FOR UPDATE` of its drop. Times are the
database clock in SQL (`clock_timestamp()` to the millisecond), and the 90 days are 0019's `2160 hours`.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.inbox import SeqBid


@dataclass(frozen=True, slots=True)
class NewNotice:
    id: uuid.UUID
    user_id: uuid.UUID
    drop_id: uuid.UUID | None
    type: str
    ref_id: uuid.UUID
    params: dict[str, Any]
    seq: int | None = None


@dataclass(frozen=True, slots=True)
class RunningDrop:
    """A LIVE or PAUSED drop as the OUTBID pass reads it, unlocked."""

    status: str
    last_seq: int
    ladder: tuple[int, ...]


INSERT_CHUNK: Final = 500  # rows per insert statement (as B10's FANOUT_CHUNK)

# Literal statements only (bandit B608, ruff S608): the clock is
# `date_trunc('milliseconds', clock_timestamp())` and the 90 days `interval '2160 hours'` (0019's RETENTION).
_INSERT: Final = text(
    "INSERT INTO inbox_notifications (id, user_id, drop_id, type, ref_id, params, seq) "
    "SELECT * FROM unnest(CAST(:ids AS uuid[]), CAST(:users AS uuid[]), CAST(:drops AS uuid[]), "
    "CAST(:types AS text[]), CAST(:refs AS uuid[]), CAST(:params AS jsonb[]), CAST(:seqs AS bigint[])) "
    "ON CONFLICT (user_id, type, ref_id) DO NOTHING"
)
# OUTBID: one row per (user, drop), moved forward only by a higher seq: unread again, at now (plan D7). Only
# while the drop still runs, read in the same statement (a plain read: the window to a close is one statement,
# concurrency review NIT-2).
_UPSERT_OUTBID: Final = text(
    "INSERT INTO inbox_notifications (id, user_id, drop_id, type, ref_id, params, seq) "
    "SELECT * FROM unnest(CAST(:ids AS uuid[]), CAST(:users AS uuid[]), CAST(:drops AS uuid[]), "
    "CAST(:types AS text[]), CAST(:refs AS uuid[]), CAST(:params AS jsonb[]), CAST(:seqs AS bigint[])) "
    "WHERE EXISTS (SELECT 1 FROM drops d WHERE d.id = :drop AND d.status IN ('LIVE','PAUSED')) "
    "ON CONFLICT (user_id, type, ref_id) DO UPDATE SET params = excluded.params, seq = excluded.seq, "
    "created_at = date_trunc('milliseconds', clock_timestamp()), read_at = NULL "
    "WHERE inbox_notifications.seq < excluded.seq"
)

# ---------------------------------------------------------------- the inbox, newest first (D11)
_LIST: Final = {
    (False, False): text(
        "SELECT id, type, created_at, read_at, drop_id, params FROM inbox_notifications "
        "WHERE user_id = :u AND created_at > :cut ORDER BY created_at DESC, id DESC LIMIT :limit"
    ),
    (False, True): text(
        "SELECT id, type, created_at, read_at, drop_id, params FROM inbox_notifications "
        "WHERE user_id = :u AND created_at > :cut AND (created_at, id) < (:at, :id) "
        "ORDER BY created_at DESC, id DESC LIMIT :limit"
    ),
    (True, False): text(
        "SELECT id, type, created_at, read_at, drop_id, params FROM inbox_notifications "
        "WHERE user_id = :u AND created_at > :cut AND read_at IS NULL "
        "ORDER BY created_at DESC, id DESC LIMIT :limit"
    ),
    (True, True): text(
        "SELECT id, type, created_at, read_at, drop_id, params FROM inbox_notifications "
        "WHERE user_id = :u AND created_at > :cut AND read_at IS NULL AND (created_at, id) < (:at, :id) "
        "ORDER BY created_at DESC, id DESC LIMIT :limit"
    ),
}
_COUNT: Final = text(
    "SELECT count(*) FROM inbox_notifications WHERE user_id = :u AND read_at IS NULL AND created_at > :cut"
)
# Read marks lock the rows in id order (two markers, or a marker and the OUTBID pass, never deadlock on them)
# and set `read_at` to the database clock, never earlier than the row (0019's CHECK): a row dated after the
# clock (only after the clock stepped back) is left for the next mark, never a 500 (contract-keeper NIT 7).
_MARK_IDS: Final = text(
    "UPDATE inbox_notifications SET read_at = date_trunc('milliseconds', clock_timestamp()) "
    "WHERE id IN (SELECT id FROM inbox_notifications WHERE user_id = :u AND id = ANY(:ids) "
    "AND read_at IS NULL AND created_at > clock_timestamp() - interval '2160 hours' "
    "AND created_at <= clock_timestamp() ORDER BY id FOR UPDATE)"
)
_MARK_UP_TO: Final = text(
    "UPDATE inbox_notifications SET read_at = date_trunc('milliseconds', clock_timestamp()) "
    "WHERE id IN (SELECT id FROM inbox_notifications WHERE user_id = :u AND read_at IS NULL "
    "AND created_at > clock_timestamp() - interval '2160 hours' AND created_at <= clock_timestamp() "
    "AND created_at <= ("
    "SELECT created_at FROM inbox_notifications WHERE id = :up AND user_id = :u "
    "AND created_at > clock_timestamp() - interval '2160 hours') ORDER BY id FOR UPDATE)"
)

# ---------------------------------------------------------------- the 90 days (D6)
_PURGE: Final = text(
    "DELETE FROM inbox_notifications WHERE id IN (SELECT id FROM inbox_notifications "
    "WHERE created_at <= clock_timestamp() - interval '2160 hours' ORDER BY created_at LIMIT :limit "
    "FOR UPDATE SKIP LOCKED)"
)
# progress of a drop that still runs is kept (its bids would otherwise be read again from the first)
_PURGE_PROGRESS: Final = text(
    "DELETE FROM inbox_outbid_progress WHERE drop_id IN (SELECT p.drop_id FROM inbox_outbid_progress p "
    "WHERE p.updated_at <= clock_timestamp() - interval '2160 hours' AND NOT EXISTS ("
    "SELECT 1 FROM drops d WHERE d.id = p.drop_id AND d.status IN ('LIVE','PAUSED')) "
    "LIMIT :limit FOR UPDATE OF p SKIP LOCKED)"
)

# ---------------------------------------------------------------- the OUTBID pass (D2, D7)
_DUE: Final = text(
    "SELECT d.id, p.drop_id IS NOT NULL AS started FROM drops d "
    "LEFT JOIN inbox_outbid_progress p ON p.drop_id = d.id "
    "WHERE d.status IN ('LIVE','PAUSED') AND d.last_seq > coalesce(p.seq, 0) ORDER BY d.id"
)
_START: Final = text("INSERT INTO inbox_outbid_progress (drop_id, seq) VALUES (:d, 0) ON CONFLICT DO NOTHING")
# SKIP LOCKED: an overlapping pass skips the drop instead of waiting (it is being read)
_LOCK: Final = text("SELECT seq FROM inbox_outbid_progress WHERE drop_id = :d FOR UPDATE SKIP LOCKED")
_ADVANCE: Final = text(
    "UPDATE inbox_outbid_progress SET seq = :s, updated_at = clock_timestamp() "
    "WHERE drop_id = :d AND seq < :s"
)
_RUNNING: Final = text("SELECT status, last_seq, fee_ladder_santim FROM drops WHERE id = :d")
_BIDS: Final = text(
    "SELECT seq, user_id, handle FROM bids WHERE drop_id = :d AND seq BETWEEN :lo AND :hi ORDER BY seq"
)
_BIDS_USED: Final = text(
    "SELECT user_id, bids_used FROM registrations WHERE drop_id = :d AND user_id = ANY(:users)"
)
_BID_HANDLE: Final = text("SELECT handle FROM bids WHERE id = :b")


def _arrays(rows: Sequence[NewNotice]) -> dict[str, Any]:
    return {
        "ids": [r.id for r in rows],
        "users": [r.user_id for r in rows],
        "drops": [r.drop_id for r in rows],
        "types": [r.type for r in rows],
        "refs": [r.ref_id for r in rows],
        "params": [json.dumps(r.params, ensure_ascii=False, sort_keys=True) for r in rows],
        "seqs": [r.seq for r in rows],
    }


async def insert(conn: AsyncConnection, rows: Sequence[NewNotice]) -> int:
    """Insert, skipping any (user, type, reference) that exists: each notice is written at most once. Rows go
    in user order (the lock order), `INSERT_CHUNK` per statement (each stays small: the jobs' statement
    timeout, as B10's `FANOUT_CHUNK`; concurrency review MINOR-1)."""
    ordered = sorted(rows, key=lambda r: (r.user_id, r.type, r.ref_id))
    written = 0
    for start in range(0, len(ordered), INSERT_CHUNK):
        chunk = ordered[start : start + INSERT_CHUNK]
        written += int((await conn.execute(_INSERT, _arrays(chunk))).rowcount)
    return written


async def upsert_outbids(conn: AsyncConnection, drop_id: uuid.UUID, rows: Sequence[NewNotice]) -> int:
    """At most one row per user of one drop's pass (`core.inbox.outbids`), so a batch of bids makes at most
    `OUTBID_BATCH` rows: one statement."""
    if not rows:
        return 0
    ordered = sorted(rows, key=lambda r: r.user_id)
    return int((await conn.execute(_UPSERT_OUTBID, {**_arrays(ordered), "drop": drop_id})).rowcount)


async def page(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    *,
    cut: datetime,
    unread: bool,
    after: tuple[datetime, uuid.UUID] | None,
    limit: int,
) -> list[Row[Any]]:
    params: dict[str, Any] = {"u": user_id, "cut": cut, "limit": limit}
    if after is not None:
        params["at"], params["id"] = after
    return list((await conn.execute(_LIST[(unread, after is not None)], params)).all())


async def unread_count(conn: AsyncConnection, user_id: uuid.UUID, cut: datetime) -> int:
    return int((await conn.execute(_COUNT, {"u": user_id, "cut": cut})).scalar_one())


async def mark_ids(conn: AsyncConnection, user_id: uuid.UUID, ids: Sequence[uuid.UUID]) -> int:
    return int((await conn.execute(_MARK_IDS, {"u": user_id, "ids": list(ids)})).rowcount)


async def mark_up_to(conn: AsyncConnection, user_id: uuid.UUID, up_to: uuid.UUID) -> int:
    return int((await conn.execute(_MARK_UP_TO, {"u": user_id, "up": up_to})).rowcount)


async def purge(conn: AsyncConnection, limit: int) -> int:
    return int((await conn.execute(_PURGE, {"limit": limit})).rowcount)


async def purge_progress(conn: AsyncConnection, limit: int) -> int:
    return int((await conn.execute(_PURGE_PROGRESS, {"limit": limit})).rowcount)


async def outbid_due(conn: AsyncConnection) -> list[tuple[uuid.UUID, bool]]:
    """Running drops with bids the pass hasn't read, and whether each has a progress row yet."""
    return [(r.id, bool(r.started)) for r in await conn.execute(_DUE)]


async def start_progress(conn: AsyncConnection, drop_id: uuid.UUID) -> None:
    """A drop's progress row at 0, committed on its own before any pass locks it (so an overlapping pass skips
    the drop instead of waiting on an uncommitted insert: concurrency review NIT-1)."""
    await conn.execute(_START, {"d": drop_id})


async def lock_progress(conn: AsyncConnection, drop_id: uuid.UUID) -> int | None:
    """The drop's progress, locked until the transaction ends; None while another pass holds it (or before
    `start_progress`)."""
    value = (await conn.execute(_LOCK, {"d": drop_id})).scalar_one_or_none()
    return None if value is None else int(value)


async def advance(conn: AsyncConnection, drop_id: uuid.UUID, seq: int) -> None:
    await conn.execute(_ADVANCE, {"d": drop_id, "s": seq})


async def running(conn: AsyncConnection, drop_id: uuid.UUID) -> RunningDrop | None:
    row = (await conn.execute(_RUNNING, {"d": drop_id})).first()
    if row is None:
        return None
    return RunningDrop(str(row.status), int(row.last_seq), tuple(int(f) for f in row.fee_ladder_santim))


async def bids(conn: AsyncConnection, drop_id: uuid.UUID, lo: int, hi: int) -> list[SeqBid[uuid.UUID]]:
    rows = await conn.execute(_BIDS, {"d": drop_id, "lo": lo, "hi": hi})
    return [SeqBid(int(r.seq), r.user_id, str(r.handle)) for r in rows]


async def bids_used(
    conn: AsyncConnection, drop_id: uuid.UUID, user_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, int]:
    rows = await conn.execute(_BIDS_USED, {"d": drop_id, "users": list(user_ids)})
    return {r.user_id: int(r.bids_used) for r in rows}


async def bid_handle(conn: AsyncConnection, bid_id: uuid.UUID) -> str | None:
    value = (await conn.execute(_BID_HANDLE, {"b": bid_id})).scalar_one_or_none()
    return None if value is None else str(value)

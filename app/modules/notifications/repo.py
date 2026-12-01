"""SQL for `notifications`, `notice_fanouts` and `notification_cursor` (modules/notifications owns them;
0011). Fixed statements only (bandit B608). No statement here reads or stores a phone number or a message
text."""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection


@dataclass(frozen=True, slots=True)
class NewRow:
    id: uuid.UUID
    user_id: uuid.UUID
    drop_id: uuid.UUID
    kind: str
    channel: str
    ref_id: uuid.UUID
    params: dict[str, Any]
    marketing: bool
    not_before: datetime
    expires_at: datetime
    skip_reason: str | None = None  # SKIPPED at once (the weekly cap): kept so the cap counts are traceable


_INSERT: Final = text(
    "INSERT INTO notifications (id, user_id, drop_id, kind, channel, ref_id, params, marketing, status, "
    "skip_reason, not_before, expires_at) "
    "SELECT * FROM unnest(CAST(:ids AS uuid[]), CAST(:users AS uuid[]), CAST(:drops AS uuid[]), "
    "CAST(:kinds AS text[]), CAST(:channels AS text[]), CAST(:refs AS uuid[]), CAST(:params AS jsonb[]), "
    "CAST(:marketing AS boolean[]), CAST(:statuses AS text[]), CAST(:skips AS text[]), "
    "CAST(:not_before AS timestamptz[]), CAST(:expires AS timestamptz[])) "
    "ON CONFLICT (user_id, kind, channel, ref_id) DO NOTHING"
)
# B25 (0023): a reminder's mark names the start it was for (`notice_fanouts_once`: drop, kind, start), so a
# postponed drop's new start gets its own; every other kind has none and stays once per drop.
_MARK_FANOUT: Final = text(
    "INSERT INTO notice_fanouts (drop_id, kind, start_at) VALUES (:d, :k, :s) ON CONFLICT DO NOTHING "
    "RETURNING drop_id"
)
_FANOUT_DONE: Final = text("SELECT drop_id, kind, start_at FROM notice_fanouts WHERE drop_id = ANY(:ids)")
_MARKETING_COUNTS: Final = text(
    "SELECT user_id, count(*) AS n FROM notifications WHERE marketing AND user_id = ANY(:users) "
    "AND created_at > :since AND status IN ('PENDING','SENT') GROUP BY user_id"
)
# SKIP LOCKED: a second reader gets no row and skips its step instead of waiting (B10 concurrency review M2)
_CURSOR: Final = text("SELECT outbox_id FROM notification_cursor FOR UPDATE SKIP LOCKED")
_SET_CURSOR: Final = text("UPDATE notification_cursor SET outbox_id = :id WHERE outbox_id < :id")
# The sender. A row is due while PENDING, past `not_before`, under its tries and not leased (or its lease ran
# out: a crashed sender). `SKIP LOCKED` lets two senders split the work.
_CLAIM_DUE: Final = text(
    "SELECT id, user_id, drop_id, kind, channel, ref_id, params, marketing, expires_at, tries "
    "FROM notifications WHERE status = 'PENDING' AND not_before <= :now AND tries < :max "
    "AND (lease_until IS NULL OR lease_until <= :now) ORDER BY not_before, id LIMIT :limit "
    "FOR UPDATE SKIP LOCKED"
)
_LEASE: Final = text(
    "UPDATE notifications SET lease_until = :until, lease_token = :token, tries = tries + 1 "
    "WHERE id = ANY(:ids) AND status = 'PENDING'"
)
# A row whose tries ran out (its sends all failed, or were never recorded) ends FAILED instead of being
# leased again forever.
_EXHAUSTED: Final = text(
    "UPDATE notifications SET status = 'FAILED', last_error = 'TooManyTries', lease_until = NULL "
    "WHERE status = 'PENDING' AND tries >= :max AND (lease_until IS NULL OR lease_until <= :now)"
)
# Outcomes are recorded only by the holder of the lease (its token): a pass that outlived its lease can't
# undo or repeat what a later pass did.
_SENT: Final = text(
    "UPDATE notifications SET status = 'SENT', sent_at = :now, provider_ref = :ref, lease_until = NULL "
    "WHERE id = :id AND status = 'PENDING' AND lease_token = :token"
)
_FINISH: Final = text(
    "UPDATE notifications SET status = :status, skip_reason = :skip, last_error = :err, lease_until = NULL "
    "WHERE id = :id AND status = 'PENDING' AND lease_token = :token"
)
_RETRY: Final = text(
    "UPDATE notifications SET not_before = :at, last_error = :err, lease_until = NULL "
    "WHERE id = :id AND status = 'PENDING' AND lease_token = :token"
)


async def insert_rows(conn: AsyncConnection, rows: Sequence[NewRow]) -> int:
    """Insert, skipping any (user, kind, channel, ref) that exists: each notice is queued at most once."""
    if not rows:
        return 0
    params = {
        "ids": [r.id for r in rows],
        "users": [r.user_id for r in rows],
        "drops": [r.drop_id for r in rows],
        "kinds": [r.kind for r in rows],
        "channels": [r.channel for r in rows],
        "refs": [r.ref_id for r in rows],
        "params": [json.dumps(r.params, ensure_ascii=False, sort_keys=True) for r in rows],
        "marketing": [r.marketing for r in rows],
        "statuses": ["PENDING" if r.skip_reason is None else "SKIPPED" for r in rows],
        "skips": [r.skip_reason for r in rows],
        "not_before": [r.not_before for r in rows],
        "expires": [r.expires_at for r in rows],
    }
    return int((await conn.execute(_INSERT, params)).rowcount)


async def mark_fanout(
    conn: AsyncConnection, drop_id: uuid.UUID, kind: str, start_at: datetime | None = None
) -> bool:
    """True when this transaction is the first to mark the fan-out (the caller then queues the rows). A
    reminder passes the start it is for (0023's CHECK: reminders only)."""
    params = {"d": drop_id, "k": kind, "s": start_at}
    return (await conn.execute(_MARK_FANOUT, params)).first() is not None


async def fanouts_done(
    conn: AsyncConnection, drop_ids: list[uuid.UUID]
) -> set[tuple[uuid.UUID, str, datetime | None]]:
    """(drop, kind, start): the start a reminder was for, None for the other kinds."""
    if not drop_ids:
        return set()
    rows = await conn.execute(_FANOUT_DONE, {"ids": drop_ids})
    return {(r.drop_id, str(r.kind), r.start_at) for r in rows}


async def marketing_counts(
    conn: AsyncConnection, user_ids: list[uuid.UUID], since: datetime
) -> dict[uuid.UUID, int]:
    if not user_ids:
        return {}
    rows = await conn.execute(_MARKETING_COUNTS, {"users": user_ids, "since": since})
    return {r.user_id: int(r.n) for r in rows}


async def lock_cursor(conn: AsyncConnection) -> int | None:
    """The cursor, locked until the caller's transaction ends; None while another reader holds it."""
    value = (await conn.execute(_CURSOR)).scalar_one_or_none()
    return None if value is None else int(value)


async def set_cursor(conn: AsyncConnection, outbox_id: int) -> None:
    await conn.execute(_SET_CURSOR, {"id": outbox_id})


async def fail_exhausted(conn: AsyncConnection, now: datetime, max_tries: int) -> int:
    return int((await conn.execute(_EXHAUSTED, {"now": now, "max": max_tries})).rowcount)


async def claim_due(
    conn: AsyncConnection, now: datetime, until: datetime, limit: int, token: uuid.UUID, *, max_tries: int
) -> list[Row[Any]]:
    rows = list((await conn.execute(_CLAIM_DUE, {"now": now, "limit": limit, "max": max_tries})).all())
    if rows:
        await conn.execute(_LEASE, {"ids": [r.id for r in rows], "until": until, "token": token})
    return rows


async def mark_sent(
    conn: AsyncConnection, row_id: uuid.UUID, token: uuid.UUID, now: datetime, provider_ref: str
) -> None:
    await conn.execute(_SENT, {"id": row_id, "token": token, "now": now, "ref": provider_ref[:200]})


async def finish(
    conn: AsyncConnection,
    row_id: uuid.UUID,
    token: uuid.UUID,
    status: str,
    *,
    skip: str | None = None,
    error: str | None = None,
) -> None:
    await conn.execute(_FINISH, {"id": row_id, "token": token, "status": status, "skip": skip, "err": error})


async def retry_at(
    conn: AsyncConnection, row_id: uuid.UUID, token: uuid.UUID, at: datetime, error: str
) -> None:
    await conn.execute(_RETRY, {"id": row_id, "token": token, "at": at, "err": error})

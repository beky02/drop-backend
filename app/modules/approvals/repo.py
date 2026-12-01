"""SQL for `admin_approvals` (modules/approvals owns it). Fixed statements only (bandit B608).

Migration 0005's `guard_admin_approval_write` is the backstop: inserts are PENDING with no approver, stamped
with the DB clock; an update only goes PENDING → APPROVED (by another admin, before `expires_at` on the DB
clock), PENDING → EXPIRED (after it) or PENDING → SUPERSEDED (another request for the command was approved);
nothing else changes, and there is no DELETE. B25 (0023): a postpone's `start_at` (the requested start) is one
of the columns that never change, so the approver applies the start that was asked for.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Final

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

# Every statement returns the whole row, these columns (fixed statements only: bandit B608).
# A request whose time ran out frees its (drop, kind, requester) slot before a new one is inserted.
_EXPIRE_STALE: Final = text(
    "UPDATE admin_approvals SET status = 'EXPIRED' WHERE drop_id = :d AND kind = :k AND status = 'PENDING' "
    "AND expires_at <= :now"
)
# One PENDING request per (drop, kind, requester): one admin (or a stolen token) can't hold the slot for
# everyone, and the same admin's concurrent second request loses on the partial unique index.
_INSERT_COMMAND: Final = text(
    "INSERT INTO admin_approvals (id, kind, drop_id, reason, requested_by, requested_at, expires_at, "
    "start_at) VALUES (:id, :k, :d, :reason, :by, :now, :expires, :start) "
    "ON CONFLICT (drop_id, kind, requested_by) WHERE status = 'PENDING' AND drop_id IS NOT NULL DO NOTHING "
    "RETURNING id, kind, drop_id, user_id, amount_santim, reason, requested_by, requested_at, expires_at, "
    "status, approved_by, approved_at, approval_note, start_at"
)
_INSERT_ADJUSTMENT: Final = text(
    "INSERT INTO admin_approvals (id, kind, user_id, amount_santim, reason, requested_by, requested_at, "
    "expires_at) VALUES (:id, 'ADMIN_ADJUSTMENT', :u, :amount, :reason, :by, :now, :expires) "
    "RETURNING id, kind, drop_id, user_id, amount_santim, reason, requested_by, requested_at, expires_at, "
    "status, approved_by, approved_at, approval_note, start_at"
)
_LOCK: Final = text(
    "SELECT id, kind, drop_id, user_id, amount_santim, reason, requested_by, requested_at, expires_at, "
    "status, approved_by, approved_at, approval_note, start_at FROM admin_approvals WHERE id = :id FOR UPDATE"
)
_APPROVE: Final = text(
    "UPDATE admin_approvals SET status = 'APPROVED', approved_by = :by, approved_at = :now, "
    "approval_note = :note WHERE id = :id AND status = 'PENDING' "
    "RETURNING id, kind, drop_id, user_id, amount_santim, reason, requested_by, requested_at, expires_at, "
    "status, approved_by, approved_at, approval_note, start_at"
)
# Once one request is applied, the other admins' requests for the same command on the drop are set aside: none
# can be approved later and apply a stale intent (a pause approved after a pause and resume).
_SUPERSEDE: Final = text(
    "UPDATE admin_approvals SET status = 'SUPERSEDED' "
    "WHERE drop_id = :d AND kind = :k AND status = 'PENDING' AND id <> :id"
)
_PENDING_FOR_DROPS: Final = text(
    "SELECT id, kind, drop_id, user_id, amount_santim, reason, requested_by, requested_at, expires_at, "
    "status, approved_by, approved_at, approval_note, start_at FROM admin_approvals "
    "WHERE drop_id = ANY(:ids) AND status = 'PENDING' AND expires_at > :now ORDER BY requested_at, id"
)


async def expire_stale(conn: AsyncConnection, drop_id: uuid.UUID, kind: str, now: datetime) -> None:
    await conn.execute(_EXPIRE_STALE, {"d": drop_id, "k": kind, "now": now})


async def insert_command(
    conn: AsyncConnection,
    *,
    approval_id: uuid.UUID,
    kind: str,
    drop_id: uuid.UUID,
    reason: str,
    requested_by: uuid.UUID,
    now: datetime,
    expires_at: datetime,
    start_at: datetime | None,
) -> Row[Any] | None:
    params = {
        "id": approval_id,
        "k": kind,
        "d": drop_id,
        "reason": reason,
        "by": requested_by,
        "now": now,
        "expires": expires_at,
        "start": start_at,
    }
    return (await conn.execute(_INSERT_COMMAND, params)).first()


async def insert_adjustment(
    conn: AsyncConnection,
    *,
    approval_id: uuid.UUID,
    user_id: uuid.UUID,
    amount_santim: int,
    reason: str,
    requested_by: uuid.UUID,
    now: datetime,
    expires_at: datetime,
) -> Row[Any]:
    params = {
        "id": approval_id,
        "u": user_id,
        "amount": amount_santim,
        "reason": reason,
        "by": requested_by,
        "now": now,
        "expires": expires_at,
    }
    return (await conn.execute(_INSERT_ADJUSTMENT, params)).one()


async def lock(conn: AsyncConnection, approval_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_LOCK, {"id": approval_id})).first()


async def approve(
    conn: AsyncConnection, approval_id: uuid.UUID, approved_by: uuid.UUID, note: str, now: datetime
) -> Row[Any] | None:
    params = {"id": approval_id, "by": approved_by, "note": note, "now": now}
    return (await conn.execute(_APPROVE, params)).first()


async def supersede_others(
    conn: AsyncConnection, approval_id: uuid.UUID, drop_id: uuid.UUID, kind: str
) -> int:
    return (await conn.execute(_SUPERSEDE, {"id": approval_id, "d": drop_id, "k": kind})).rowcount


async def pending_for_drops(
    conn: AsyncConnection, drop_ids: list[uuid.UUID], now: datetime
) -> list[Row[Any]]:
    return list((await conn.execute(_PENDING_FOR_DROPS, {"ids": drop_ids, "now": now})).all())

"""SQL for `awards` (modules/awards owns it). Fixed statements only (bandit B608)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Final

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

# `drop_id` is the primary key: a second award for one drop fails (B07 criterion 3, at the DB level too).
_INSERT: Final = text(
    "INSERT INTO awards (drop_id, winner_user_id, winning_bid_id, closed_at, claim_deadline) "
    "VALUES (:d, :u, :b, :closed, :deadline)"
)


async def insert(
    conn: AsyncConnection,
    drop_id: uuid.UUID,
    winner_user_id: uuid.UUID,
    winning_bid_id: uuid.UUID,
    closed_at: datetime,
    claim_deadline: datetime,
) -> None:
    params = {
        "d": drop_id,
        "u": winner_user_id,
        "b": winning_bid_id,
        "closed": closed_at,
        "deadline": claim_deadline,
    }
    await conn.execute(_INSERT, params)


# ---------------------------------------------------------------- B10: the claim flow
# Unlocked: an award never changes its winner or deadline (0011 `awards_guard`), so a read is enough to decide
# who may ask about it, before any lock is taken (a non-winner never locks anything).
_GET: Final = text(
    "SELECT drop_id, winner_user_id, winning_bid_id, closed_at, claim_deadline, fulfilment_status "
    "FROM awards WHERE drop_id = :d"
)
_LOCK: Final = text(
    "SELECT drop_id, winner_user_id, winning_bid_id, closed_at, claim_deadline, fulfilment_status "
    "FROM awards WHERE drop_id = :d FOR UPDATE"
)
_GET_MANY: Final = text(
    "SELECT drop_id, winner_user_id, winning_bid_id, closed_at, claim_deadline, fulfilment_status "
    "FROM awards WHERE drop_id = ANY(:ids)"
)
_SET_STATUS: Final = text(
    "UPDATE awards SET fulfilment_status = :s WHERE drop_id = :d AND fulfilment_status = :old"
)
_DUE_UNCLAIMED: Final = text(
    "SELECT drop_id FROM awards WHERE fulfilment_status = 'UNCLAIMED' AND claim_deadline <= :now "
    "ORDER BY claim_deadline LIMIT :limit"
)


async def get(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_GET, {"d": drop_id})).first()


async def lock(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_LOCK, {"d": drop_id})).first()


async def get_many(conn: AsyncConnection, drop_ids: list[uuid.UUID]) -> list[Row[Any]]:
    return list((await conn.execute(_GET_MANY, {"ids": drop_ids})).all())


async def set_status(conn: AsyncConnection, drop_id: uuid.UUID, old: str, new: str) -> bool:
    return (await conn.execute(_SET_STATUS, {"d": drop_id, "old": old, "s": new})).rowcount == 1


async def due_unclaimed(conn: AsyncConnection, now: datetime, limit: int) -> list[uuid.UUID]:
    return [r.drop_id for r in await conn.execute(_DUE_UNCLAIMED, {"now": now, "limit": limit})]

"""SQL for `awards` (modules/awards owns it). Fixed statements only (bandit B608)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Final

from sqlalchemy import text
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

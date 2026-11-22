"""What a wallet history line says about a bid (B09): its drop and its number."""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

_LABELS: Final = text("SELECT id, drop_id, bid_number FROM bids WHERE id = ANY(:ids) AND user_id = :u")


@dataclass(frozen=True, slots=True)
class BidLabel:
    drop_id: uuid.UUID
    bid_number: int


async def bid_labels(
    conn: AsyncConnection, user_id: uuid.UUID, bid_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, BidLabel]:
    """The user's own bids among `bid_ids`. Unknown ids and other users' bids are left out."""
    if not bid_ids:
        return {}
    rows = await conn.execute(_LABELS, {"ids": list(bid_ids), "u": user_id})
    return {r.id: BidLabel(r.drop_id, int(r.bid_number)) for r in rows}

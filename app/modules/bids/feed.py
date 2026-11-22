"""What the live gateway reads from `bids` (B08): the last bids of a drop for a snapshot.

Unlocked, inside the gateway's REPEATABLE READ snapshot. `handle` is the hashed snapshot of the bidder's
handle (B02 C9), the one every `bid` event showed. Fixed statements only (bandit B608).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

RECENT_LIMIT: Final = 20  # TDD §6.2: "last 20 bids"; the WS schema caps snapshot.recentBids at 20
# UNIQUE (drop_id, seq) serves this: the newest first, read backwards.
_RECENT: Final = text(
    "SELECT seq, user_id, handle, accepted_at FROM bids WHERE drop_id = :d ORDER BY seq DESC LIMIT :n"
)


@dataclass(frozen=True, slots=True)
class RecentBid:
    seq: int
    user_id: uuid.UUID
    handle: str
    accepted_at: datetime


async def recent_bids(
    conn: AsyncConnection, drop_id: uuid.UUID, limit: int = RECENT_LIMIT
) -> list[RecentBid]:
    """The drop's last `limit` bids, oldest first (ascending seq, like the public log)."""
    if not 1 <= limit <= RECENT_LIMIT:
        raise ValueError(f"limit must be between 1 and {RECENT_LIMIT}")
    rows = (await conn.execute(_RECENT, {"d": drop_id, "n": limit})).all()
    return [RecentBid(int(r.seq), r.user_id, r.handle, r.accepted_at) for r in reversed(rows)]

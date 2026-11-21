"""Awards (TDD §4 `awards`, §5.3). B07 writes the award when the engine closes a drop with bids; B10 builds
the claim flow on it (UNCLAIMED → … → FULFILLED / FORFEITED).

`create_award` runs inside the close transaction, under the drop's `FOR UPDATE`, after the drop row was moved
to AWARDED. The winner is the bidder of the bid with `seq = drops.last_seq` (the `award_winner_wrong`
invariant checks it nightly); the claim deadline is `closed_at` + 14 days (PRD §4.5).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.clock import from_ms, to_ms
from app.core.lifecycle import claim_deadline_ms
from app.modules.awards import repo


@dataclass(frozen=True, slots=True)
class Award:
    drop_id: uuid.UUID
    winner_user_id: uuid.UUID
    winning_bid_id: uuid.UUID
    closed_at: datetime
    claim_deadline: datetime


async def create_award(
    conn: AsyncConnection,
    drop_id: uuid.UUID,
    winner_user_id: uuid.UUID,
    winning_bid_id: uuid.UUID,
    closed_at: datetime,
) -> Award:
    """The award of a closed drop (one per drop: `awards.drop_id` is the primary key)."""
    award = Award(
        drop_id, winner_user_id, winning_bid_id, closed_at, from_ms(claim_deadline_ms(to_ms(closed_at)))
    )
    await repo.insert(conn, drop_id, winner_user_id, winning_bid_id, closed_at, award.claim_deadline)
    return award

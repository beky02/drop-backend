"""Awards (TDD §4 `awards`, §5.3). B07 writes the award when the engine closes a drop with bids; B10 builds
the claim flow on it (UNCLAIMED → … → FULFILLED / FORFEITED).

`create_award` runs inside the close transaction, under the drop's `FOR UPDATE`, after the drop row was moved
to AWARDED. The winner is the bidder of the bid with `seq = drops.last_seq` (the `award_winner_wrong`
invariant checks it nightly); the claim deadline is `closed_at` + 14 days (PRD §4.5).
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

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


# ---------------------------------------------------------------- B10: the claim flow and the award
@dataclass(frozen=True, slots=True)
class AwardState:
    """An award as the claim flow sees it. `fulfilment_status`: UNCLAIMED, CLAIMED, FULFILLED or FORFEITED
    (`core.claims.award_status_for`; 0011's CHECK and `awards_guard`). `show_delivery_photo` (B23c, 0022): the
    winner's photo consent (`Claim.showDeliveryPhoto`)."""

    drop_id: uuid.UUID
    winner_user_id: uuid.UUID
    winning_bid_id: uuid.UUID
    closed_at: datetime
    claim_deadline: datetime
    fulfilment_status: str
    show_delivery_photo: bool


def _state(row: Any) -> AwardState:
    return AwardState(
        row.drop_id,
        row.winner_user_id,
        row.winning_bid_id,
        row.closed_at,
        row.claim_deadline,
        str(row.fulfilment_status),
        bool(row.show_delivery_photo),
    )


async def get_award(conn: AsyncConnection, drop_id: uuid.UUID) -> AwardState | None:
    """Unlocked. The winner and the deadline never change, so this decides who may ask about the award."""
    row = await repo.get(conn, drop_id)
    return None if row is None else _state(row)


async def lock_award(conn: AsyncConnection, drop_id: uuid.UUID) -> AwardState | None:
    """`FOR UPDATE`, after the drop's lock (lock order: drop → award → claim)."""
    row = await repo.lock(conn, drop_id)
    return None if row is None else _state(row)


async def awards_of(conn: AsyncConnection, drop_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, AwardState]:
    if not drop_ids:
        return {}
    return {r.drop_id: _state(r) for r in await repo.get_many(conn, sorted(set(drop_ids)))}


async def set_fulfilment(conn: AsyncConnection, award: AwardState, status: str) -> AwardState:
    """Move a locked award to `status` (no-op when it is already there)."""
    if status == award.fulfilment_status:
        return award
    if not await repo.set_status(conn, award.drop_id, award.fulfilment_status, status):
        raise RuntimeError("the award changed under its lock")  # pragma: no cover - locked by the caller
    return replace(award, fulfilment_status=status)


async def set_photo_consent(conn: AsyncConnection, award: AwardState, show: bool) -> AwardState:
    """B23c: the winner's photo consent on a locked award (`lock_award`), in either direction, at any time
    (no-op when it already is `show`)."""
    if show == award.show_delivery_photo:
        return award
    if not await repo.set_photo_consent(conn, award.drop_id, show):
        raise RuntimeError("the award vanished under its lock")  # pragma: no cover - locked by the caller
    return replace(award, show_delivery_photo=show)


async def set_public_photo(conn: AsyncConnection, award: AwardState, url: str) -> None:
    """B23c: the call desk's publishable delivery photo (`publicPhotoUrl`) on a locked award that the same
    transaction made FULFILLED (the delivery). Set once (0022's CHECK and guard); stored, never read back
    here: B23f re-encodes and publishes it, only while the winner consents."""
    if not await repo.set_public_photo(conn, award.drop_id, url):
        raise RuntimeError("the award isn't FULFILLED or already has its photo")  # pragma: no cover - caller


async def unclaimed_past_deadline(
    conn: AsyncConnection, now: datetime, *, limit: int = 100
) -> list[uuid.UUID]:
    """Awards nobody claimed whose deadline has passed (the 14-day job; plan D1)."""
    return await repo.due_unclaimed(conn, now, limit)

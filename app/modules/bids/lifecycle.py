"""What the drop lifecycle reads from `bids` (B07): the winning bid at the close, the bids a cancel refunds,
and the last bid's time a pause starts from (B21b: the drop's time, `core.clock.bid_now`'s floor).

All run under the caller's drop `FOR UPDATE`, so no bid can be added while they read. Fixed statements only
(bandit B608).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.money import Santim

_WINNING: Final = text("SELECT id, user_id, handle, hash FROM bids WHERE drop_id = :d AND seq = :seq")
_ACCEPTED_AT: Final = text("SELECT accepted_at FROM bids WHERE drop_id = :d AND seq = :seq")
_FOR_REFUND: Final = text(
    "SELECT id, user_id, paid_with, ledger_entry_id, fee_santim, accepted_at FROM bids "
    "WHERE drop_id = :d ORDER BY user_id, seq"
)


@dataclass(frozen=True, slots=True)
class WinningBid:
    """The bid with `seq = drops.last_seq` (TDD §5.3: the last valid bid wins). `handle` is the hashed
    snapshot (B02 C9), the one shown as `closed.winnerHandle`."""

    id: uuid.UUID
    user_id: uuid.UUID
    handle: str
    hash: bytes


@dataclass(frozen=True, slots=True)
class BidForRefund:
    """A bid of a cancelled drop. BALANCE bids are refunded through their `BID_DEBIT`; a FREE_TOKEN bid (only
    in data from before B18a) moved no money and gets nothing back. `accepted_at` is when the fee was charged
    to the spend limits."""

    id: uuid.UUID
    user_id: uuid.UUID
    paid_with: Literal["BALANCE", "FREE_TOKEN"]
    ledger_entry_id: uuid.UUID | None
    fee_santim: Santim
    accepted_at: datetime


async def winning_bid(conn: AsyncConnection, drop_id: uuid.UUID, seq: int) -> WinningBid:
    row = (await conn.execute(_WINNING, {"d": drop_id, "seq": seq})).first()
    if row is None:  # drops.last_seq points at a bid that isn't there: the drop_head_mismatch invariant
        raise RuntimeError("the drop's last_seq has no bid")
    return WinningBid(row.id, row.user_id, str(row.handle), bytes(row.hash))


async def bid_accepted_at(conn: AsyncConnection, drop_id: uuid.UUID, seq: int) -> datetime:
    """The `accepted_at` of the drop's bid `seq` (one row on `UNIQUE (drop_id, seq)`). A pause passes
    `drops.last_seq` (B21b): the floor of the drop's time, as a bid's (B15)."""
    row = (await conn.execute(_ACCEPTED_AT, {"d": drop_id, "seq": seq})).first()
    if row is None:  # drops.last_seq points at a bid that isn't there: the drop_head_mismatch invariant
        raise RuntimeError("the drop's last_seq has no bid")
    accepted: datetime = row.accepted_at
    return accepted


async def bids_for_refund(conn: AsyncConnection, drop_id: uuid.UUID) -> list[BidForRefund]:
    """Every bid of the drop, by user then seq."""
    return [
        BidForRefund(
            id=r.id,
            user_id=r.user_id,
            paid_with=r.paid_with,
            ledger_entry_id=r.ledger_entry_id,
            fee_santim=Santim(int(r.fee_santim)),
            accepted_at=r.accepted_at,
        )
        for r in await conn.execute(_FOR_REFUND, {"d": drop_id})
    ]

"""Contract schemas `JoinResult` and `MyDropState` (openapi 0.3.0; `maxBids`: B20a; `bids`, `MyBidReceipt`:
B23b), and the join's optional body (B20b: the entry-fee tick)."""

from __future__ import annotations

import uuid
from typing import Literal

from app.modules.registrations.service import BidReceipt, MyDrop
from app.shared.schemas import AckTrue, ApiInput, ApiModel, UtcMs


class JoinIn(ApiInput):
    """B20b: `{acknowledgeNonRefundable: true}`, exactly: `false`, `1`, `1.0` or `"true"` is 422."""

    acknowledge_non_refundable: AckTrue


class JoinResultOut(ApiModel):
    drop_id: uuid.UUID
    entry_fee_santim: int
    balance_after_santim: int
    registered_at: UtcMs


class MyBidReceiptOut(ApiModel):
    """B23b: `MyBidReceipt`, exact (the contract's `additionalProperties: false`)."""

    bid_id: uuid.UUID
    seq: int
    bid_number: int
    fee_santim: int
    paid_with: Literal["BALANCE", "FREE_TOKEN"]
    accepted_at: UtcMs

    @classmethod
    def of(cls, receipt: BidReceipt) -> MyBidReceiptOut:
        return cls(
            bid_id=receipt.bid_id,
            seq=receipt.seq,
            bid_number=receipt.bid_number,
            fee_santim=int(receipt.fee_santim),
            paid_with=receipt.paid_with,
            accepted_at=receipt.accepted_at,
        )


class MyDropStateOut(ApiModel):
    is_registered: bool
    entry_paid_santim: int
    bids_used: int
    spent_santim: int
    next_bid_number: int | None
    next_fee_santim: int | None
    is_leader: bool
    max_bids: int
    bids: list[MyBidReceiptOut]  # B23b: required, `[]` when there are none

    @classmethod
    def of(cls, mine: MyDrop) -> MyDropStateOut:
        state = mine.state
        return cls(
            is_registered=state.is_registered,
            entry_paid_santim=state.entry_paid_santim,
            bids_used=state.bids_used,
            spent_santim=state.spent_santim,
            next_bid_number=state.next_bid_number,
            next_fee_santim=state.next_fee_santim,
            is_leader=state.is_leader,
            max_bids=state.max_bids,
            bids=[MyBidReceiptOut.of(r) for r in mine.bids],
        )

"""Contract schemas `JoinResult` and `MyDropState` (openapi 0.3.0; `maxBids`: B20a), and the join's optional
body (B20b: the entry-fee tick)."""

from __future__ import annotations

import uuid
from typing import Literal

from app.modules.registrations.service import MyState
from app.shared.schemas import ApiInput, ApiModel, UtcMs


class JoinIn(ApiInput):
    """B20b: `{acknowledgeNonRefundable: true}`, exactly (strict: `1` or `"true"` is 422, `false` too)."""

    acknowledge_non_refundable: Literal[True]


class JoinResultOut(ApiModel):
    drop_id: uuid.UUID
    entry_fee_santim: int
    balance_after_santim: int
    registered_at: UtcMs


class MyDropStateOut(ApiModel):
    is_registered: bool
    entry_paid_santim: int
    bids_used: int
    spent_santim: int
    next_bid_number: int | None
    next_fee_santim: int | None
    is_leader: bool
    max_bids: int

    @classmethod
    def of(cls, state: MyState) -> MyDropStateOut:
        return cls(
            is_registered=state.is_registered,
            entry_paid_santim=state.entry_paid_santim,
            bids_used=state.bids_used,
            spent_santim=state.spent_santim,
            next_bid_number=state.next_bid_number,
            next_fee_santim=state.next_fee_santim,
            is_leader=state.is_leader,
            max_bids=state.max_bids,
        )

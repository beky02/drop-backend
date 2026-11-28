"""Contract schemas `JoinResult` and `MyDropState` (openapi 0.3.0; `maxBids`: B20a), and the join's optional
body (B20b: the entry-fee tick)."""

from __future__ import annotations

import uuid
from typing import Annotated

from pydantic import AfterValidator, StrictBool, WithJsonSchema

from app.modules.registrations.service import MyState
from app.shared.schemas import ApiInput, ApiModel, UtcMs


def _true(value: bool) -> bool:
    if value is not True:
        raise ValueError("must be true")
    return value


# A strict boolean that must be true: `Literal[True]` would take `1` and `1.0` (they equal True in Python, so
# pydantic's literal check matches them even in strict mode).
AckTrue = Annotated[StrictBool, AfterValidator(_true), WithJsonSchema({"type": "boolean", "const": True})]


class JoinIn(ApiInput):
    """B20b: `{acknowledgeNonRefundable: true}`, exactly: `false`, `1`, `1.0` or `"true"` is 422."""

    acknowledge_non_refundable: AckTrue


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

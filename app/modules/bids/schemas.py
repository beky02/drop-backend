"""Contract schemas `BidRequest` and `BidAccepted` (openapi 0.4.0)."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import Field

from app.core.fees import MAX_BIDS
from app.shared.schemas import ApiInput, ApiModel, UtcMs


class BidIn(ApiInput):
    """Exact and strict: `expectedBidNumber` 1–10 as a JSON integer, `useFreeToken` a JSON boolean."""

    expected_bid_number: int = Field(ge=1, le=MAX_BIDS)
    use_free_token: bool


class BidAcceptedOut(ApiModel):
    """For the generated schema only: the route returns the stored body (`service.accepted_body`)."""

    bid_id: uuid.UUID
    seq: int
    bid_number: int
    fee_santim: int
    paid_with: Literal["BALANCE", "FREE_TOKEN"]
    accepted_at: UtcMs
    deadline_at: UtcMs
    balance_after_santim: int

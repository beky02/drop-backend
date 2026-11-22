"""Contract schema `TopupOrder` and its request body (openapi 0.8.0)."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import Field

from app.core.payments import MAX_TOPUP_SANTIM, MIN_AMOUNT_SANTIM, OrderState
from app.shared.schemas import ApiInput, ApiModel, UtcMs


class TopupIn(ApiInput):
    amount_santim: int = Field(ge=MIN_AMOUNT_SANTIM, le=MAX_TOPUP_SANTIM)


class TopupOrderOut(ApiModel):
    id: uuid.UUID
    amount_santim: int
    status: OrderState
    payable_until: UtcMs
    telebirr_payload: dict[str, str] | None
    balance_after_santim: int | None
    not_credited_reason: Literal["BALANCE_CAP"] | None

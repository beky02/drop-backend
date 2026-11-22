"""Contract schemas `TopupOrder`, `WalletReturn` and the two request bodies (openapi 0.7.0)."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import Field

from app.core.payments import (
    MAX_RETURN_SANTIM,
    MAX_TOPUP_SANTIM,
    MIN_AMOUNT_SANTIM,
    MIN_RETURN_SANTIM,
    OrderState,
    ReturnStatus,
)
from app.shared.schemas import ApiInput, ApiModel, UtcMs


class TopupIn(ApiInput):
    amount_santim: int = Field(ge=MIN_AMOUNT_SANTIM, le=MAX_TOPUP_SANTIM)


class ReturnIn(ApiInput):
    # under 100 only the last remainder: judged under the wallet lock (review R7)
    amount_santim: int = Field(ge=MIN_RETURN_SANTIM, le=MAX_RETURN_SANTIM)


class TopupOrderOut(ApiModel):
    id: uuid.UUID
    amount_santim: int
    status: OrderState
    payable_until: UtcMs
    telebirr_payload: dict[str, str] | None
    balance_after_santim: int | None
    not_credited_reason: Literal["BALANCE_CAP"] | None


class ReturnAcceptedOut(ApiModel):
    return_id: uuid.UUID
    status: ReturnStatus


class WalletReturnOut(ApiModel):
    return_id: uuid.UUID
    status: ReturnStatus
    amount_santim: int
    returned_santim: int
    reversed_santim: int

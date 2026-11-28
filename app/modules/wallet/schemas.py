"""Contract schemas `Wallet` and `LedgerEntry` (openapi 0.9.1; B24: 0.13.12)."""

from __future__ import annotations

import uuid

from pydantic import Field

from app.core import drop_codes
from app.core.ledger_labels import REFERENCE_PATTERN, LedgerGroup
from app.modules.wallet.service import LedgerType
from app.shared.schemas import ApiModel, UtcMs


class WalletOut(ApiModel):
    balance_santim: int
    balance_cap_santim: int
    free_tokens: int
    today_spent_santim: int
    daily_limit_santim: int
    waiting_topup_santim: int = Field(ge=0)
    topup_room_santim: int = Field(ge=0)


class LedgerEntryOut(ApiModel):
    id: uuid.UUID
    type: LedgerType
    amount_santim: int
    balance_after_santim: int
    created_at: UtcMs
    label: str
    drop_id: uuid.UUID | None
    group: LedgerGroup
    reference: str = Field(pattern=REFERENCE_PATTERN)
    drop_code: str | None = Field(pattern=drop_codes.PATTERN.pattern)
    product_name: str | None
    bid_number: int | None = Field(ge=1, le=10)


class LedgerPageOut(ApiModel):
    items: list[LedgerEntryOut]
    next_cursor: str | None

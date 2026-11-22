"""Contract schemas `Wallet` and `LedgerEntry` (openapi 0.8.0)."""

from __future__ import annotations

import uuid

from app.modules.wallet.service import LedgerType
from app.shared.schemas import ApiModel, UtcMs


class WalletOut(ApiModel):
    balance_santim: int
    balance_cap_santim: int
    free_tokens: int
    today_spent_santim: int
    daily_limit_santim: int
    waiting_topup_santim: int
    topup_room_santim: int


class LedgerEntryOut(ApiModel):
    id: uuid.UUID
    type: LedgerType
    amount_santim: int
    balance_after_santim: int
    created_at: UtcMs
    label: str
    drop_id: uuid.UUID | None


class LedgerPageOut(ApiModel):
    items: list[LedgerEntryOut]
    next_cursor: str | None

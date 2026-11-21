"""Public API of modules/limits. Other modules import only this file (and `events.py`)."""

from __future__ import annotations

from app.core.limits import DEFAULT_DAILY_LIMIT_SANTIM, DEFAULT_MONTHLY_LIMIT_SANTIM
from app.modules.limits.schemas import LimitsOut
from app.modules.limits.service import (
    BidLimits,
    EffectiveLimits,
    LimitsAudit,
    LimitsView,
    SpendSnapshot,
    assert_can_play,
    change_limits,
    charge_counters,
    effective_limits,
    give_back_counters,
    limits_view,
    lock_limits,
    read_for_bid,
    restricted_user_ids,
    spent_now,
    take_break,
)

__all__ = [
    "DEFAULT_DAILY_LIMIT_SANTIM",
    "DEFAULT_MONTHLY_LIMIT_SANTIM",
    "BidLimits",
    "EffectiveLimits",
    "LimitsAudit",
    "LimitsOut",
    "LimitsView",
    "SpendSnapshot",
    "assert_can_play",
    "change_limits",
    "charge_counters",
    "effective_limits",
    "give_back_counters",
    "limits_view",
    "lock_limits",
    "read_for_bid",
    "restricted_user_ids",
    "spent_now",
    "take_break",
]

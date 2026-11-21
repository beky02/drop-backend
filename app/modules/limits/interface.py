"""Public API of modules/limits. Other modules import only this file (and `events.py`)."""

from __future__ import annotations

from app.core.limits import DEFAULT_DAILY_LIMIT_SANTIM, DEFAULT_MONTHLY_LIMIT_SANTIM
from app.modules.limits.schemas import LimitsOut
from app.modules.limits.service import (
    EffectiveLimits,
    LimitsAudit,
    LimitsView,
    SpendSnapshot,
    assert_can_play,
    change_limits,
    charge_counters,
    effective_limits,
    limits_view,
    lock_limits,
    restricted_user_ids,
    take_break,
)

__all__ = [
    "DEFAULT_DAILY_LIMIT_SANTIM",
    "DEFAULT_MONTHLY_LIMIT_SANTIM",
    "EffectiveLimits",
    "LimitsAudit",
    "LimitsOut",
    "LimitsView",
    "SpendSnapshot",
    "assert_can_play",
    "change_limits",
    "charge_counters",
    "effective_limits",
    "limits_view",
    "lock_limits",
    "restricted_user_ids",
    "take_break",
]

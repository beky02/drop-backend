"""Spend limits (TDD §3.4, §4 `spend_counters`, §5.2, §5.5). Entry fees and bid fees both count.

`charge_counters` runs inside the caller's transaction, after the wallet lock (lock order drop →
registration → wallet → **spend_counters**). It locks the day and month rows, applies
`core.limits.limit_check` to the counters **before** the charge, and then adds the charge. On rejection it
raises `ProblemError(LIMIT_REACHED_DAILY | LIMIT_REACHED_MONTHLY, 409)`; the caller's transaction rolls back,
so nothing it wrote survives (including counter rows it created).

Effective limits: `user_limits` (defaults if the user has no row). A pending raise counts once
`pending_effective_at <= now` (raises wait 24 h; lowering is written straight to the live columns by B04).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.clock import require_aware
from app.core.limits import addis_day_key, addis_month_key, limit_check
from app.core.money import Santim, require_int
from app.modules.limits import repo
from app.shared.errors import ErrorCode, ProblemError

DEFAULT_DAILY_LIMIT_SANTIM: Final = Santim(30_000)  # TDD §4 user_limits defaults
DEFAULT_MONTHLY_LIMIT_SANTIM: Final = Santim(200_000)


@dataclass(frozen=True, slots=True)
class EffectiveLimits:
    daily_limit_santim: Santim
    monthly_limit_santim: Santim


@dataclass(frozen=True, slots=True)
class SpendSnapshot:
    """Counters after the charge, for the private `you` event (`todaySpent`, `dailyLimit`)."""

    today_spent_santim: Santim
    daily_limit_santim: Santim
    month_spent_santim: Santim
    monthly_limit_santim: Santim


async def effective_limits(conn: AsyncConnection, user_id: uuid.UUID, now: datetime) -> EffectiveLimits:
    require_aware(now)
    row = await repo.read_limits(conn, user_id)
    if row is None:
        return EffectiveLimits(DEFAULT_DAILY_LIMIT_SANTIM, DEFAULT_MONTHLY_LIMIT_SANTIM)
    daily, monthly, p_daily, p_monthly, effective_at = row
    if effective_at is not None and effective_at <= now:
        daily = daily if p_daily is None else p_daily
        monthly = monthly if p_monthly is None else p_monthly
    return EffectiveLimits(Santim(daily), Santim(monthly))


async def charge_counters(
    conn: AsyncConnection, user_id: uuid.UUID, amount: Santim, now: datetime
) -> SpendSnapshot:
    """Charge `amount` (> 0) to today's and this month's counters, or raise LIMIT_REACHED_*.

    `now` must be the database clock (`db_now(conn)`), read in this transaction.
    """
    value = require_int(amount, "amount")
    if value <= 0:
        raise ValueError("amount must be > 0 santim")
    require_aware(now)
    limits = await effective_limits(conn, user_id, now)
    day, month = addis_day_key(now), addis_month_key(now)
    counters = await repo.lock_counters(conn, user_id, day, month)
    today, this_month = Santim(counters[day]), Santim(counters[month])
    verdict = limit_check(
        limits.daily_limit_santim, today, limits.monthly_limit_santim, this_month, Santim(value)
    )
    if verdict != "OK":
        raise ProblemError(ErrorCode(verdict), 409)
    await repo.add_spent(conn, user_id, day, month, value)
    return SpendSnapshot(
        today_spent_santim=Santim(today + value),
        daily_limit_santim=limits.daily_limit_santim,
        month_spent_santim=Santim(this_month + value),
        monthly_limit_santim=limits.monthly_limit_santim,
    )

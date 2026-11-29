"""Spend limits (TDD §3.4, §4 `spend_counters`, §5.2, §5.5). Entry fees and bid fees both count.

`charge_counters` runs inside the caller's transaction, after the wallet lock (lock order drop →
registration → wallet → **spend_counters**). One statement locks (creating if missing) the day and month rows
and adds the charge (B06: one round trip under the drop lock); `core.limits.limit_check` then judges the
counters **before** the charge. On rejection it gives the charge back and raises `ProblemError(
LIMIT_REACHED_DAILY | LIMIT_REACHED_MONTHLY, 409)`: nothing is charged even if the caller commits, and a
rolled-back caller leaves no rows at all. The happy path is one round trip.

Effective limits: `user_limits` (defaults if the user has no row). A pending raise counts once
`pending_effective_at <= now` (raises wait 24 h; lowering is written straight to the live columns by B04).

**Safer play off** (B20c, ADR-021 §3; `SAFER_PLAY_ENABLED`, a deployment setting the routers read and pass
down as `safer_play`): the spend is charged exactly the same, but no limit is judged (never
`LIMIT_REACHED_*`), and a break stops nothing (never `ON_BREAK`); an exclusion set by DROP operations
(`EXCLUDED`) still does. Every `safer_play` keyword defaults to True, the protective side: a caller that
doesn't pass the setting checks everything (the top-up's play gate keeps `ON_BREAK` that way, plan D4).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.breaks import BreakDuration, extend_break
from app.core.clock import require_aware
from app.core.hashchain import iso_ms
from app.core.limits import (
    DEFAULT_DAILY_LIMIT_SANTIM,
    DEFAULT_MONTHLY_LIMIT_SANTIM,
    LimitState,
    addis_day_key,
    addis_month_key,
    apply_limit_change,
    limit_check,
    settle,
)
from app.core.money import Santim, require_int
from app.modules.limits import repo
from app.shared.errors import ErrorCode, ProblemError
from app.shared.logging import get_logger

log = get_logger(__name__)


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
    live = settle(LimitState(Santim(daily), Santim(monthly), _s(p_daily), _s(p_monthly), effective_at), now)
    return EffectiveLimits(live.daily, live.monthly)


def _s(value: int | None) -> Santim | None:
    return None if value is None else Santim(value)


async def charge_counters(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    amount: Santim,
    now: datetime,
    *,
    limits: EffectiveLimits | None = None,
    safer_play: bool = True,
) -> SpendSnapshot:
    """Charge `amount` (> 0) to today's and this month's counters, or raise LIMIT_REACHED_*.

    `now` must be the database clock (`db_now(conn)`), read in this transaction. `limits` (B06): the effective
    limits the caller already read (`BidLimits.effective(now)`), else they are read here.

    One statement locks (creating if missing) both rows and adds the charge; `core.limits.limit_check` then
    judges the counters **before** it. On a breach the charge is given back (same transaction, same locks)
    before the error is raised, so nothing is charged even if the caller catches it and commits (rows the
    charge created stay, at 0). `safer_play` False (B20c): the same charge, check and snapshot, but the
    verdict refuses nothing: the spend is counted and never refused.
    """
    value = require_int(amount, "amount")
    if value <= 0:
        raise ValueError("amount must be > 0 santim")
    require_aware(now)
    if limits is None:
        limits = await effective_limits(conn, user_id, now)
    day, month = addis_day_key(now), addis_month_key(now)
    after = await repo.charge(conn, user_id, day, month, value)
    today, this_month = Santim(after[day] - value), Santim(after[month] - value)
    # judged either way (its input checks still run: a negative counter raises), refused only while safer
    # play is on (B20c: off, counted and never refused)
    verdict = limit_check(
        limits.daily_limit_santim, today, limits.monthly_limit_santim, this_month, Santim(value)
    )
    if (
        safer_play and verdict != "OK"
    ):  # give it back first: a caller that catches this and commits isn't charged
        await repo.uncharge(conn, user_id, day, month, value)
        raise ProblemError(ErrorCode(verdict), 409)
    return SpendSnapshot(
        today_spent_santim=Santim(today + value),
        daily_limit_santim=limits.daily_limit_santim,
        month_spent_santim=Santim(this_month + value),
        monthly_limit_santim=limits.monthly_limit_santim,
    )


async def give_back_counters(
    conn: AsyncConnection, user_id: uuid.UUID, amount: Santim, charged_at: datetime
) -> None:
    """B07 plan D4 (B03 K7): a refunded bid or entry fee gives its spend-limit room back, on the Addis day
    and month it was charged to (`charged_at` = the `now` the charge used: a bid's `accepted_at`, a
    registration's `registered_at`). Runs after the wallet lock, like `charge_counters`. Only
    `wallet.refund_spend` calls it."""
    value = require_int(amount, "amount")
    if value <= 0:
        raise ValueError("amount must be > 0 santim")
    require_aware(charged_at)
    found = await repo.give_back(conn, user_id, addis_day_key(charged_at), addis_month_key(charged_at), value)
    if len(found) != 2:  # a charge always creates both rows; ids and counts only (rule 11)
        log.warning("limits.give_back_missing_counter", user_id=str(user_id), rows=len(found))
    clipped = sorted(period for period, before in found if before < value)
    if clipped:  # the counter held less than the refund: floored at 0 (someone else changed it)
        log.warning("limits.give_back_clipped", user_id=str(user_id), periods=clipped)


# ---------------------------------------------------------------- B04: settings, breaks, play gate
@dataclass(frozen=True, slots=True)
class LimitsView:
    """What `/me` and `PUT /me/limits` show: live limits (a matured raise folded in), pending raise, spend."""

    limits: LimitState
    today_spent_santim: Santim
    month_spent_santim: Santim
    break_until: datetime | None  # only while it is in the future
    excluded_until: datetime | None


@dataclass(frozen=True, slots=True)
class LimitsAudit:
    action: str
    user_id: uuid.UUID
    data: dict[str, Any]


def _active(until: datetime | None, now: datetime) -> datetime | None:
    return until if until is not None and until > now else None


def _state(row: Any) -> LimitState:
    return LimitState(
        Santim(int(row.daily_limit_santim)),
        Santim(int(row.monthly_limit_santim)),
        _s(row.pending_daily_limit_santim),
        _s(row.pending_monthly_limit_santim),
        row.pending_effective_at,
    )


async def spent_now(conn: AsyncConnection, user_id: uuid.UUID, now: datetime) -> tuple[Santim, Santim]:
    """Today's and this month's spend at `now` (Addis periods), without a lock (B06: a token bid's `you`)."""
    require_aware(now)
    day, month = addis_day_key(now), addis_month_key(now)
    counters = await repo.read_counters(conn, user_id, day, month)
    return Santim(counters.get(day, 0)), Santim(counters.get(month, 0))


async def limits_view(conn: AsyncConnection, user_id: uuid.UUID, now: datetime) -> LimitsView:
    """Read-only. `now` is the DB clock. Users without a `user_limits` row see the defaults."""
    require_aware(now)
    row = await repo.read_limits(conn, user_id)
    if row is None:
        state = LimitState(DEFAULT_DAILY_LIMIT_SANTIM, DEFAULT_MONTHLY_LIMIT_SANTIM)
    else:
        daily, monthly, p_daily, p_monthly, effective_at = row
        state = settle(
            LimitState(Santim(daily), Santim(monthly), _s(p_daily), _s(p_monthly), effective_at), now
        )
    day, month = addis_day_key(now), addis_month_key(now)
    counters = await repo.read_counters(conn, user_id, day, month)
    break_until, excluded_until = await repo.read_restrictions(conn, user_id)
    return LimitsView(
        limits=state,
        today_spent_santim=Santim(counters.get(day, 0)),
        month_spent_santim=Santim(counters.get(month, 0)),
        break_until=_active(break_until, now),
        excluded_until=_active(excluded_until, now),
    )


async def lock_limits(conn: AsyncConnection, user_id: uuid.UUID) -> None:
    """`user_limits FOR UPDATE` (row created with defaults if missing), before any settings write."""
    await repo.lock_user_limits(conn, user_id)


async def change_limits(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    now: datetime,
    *,
    daily: Santim | None = None,
    monthly: Santim | None = None,
) -> tuple[LimitState, LimitsAudit | None]:
    """Lower now, raise after 24 h (`core.limits.apply_limit_change`). Locks `user_limits` itself.

    Returns no audit (and writes nothing) when the stored row doesn't change: a repeated request must not take
    the global audit lock (security review M3). The audit row holds the previous and the new state.
    """
    row = await repo.lock_user_limits(conn, user_id)
    old = _state(row)
    new = apply_limit_change(old, now, daily=daily, monthly=monthly)
    if new == old:
        return new, None
    await repo.write_limits(
        conn,
        user_id,
        daily=new.daily,
        monthly=new.monthly,
        pending_daily=new.pending_daily,
        pending_monthly=new.pending_monthly,
        pending_effective_at=new.pending_effective_at,
    )
    data: dict[str, Any] = {
        "requestedDailyLimitSantim": None if daily is None else int(daily),
        "requestedMonthlyLimitSantim": None if monthly is None else int(monthly),
        "dailyLimitSantim": int(new.daily),
        "monthlyLimitSantim": int(new.monthly),
        "pendingDailyLimitSantim": None if new.pending_daily is None else int(new.pending_daily),
        "pendingMonthlyLimitSantim": None if new.pending_monthly is None else int(new.pending_monthly),
        "pendingEffectiveAt": None if new.pending_effective_at is None else iso_ms(new.pending_effective_at),
        "previous": _audit_state(old),
        "maturedRaiseApplied": settle(old, now) != old,
    }
    return new, LimitsAudit("limits.changed", user_id, data)


def _audit_state(state: LimitState) -> dict[str, Any]:
    return {
        "dailyLimitSantim": int(state.daily),
        "monthlyLimitSantim": int(state.monthly),
        "pendingDailyLimitSantim": None if state.pending_daily is None else int(state.pending_daily),
        "pendingMonthlyLimitSantim": None if state.pending_monthly is None else int(state.pending_monthly),
        "pendingEffectiveAt": None
        if state.pending_effective_at is None
        else iso_ms(state.pending_effective_at),
    }


async def take_break(
    conn: AsyncConnection, user_id: uuid.UUID, now: datetime, duration: BreakDuration
) -> tuple[datetime, LimitsAudit | None]:
    """`break_until = max(current, now + duration)` (never shortens). Locks `user_limits` itself.

    A request that doesn't extend the current break changes nothing and returns no audit (review M3).
    """
    row = await repo.lock_user_limits(conn, user_id)
    until = extend_break(row.break_until, now, duration)
    if until == row.break_until:
        return until, None
    await repo.write_break(conn, user_id, until)
    previous = None if row.break_until is None else iso_ms(row.break_until)
    data: dict[str, Any] = {"duration": duration, "breakUntil": iso_ms(until), "previousBreakUntil": previous}
    return until, LimitsAudit("limits.break_started", user_id, data)


def _check_play(
    break_until: datetime | None, excluded_until: datetime | None, now: datetime, *, safer_play: bool
) -> None:
    if _active(excluded_until, now) is not None:
        raise ProblemError(ErrorCode.EXCLUDED, 409)
    if not safer_play:  # B20c: a break stops nothing while safer play is off; an exclusion still does
        return
    active_break = _active(break_until, now)
    if active_break is not None:
        raise ProblemError(ErrorCode.ON_BREAK, 409, breakUntil=iso_ms(active_break))


async def assert_can_play(
    conn: AsyncConnection, user_id: uuid.UUID, now: datetime, *, safer_play: bool = True
) -> None:
    """Join gate (B05): 409 `EXCLUDED`, or 409 `ON_BREAK` with `breakUntil` (only while `safer_play`, B20c).
    Reads without a lock (B04 decision 4: join and bid never lock `user_limits`). The bid path reads once with
    `read_for_bid`. The top-up calls it without `safer_play`, so a new top-up keeps `ON_BREAK` (plan D4)."""
    require_aware(now)
    break_until, excluded_until = await repo.read_restrictions(conn, user_id)
    _check_play(break_until, excluded_until, now, safer_play=safer_play)


@dataclass(frozen=True, slots=True)
class BidLimits:
    """A user's `user_limits` row as the bid path reads it: once and without a lock (B04 decision 4), inside
    the bid transaction after the registration lock, for both the play gate and the spend counters (B06)."""

    state: LimitState
    break_until: datetime | None
    excluded_until: datetime | None

    def check_play(self, now: datetime, *, safer_play: bool = True) -> None:
        """409 `EXCLUDED`, then 409 `ON_BREAK` + `breakUntil` (only while `safer_play`, B20c), at `now` (the
        DB clock after the drop lock)."""
        require_aware(now)
        _check_play(self.break_until, self.excluded_until, now, safer_play=safer_play)

    def break_at(self, now: datetime) -> datetime | None:
        """The break still running at `now`, if any: the bidder's `you` shows it (B20c plan D8; with safer
        play on, a bid that passed `check_play` has none)."""
        return _active(self.break_until, now)

    def effective(self, now: datetime) -> EffectiveLimits:
        live = settle(self.state, now)
        return EffectiveLimits(live.daily, live.monthly)


async def read_for_bid(conn: AsyncConnection, user_id: uuid.UUID) -> BidLimits:
    row = await repo.read_for_bid(conn, user_id)
    if row is None:
        return BidLimits(LimitState(DEFAULT_DAILY_LIMIT_SANTIM, DEFAULT_MONTHLY_LIMIT_SANTIM), None, None)
    state = LimitState(
        Santim(int(row.daily_limit_santim)),
        Santim(int(row.monthly_limit_santim)),
        _s(row.pending_daily_limit_santim),
        _s(row.pending_monthly_limit_santim),
        row.pending_effective_at,
    )
    return BidLimits(state, row.break_until, row.excluded_until)


async def restricted_user_ids(
    conn: AsyncConnection, user_ids: list[uuid.UUID], now: datetime
) -> set[uuid.UUID]:
    """Which of `user_ids` are on a break or excluded at `now`, whatever the safer-play setting says (B20c
    plan D2, the owner, 29 Nov 2026): nothing that pulls them back in goes to them then. Its readers: the
    free-token grant and B10 marketing, and since B22c the T−15 reminder (when queued and when sent),
    DROP_STARTING and OUTBID."""
    require_aware(now)
    return await repo.restricted_among(conn, user_ids, now) if user_ids else set()

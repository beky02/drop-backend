"""Daily and monthly spend limits (TDD §3.4, §4 `spend_counters`). Entry fees count.

Changing limits (PRD §5.3 S7, §7.2; B04): lowering applies at once, raising waits 24 h. The defaults
(ETB 300/day, ETB 2,000/month) are also the maximums (plan D2).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Final, Literal

from app.core.clock import require_aware
from app.core.money import Santim, require_int

# Africa/Addis_Ababa has been a fixed UTC+03:00 (no DST) since 1936. A fixed offset keeps core pure
# (no tz-database read); tests/unit/core/test_limits.py cross-checks it against the IANA database.
ADDIS_ABABA: Final = timezone(timedelta(hours=3), "EAT")

LimitCheck = Literal["OK", "LIMIT_REACHED_DAILY", "LIMIT_REACHED_MONTHLY"]

DEFAULT_DAILY_LIMIT_SANTIM: Final = Santim(30_000)  # TDD §4 user_limits defaults
DEFAULT_MONTHLY_LIMIT_SANTIM: Final = Santim(200_000)
MAX_DAILY_LIMIT_SANTIM: Final = DEFAULT_DAILY_LIMIT_SANTIM  # plan D2: raise back up to the default, not above
MAX_MONTHLY_LIMIT_SANTIM: Final = DEFAULT_MONTHLY_LIMIT_SANTIM
RAISE_DELAY: Final = timedelta(hours=24)


@dataclass(frozen=True, slots=True)
class LimitState:
    """A `user_limits` row's limit columns. One shared `pending_effective_at` for both pending raises."""

    daily: Santim
    monthly: Santim
    pending_daily: Santim | None = None
    pending_monthly: Santim | None = None
    pending_effective_at: datetime | None = None

    def __post_init__(self) -> None:
        require_int(self.daily, "daily")
        require_int(self.monthly, "monthly")
        for name in ("pending_daily", "pending_monthly"):
            value = getattr(self, name)
            if value is not None:
                require_int(value, name)
        has_pending = self.pending_daily is not None or self.pending_monthly is not None
        if has_pending != (self.pending_effective_at is not None):
            raise ValueError("pending_effective_at is set exactly when a raise is pending")
        if self.pending_effective_at is not None:
            require_aware(self.pending_effective_at)


def settle(state: LimitState, now: datetime) -> LimitState:
    """Fold a pending raise into the live limits once `pending_effective_at <= now`."""
    require_aware(now)
    at = state.pending_effective_at
    if at is None or at > now:
        return state
    return LimitState(
        state.daily if state.pending_daily is None else state.pending_daily,
        state.monthly if state.pending_monthly is None else state.pending_monthly,
    )


def _change_one(
    live: Santim, pending: Santim | None, new: Santim | None
) -> tuple[Santim, Santim | None, bool]:
    """(live, pending, restarts the 24 h wait) for one dimension."""
    if new is None:
        return live, pending, False
    if new <= live:  # lower (or equal): now, and it cancels this dimension's pending raise
        return new, None, False
    if pending is not None and new <= pending:  # a smaller (or the same) raise keeps the queued time
        return live, new, False
    return live, new, True


def apply_limit_change(
    state: LimitState, now: datetime, *, daily: Santim | None = None, monthly: Santim | None = None
) -> LimitState:
    """The limits after a user asks for `daily` and/or `monthly` at `now` (the DB clock).

    - A matured pending raise is folded in first (`settle`).
    - A value at or below the live limit applies now and cancels that dimension's pending raise.
    - A higher value becomes that dimension's pending raise. It restarts the shared 24 h wait (both pending
      raises then apply at `now + 24 h`) unless it is at or below the raise already pending for it.
    - Values must be ints in 0..MAX (ValueError / TypeError otherwise); at least one must be given.
    """
    require_aware(now)
    if daily is None and monthly is None:
        raise ValueError("nothing to change")
    for value, cap, name in (
        (daily, MAX_DAILY_LIMIT_SANTIM, "daily"),
        (monthly, MAX_MONTHLY_LIMIT_SANTIM, "monthly"),
    ):
        if value is not None and not 0 <= require_int(value, name) <= cap:
            raise ValueError(f"{name} limit must be between 0 and {cap} santim")
    cur = settle(state, now)
    d_live, d_pending, d_restart = _change_one(cur.daily, cur.pending_daily, daily)
    m_live, m_pending, m_restart = _change_one(cur.monthly, cur.pending_monthly, monthly)
    if d_pending is None and m_pending is None:
        at = None
    elif d_restart or m_restart:
        at = now + RAISE_DELAY
    else:
        at = cur.pending_effective_at
    return LimitState(d_live, m_live, d_pending, m_pending, at)


def limit_check(
    daily_limit: Santim,
    today_spent: Santim,
    monthly_limit: Santim,
    month_spent: Santim,
    charge: Santim,
) -> LimitCheck:
    """Would charging `charge` break a limit? Daily is checked before monthly; reaching a limit is OK.

    `today_spent` / `month_spent` are the counters **before** this charge, read with the
    `spend_counters` rows locked (lock order drop → registration → wallet → spend_counters). The TDD's
    "upsert … RETURNING spent; <= limit" (§5.2, §5.5) is the same rule only as `spent_after <= limit`;
    don't pass a post-increment value here together with `charge` (it would count the charge twice).
    Whether free-token bids call this at all is open (plan C6).
    """
    args = {
        "daily_limit": daily_limit,
        "today_spent": today_spent,
        "monthly_limit": monthly_limit,
        "month_spent": month_spent,
        "charge": charge,
    }
    for name, value in args.items():
        if require_int(value, name) < 0:
            # a negative counter (e.g. a refund booked against the wrong day) would hand out extra headroom
            raise ValueError(f"{name} must be >= 0")
    if today_spent + charge > daily_limit:
        return "LIMIT_REACHED_DAILY"
    if month_spent + charge > monthly_limit:
        return "LIMIT_REACHED_MONTHLY"
    return "OK"


def addis_date(ts: datetime) -> date:
    """The calendar day in Addis Ababa at instant `ts` (any aware datetime)."""
    require_aware(ts)
    return ts.astimezone(ADDIS_ABABA).date()


def addis_day_key(ts: datetime) -> str:
    """`spend_counters.period` for the day: `D:2026-11-18`."""
    return f"D:{addis_date(ts).isoformat()}"


def addis_month_key(ts: datetime) -> str:
    """`spend_counters.period` for the month: `M:2026-11`."""
    d = addis_date(ts)
    return f"M:{d.year:04d}-{d.month:02d}"

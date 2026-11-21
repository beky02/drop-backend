"""Take a break (24 h, 7 d, 30 d) and self-exclusion (6 months) — PRD §5.3 S7, §7.2; plan D6.

All four set `user_limits.break_until` (TDD §4: "take-a-break / self-exclusion"); join and bid answer
`ON_BREAK` until then. A break never shortens an existing one, and nothing ends it early.

`6m` is six **calendar** months in Addis Ababa time (same wall-clock time; the day is clamped to the month's
end, so 31 Aug → 28/29 Feb). `now` is the database clock. Results are UTC.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Final, Literal

from app.core.clock import require_aware
from app.core.limits import ADDIS_ABABA
from app.core.money import require_int

BreakDuration = Literal["24h", "7d", "30d", "6m"]
BREAK_DURATIONS: Final[tuple[BreakDuration, ...]] = ("24h", "7d", "30d", "6m")
SELF_EXCLUSION_MONTHS: Final = 6
_FIXED: Final[dict[str, timedelta]] = {
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}


def _days_in_month(year: int, month: int) -> int:
    first_next = date(year + month // 12, month % 12 + 1, 1)
    return (first_next - date(year, month, 1)).days


def add_months_addis(ts: datetime, months: int) -> datetime:
    """`ts` plus `months` calendar months on the Addis wall clock, day clamped; returned in UTC."""
    require_aware(ts)
    n = require_int(months, "months")
    if n < 0:
        raise ValueError("months must be >= 0")
    local = ts.astimezone(ADDIS_ABABA)
    year, month0 = divmod(local.year * 12 + (local.month - 1) + n, 12)
    month = month0 + 1
    shifted = local.replace(year=year, month=month, day=min(local.day, _days_in_month(year, month)))
    return shifted.astimezone(UTC)


def break_end(now: datetime, duration: BreakDuration) -> datetime:
    """When a break of `duration` taken at `now` ends."""
    require_aware(now)
    if duration == "6m":
        return add_months_addis(now, SELF_EXCLUSION_MONTHS)
    delta = _FIXED.get(duration)
    if delta is None:
        raise ValueError(f"duration must be one of {BREAK_DURATIONS}")
    return (now + delta).astimezone(UTC)


def extend_break(current: datetime | None, now: datetime, duration: BreakDuration) -> datetime:
    """The new `break_until`: the later of the current one and `break_end(now, duration)`."""
    end = break_end(now, duration)
    return end if current is None or current < end else current

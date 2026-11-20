"""Daily and monthly spend limits (TDD §3.4, §4 `spend_counters`). Entry fees count."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Final, Literal

from app.core.clock import require_aware
from app.core.money import Santim

# Africa/Addis_Ababa has been a fixed UTC+03:00 (no DST) since 1936. A fixed offset keeps core pure
# (no tz-database read); tests/unit/core/test_limits.py cross-checks it against the IANA database.
ADDIS_ABABA: Final = timezone(timedelta(hours=3), "EAT")

LimitCheck = Literal["OK", "LIMIT_REACHED_DAILY", "LIMIT_REACHED_MONTHLY"]


def limit_check(
    daily_limit: Santim,
    today_spent: Santim,
    monthly_limit: Santim,
    month_spent: Santim,
    charge: Santim,
) -> LimitCheck:
    """Would charging `charge` break a limit? Daily is checked before monthly; reaching a limit is OK."""
    if charge < 0:
        raise ValueError("charge must be >= 0")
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

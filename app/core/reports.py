"""Report arithmetic (B11): shares and ratios from integers, rounded half up (no float or Decimal on money).

`share_bp` and `top_share_bp` give basis points (1/100 of a percent, 10 000 = all); `funding_ratio_x10000` is
fees ÷ cost × 10 000 (B05's `AdminDropRow.fundingRatio`, money review L5: 1.09995 → 1.1, not 1.0999).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta
from typing import Final

from app.core.limits import ADDIS_ABABA, addis_date
from app.core.money import require_int

FULL_BP: Final = 10_000
_MONTH: Final = re.compile(r"(20[0-9]{2})-(0[1-9]|1[0-2])")


def _half_up(numerator: int, denominator: int) -> int:
    return (2 * numerator + denominator) // (2 * denominator)


def share_bp(part: int, whole: int) -> int:
    """part ÷ whole in basis points, rounded half up; 0 when `whole` is 0. 0 ≤ part ≤ whole."""
    part, whole = require_int(part, "part"), require_int(whole, "whole")
    if part < 0 or whole < 0 or (whole > 0 and part > whole):
        raise ValueError("a share needs 0 <= part <= whole")
    return 0 if whole == 0 else _half_up(part * FULL_BP, whole)


def funding_ratio_x10000(fees_santim: int, cost_santim: int) -> int:
    """round_half_up(fees ÷ cost × 10 000). The cost must be above 0 (no ratio for a free product)."""
    fees, cost = require_int(fees_santim, "fees_santim"), require_int(cost_santim, "cost_santim")
    if cost <= 0 or fees < 0:
        raise ValueError("a funding ratio needs fees >= 0 and a cost > 0")
    return _half_up(fees * FULL_BP, cost)


def mean_half_up(total: int, count: int) -> int:
    """total ÷ count rounded to the nearest integer, half up, in integer arithmetic (B37: `/winners`'
    `averageSpentSantim`, rule 1: never a float). total ≥ 0, count > 0."""
    total, count = require_int(total, "total"), require_int(count, "count")
    if total < 0 or count <= 0:
        raise ValueError("a mean needs total >= 0 and count > 0")
    return _half_up(total, count)


def top_share_bp(spends: Sequence[int], percent: int) -> tuple[int, int]:
    """(k, share): the top k = ceil(n × percent / 100) spenders and their share of the total, in basis
    points (PRD §7.2: "what share of revenue comes from the top 5 % of spenders"). Every spend is a positive
    int (callers leave out users who spent nothing net); no spenders → (0, 0)."""
    pct = require_int(percent, "percent")
    if not 1 <= pct <= 100:
        raise ValueError("percent must be 1..100")
    amounts = [require_int(s, "spend") for s in spends]
    if any(a <= 0 for a in amounts):
        raise ValueError("every spend must be above 0")
    if not amounts:
        return 0, 0
    k = -(-len(amounts) * pct // 100)
    top = sum(sorted(amounts, reverse=True)[:k])
    return k, share_bp(top, sum(amounts))


# ---------------------------------------------------------------- Addis Ababa periods (fixed UTC+03:00)
def addis_day_bounds(day: date) -> tuple[datetime, datetime]:
    """[start, end) of an Addis calendar day as aware datetimes (21:00 UTC the evening before → 21:00 UTC)."""
    start = datetime.combine(day, time(0), tzinfo=ADDIS_ABABA)
    return start, start + timedelta(days=1)


def _month_bounds(year: int, mon: int) -> tuple[datetime, datetime]:
    """The one Addis month rule: Addis midnight on the 1st to Addis midnight on the next month's 1st."""
    nxt = date(year + 1, 1, 1) if mon == 12 else date(year, mon + 1, 1)
    return addis_day_bounds(date(year, mon, 1))[0], addis_day_bounds(nxt)[0]


def addis_month_bounds(month: str) -> tuple[datetime, datetime]:
    """[start, end) of an Addis month given as `YYYY-MM` (2000-01 … 2099-12, the contract's `ReportMonth`)."""
    found = _MONTH.fullmatch(month) if type(month) is str else None
    if found is None:
        raise ValueError("month must be YYYY-MM between 2000-01 and 2099-12")
    return _month_bounds(int(found.group(1)), int(found.group(2)))


def addis_month_bounds_at(ts: datetime) -> tuple[datetime, datetime]:
    """[start, end) of the Addis month holding instant `ts` (any aware datetime): B22e's `Me.stats.monthWins`,
    from the snapshot's DB clock. The same month `core.limits.addis_month_key(ts)` names."""
    day = addis_date(ts)  # refuses a naive time
    return _month_bounds(day.year, day.month)


def month_days(month: str) -> list[date]:
    """Every calendar day of a `YYYY-MM` month."""
    start, end = addis_month_bounds(month)
    first = start.astimezone(ADDIS_ABABA).date()
    return [first + timedelta(days=i) for i in range((end - start).days)]

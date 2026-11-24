"""Report arithmetic (B11): shares and ratios from integers, rounded half up (no float or Decimal on money).

`share_bp` and `top_share_bp` give basis points (1/100 of a percent, 10 000 = all); `funding_ratio_x10000` is
fees ÷ cost × 10 000 (B05's `AdminDropRow.fundingRatio`, money review L5: 1.09995 → 1.1, not 1.0999).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from app.core.money import require_int

FULL_BP: Final = 10_000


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

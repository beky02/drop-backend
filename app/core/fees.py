"""Fee ladder and its guardrails (PRD §4.2, TDD §0 #1, §3.4)."""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise
from typing import Final, Literal

from app.core.money import Santim, etb

MAX_BIDS: Final = 10

DEFAULT_LADDER_SANTIM: Final[tuple[Santim, ...]] = tuple(etb(f) for f in (2, 3, 5, 8, 10, 15, 20, 25, 30, 40))
DEFAULT_ENTRY_FEE_SANTIM: Final = etb(10)

LadderCheck = Literal[
    "OK",
    "LADDER_LENGTH",
    "FEE_NOT_POSITIVE",
    "FEE_ABOVE_50",
    "NOT_NON_DECREASING",
    "STEP_ABOVE_1_7X",
    "ENTRY_OUT_OF_RANGE",
    "TOTAL_ABOVE_200",
]


def fee_for(bid_number: int, ladder: Sequence[Santim]) -> Santim:
    """Fee of bid number `bid_number` (1-based)."""
    if not 1 <= bid_number <= len(ladder):
        raise ValueError(f"bid_number must be 1..{len(ladder)}")
    return ladder[bid_number - 1]


def next_fee(bids_used: int, ladder: Sequence[Santim]) -> Santim | None:
    """Fee of the user's next bid, or None once every bid on the ladder is used."""
    if not 0 <= bids_used <= len(ladder):
        raise ValueError(f"bids_used must be 0..{len(ladder)}")
    return None if bids_used == len(ladder) else ladder[bids_used]


def max_spend(entry: Santim, ladder: Sequence[Santim]) -> Santim:
    """The most one user can spend in a drop: entry fee + every bid on the ladder."""
    return Santim(entry + sum(ladder))


def validate_ladder(ladder_etb: Sequence[int], entry_etb: int) -> LadderCheck:
    """'OK' or the first guardrail broken, checked in this order (whole ETB, as in the golden CSV)."""
    if not 1 <= len(ladder_etb) <= MAX_BIDS:
        return "LADDER_LENGTH"
    if any(f <= 0 for f in ladder_etb):
        return "FEE_NOT_POSITIVE"
    if max(ladder_etb) > 50:
        return "FEE_ABOVE_50"
    for a, b in pairwise(ladder_etb):
        if b < a:
            return "NOT_NON_DECREASING"
        if b * 10 > a * 17:  # b > 1.7a without floats
            return "STEP_ABOVE_1_7X"
    if not 0 <= entry_etb <= 50:
        return "ENTRY_OUT_OF_RANGE"
    if entry_etb + sum(ladder_etb) > 200:
        return "TOTAL_ABOVE_200"
    return "OK"

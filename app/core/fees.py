"""Fee ladder and its guardrails (PRD §4.2, TDD §0 #1, §3.4)."""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise
from typing import Final, Literal

from app.core.money import SANTIM_PER_ETB, Santim, etb, require_int

MAX_BIDS: Final = 10

DEFAULT_LADDER_SANTIM: Final[tuple[Santim, ...]] = tuple(etb(f) for f in (2, 3, 5, 8, 10, 15, 20, 25, 30, 40))
# The design/golden default (ETB 10). Not a runtime fallback: `drops.entry_fee_santim` defaults to 0 in the
# DB and every drop states its own fee (ADR-003).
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


def require_ladder(ladder: Sequence[Santim]) -> None:
    """A stored ladder: 1–10 integer fees, each > 0. (The full guardrails run when the drop is created.)"""
    if not 1 <= len(ladder) <= MAX_BIDS:
        raise ValueError(f"ladder must have 1..{MAX_BIDS} fees")
    for fee in ladder:
        if require_int(fee, "fee") <= 0:
            raise ValueError("ladder fees must be > 0")


def fee_for(bid_number: int, ladder: Sequence[Santim]) -> Santim:
    """Fee of bid number `bid_number` (**1-based**). The bid path should use `next_fee(bids_used)`."""
    require_ladder(ladder)
    if not 1 <= require_int(bid_number, "bid_number") <= len(ladder):
        raise ValueError(f"bid_number must be 1..{len(ladder)}")
    return ladder[bid_number - 1]


def next_fee(bids_used: int, ladder: Sequence[Santim]) -> Santim | None:
    """Fee of the user's next bid, given how many they have used; None (→ NO_BIDS_LEFT) once all are used."""
    require_ladder(ladder)
    if not 0 <= require_int(bids_used, "bids_used") <= len(ladder):
        raise ValueError(f"bids_used must be 0..{len(ladder)}")
    return None if bids_used == len(ladder) else ladder[bids_used]


def max_spend(entry: Santim, ladder: Sequence[Santim]) -> Santim:
    """The most one user can spend in a drop: entry fee + every bid on the ladder."""
    require_ladder(ladder)
    if require_int(entry, "entry") < 0:
        raise ValueError("entry must be >= 0")
    return Santim(entry + sum(ladder))


def gross_spend(entry_fee_santim: int, spent_santim: int) -> Santim:
    """A registration's spend in its drop: the entry fee + the bid fees paid from the balance, gross (before
    any refund: `spent_santim` never goes down). The one formula of `mine.spentSantim`, `MyDropRow`'s (B22b),
    `DropResult.winnerSpentSantim`, `Winner.winnerSpentSantim` (B23a money review NIT 4, B22b's NIT 4) and
    `MyDropState.spentSantim`, as `GET /drops/{id}/me` and every `you` event send it (B22g)."""
    if require_int(entry_fee_santim, "entry_fee_santim") < 0 or require_int(spent_santim, "spent_santim") < 0:
        raise ValueError("a registration's fees are >= 0")
    return Santim(entry_fee_santim + spent_santim)


def validate_ladder(ladder_etb: Sequence[int], entry_etb: int) -> LadderCheck:
    """'OK' or the first guardrail broken, checked in this order (whole ETB, as in the golden CSV)."""
    for f in ladder_etb:
        require_int(f, "ladder_etb[]")
    require_int(entry_etb, "entry_etb")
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


def validate_ladder_santim(ladder_santim: Sequence[Santim], entry_santim: Santim) -> LadderCheck:
    """`validate_ladder` for the admin API, which sends santim (`AdminDropCreate`).

    Non-whole-ETB amounts raise ValueError instead of being floored (flooring 5099 → ETB 50 would let a
    ETB 50.99 fee and a > ETB 200 total through). Whether such fees are allowed at all is open (plan C4);
    until it is decided, the admin path maps this ValueError to LADDER_INVALID.
    """
    values = [require_int(f, "ladder_santim[]") for f in ladder_santim]
    entry = require_int(entry_santim, "entry_santim")
    if any(v % SANTIM_PER_ETB for v in [*values, entry]):
        raise ValueError("ladder fees and entry fee must be whole ETB (multiples of 100 santim)")
    return validate_ladder([v // SANTIM_PER_ETB for v in values], entry // SANTIM_PER_ETB)

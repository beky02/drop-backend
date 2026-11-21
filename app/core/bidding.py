"""The bid decision order of TDD §5.2 (B06). Pure: the bid transaction reads the rows under their locks and
the DB clock (`now`, read once after the drop lock), then asks these functions.

Order (the first failing check is the answer):
1. the drop, under its `FOR UPDATE`: `NOT_LIVE` → `TOO_LATE` → `ALREADY_LEADING` (`check_drop`);
2. the member, under the registration's `FOR UPDATE`: `NOT_REGISTERED` → `NO_BIDS_LEFT` → `FEE_CHANGED`
   (`check_member`), which also gives the bid number and its ladder fee;
3. then (in the service, not here) the play gate (`EXCLUDED` → `ON_BREAK`), payment (`INSUFFICIENT_FUNDS`,
   `LIMIT_REACHED_*`) and `core.clock.new_deadline`.

`FINAL_STATUSES` are the statuses a drop never leaves for LIVE again. Only those may be answered `NOT_LIVE`
without the lock (the per-process status cache): a SCHEDULED or PAUSED drop may be starting or resuming right
now under the lock, and a deadline may be moving with a bid that hasn't committed yet.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal

from app.core.fees import MAX_BIDS, next_fee
from app.core.money import Santim, require_int

DropCheck = Literal["OK", "NOT_LIVE", "TOO_LATE", "ALREADY_LEADING"]
MemberCheck = Literal["NOT_REGISTERED", "NO_BIDS_LEFT", "FEE_CHANGED"]

FINAL_STATUSES: Final = frozenset({"CLOSED", "AWARDED", "NO_WINNER", "FULFILLED", "FORFEITED", "CANCELLED"})


@dataclass(frozen=True, slots=True)
class BidSlot:
    """The bid this member may place now: its 1-based number and the ladder fee for it."""

    bid_number: int
    fee_santim: Santim


def _require_bool(value: object, name: str) -> bool:
    if type(value) is not bool:
        raise TypeError(f"{name} must be a bool")
    return value


def is_final(status: str) -> bool:
    return status in FINAL_STATUSES


def check_drop(status: str, now_ms: int, deadline_ms: int | None, *, leader_is_me: bool) -> DropCheck:
    """The drop checks, in order. `now_ms` is the DB clock read after the drop lock."""
    require_int(now_ms, "now_ms")
    _require_bool(leader_is_me, "leader_is_me")
    if status != "LIVE":
        return "NOT_LIVE"
    if deadline_ms is None:
        raise ValueError("a LIVE drop must have a deadline")
    if now_ms >= require_int(deadline_ms, "deadline_ms"):
        return "TOO_LATE"
    if leader_is_me:
        return "ALREADY_LEADING"
    return "OK"


def late_by_ms(now_ms: int, deadline_ms: int) -> int:
    """`Problem.lateByMs` of a TOO_LATE: how long after the deadline the server decided (>= 0)."""
    late = require_int(now_ms, "now_ms") - require_int(deadline_ms, "deadline_ms")
    if late < 0:
        raise ValueError("not late: now is before the deadline")
    return late


def check_member(
    registered: bool, bids_used: int, ladder: Sequence[Santim], expected_bid_number: int
) -> BidSlot | MemberCheck:
    """The member checks, in order, or the slot to bid in. `expected_bid_number` is what the UI showed."""
    _require_bool(registered, "registered")
    if not 1 <= require_int(expected_bid_number, "expected_bid_number") <= MAX_BIDS:
        raise ValueError(f"expected_bid_number must be 1..{MAX_BIDS}")
    fee = next_fee(bids_used, ladder)  # validates bids_used and the ladder
    if not registered:
        return "NOT_REGISTERED"
    if fee is None:
        return "NO_BIDS_LEFT"
    if expected_bid_number != bids_used + 1:
        return "FEE_CHANGED"
    return BidSlot(bids_used + 1, fee)

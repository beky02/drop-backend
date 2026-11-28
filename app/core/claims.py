"""Prize claims by phone call (TDD §0 row 4, §4.1; B10 plan §2.1). Pure: `modules/claims` reads the claim
under its row locks and the DB clock (`now`, read once after the locks), then asks these functions. Times are
integer epoch milliseconds, like `core.clock`.

- **Statuses.** `UNCLAIMED` is an award nobody has claimed yet (no `prize_claims` row); the other eight are
  the row's `status` (0001's CHECK). DELIVERED and FORFEITED are final.
- **Rounds.** A round of calls starts when the details are confirmed and at every "call me again". Within a
  round, the NO_ANSWER attempts after its last REACHED are counted: two of them, the first and the last at
  least `NO_ANSWER_GAP_MS` (2 h) apart, make the claim UNREACHABLE (G7). BUSY doesn't count; WRONG_NUMBER
  makes it UNREACHABLE at once (plan D2).
- **The deadline** (`claim_deadline`, 14 days after the close): the winner's events are refused at and after
  it; the admin's are not. At the deadline only UNCLAIMED and UNREACHABLE awards are forfeited (plan D1).
- `ALLOWED_TRANSITIONS` (row status changes) and `AWARD_TRANSITIONS` (`awards.fulfilment_status`) are mirrored
  by migration 0011's triggers (0017 redefines the claim's, with the same transitions).
- **The recipient's name** (O16, B23d): an account with a telebirr KYC name claims with that name, locked; an
  account with none (made by phone) types one at its first claim and may change it while the details are
  editable (`claim_name`, `name_editable`). The rule of the text is `core.text_rules.CLAIM_NAME_RULE`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from app.core.money import require_int

NO_ANSWER_GAP_MS: Final = 2 * 3600 * 1000  # TDD §4.1: "2 attempts with no answer (at least 2 h apart)"
CONTACT_RETENTION_MS: Final = 90 * 24 * 3600 * 1000  # TDD §8.2: contact phones deleted 90 days after delivery

ClaimStatus = Literal[
    "UNCLAIMED",
    "DETAILS_CONFIRMED",
    "CALLING",
    "UNREACHABLE",
    "CALLBACK_REQUESTED",
    "DELIVERY_AGREED",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
    "FORFEITED",
]
Outcome = Literal["REACHED", "NO_ANSWER", "BUSY", "WRONG_NUMBER"]
AdminTarget = Literal["DELIVERY_AGREED", "OUT_FOR_DELIVERY", "DELIVERED", "FORFEITED"]
AwardStatus = Literal["UNCLAIMED", "CLAIMED", "FULFILLED", "FORFEITED"]
RefusalReason = Literal["STATUS", "DEADLINE_PASSED", "NOT_REACHED"]
NameRefusalReason = Literal["NAME_REQUIRED", "NAME_LOCKED"]

CLAIM_STATUSES: Final[tuple[str, ...]] = (
    "UNCLAIMED",
    "DETAILS_CONFIRMED",
    "CALLING",
    "UNREACHABLE",
    "CALLBACK_REQUESTED",
    "DELIVERY_AGREED",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
    "FORFEITED",
)
ROW_STATUSES: Final = CLAIM_STATUSES[1:]
FINAL_STATUSES: Final = frozenset({"DELIVERED", "FORFEITED"})
OUTCOMES: Final[tuple[str, ...]] = ("REACHED", "NO_ANSWER", "BUSY", "WRONG_NUMBER")
ADMIN_TARGETS: Final[tuple[str, ...]] = ("DELIVERY_AGREED", "OUT_FOR_DELIVERY", "DELIVERED", "FORFEITED")

_PRE_DELIVERY: Final = frozenset({"DETAILS_CONFIRMED", "CALLING", "CALLBACK_REQUESTED", "UNREACHABLE"})
_IN_DELIVERY: Final = frozenset({"DELIVERY_AGREED", "OUT_FOR_DELIVERY"})
_OPEN: Final = frozenset(CLAIM_STATUSES) - FINAL_STATUSES

ALLOWED_TRANSITIONS: Final[Mapping[str, frozenset[str]]] = {
    "DETAILS_CONFIRMED": frozenset({"CALLING", "UNREACHABLE", "FORFEITED"}),
    "CALLING": frozenset({"CALLBACK_REQUESTED", "UNREACHABLE", "DELIVERY_AGREED", "FORFEITED"}),
    "CALLBACK_REQUESTED": frozenset({"CALLING", "UNREACHABLE", "FORFEITED"}),
    "UNREACHABLE": frozenset({"CALLBACK_REQUESTED", "CALLING", "FORFEITED"}),
    "DELIVERY_AGREED": frozenset({"OUT_FOR_DELIVERY", "FORFEITED"}),
    "OUT_FOR_DELIVERY": frozenset({"DELIVERY_AGREED", "DELIVERED", "FORFEITED"}),
    "DELIVERED": frozenset(),
    "FORFEITED": frozenset(),
}
AWARD_TRANSITIONS: Final[Mapping[str, frozenset[str]]] = {
    "UNCLAIMED": frozenset({"CLAIMED", "FORFEITED"}),
    "CLAIMED": frozenset({"FULFILLED", "FORFEITED"}),
    "FULFILLED": frozenset(),
    "FORFEITED": frozenset(),
}
# The call desk's queue (contract `GET /admin/claims`): who needs a call first.
_QUEUE_ORDER: Final[tuple[str, ...]] = (
    "CALLBACK_REQUESTED",
    "DETAILS_CONFIRMED",
    "CALLING",
    "UNREACHABLE",
    "DELIVERY_AGREED",
    "OUT_FOR_DELIVERY",
)


@dataclass(frozen=True, slots=True)
class Attempt:
    """One logged call: `claim_contact_attempts.attempted_at` (epoch ms) and `outcome`."""

    at_ms: int
    outcome: Outcome

    def __post_init__(self) -> None:
        require_int(self.at_ms, "at_ms")
        if self.outcome not in OUTCOMES:
            raise ValueError(f"unknown attempt outcome {self.outcome!r}")


@dataclass(frozen=True, slots=True)
class Step:
    """An allowed event. `changed`: the status changes. `new_round`: a new round of calls starts (store `now`
    as `round_started_at`). `unreachable_entered`: the claim just became UNREACHABLE (send the G7 SMS)."""

    status: str
    new_round: bool
    changed: bool
    unreachable_entered: bool = False


@dataclass(frozen=True, slots=True)
class Refusal:
    """A refused event: the status doesn't allow it, the deadline has passed, or (DELIVERY_AGREED) nobody was
    reached in this round. Callers answer 409 `INVALID_STATE`."""

    reason: RefusalReason


@dataclass(frozen=True, slots=True)
class NameRefusal:
    """A refused recipient name (B23d): none was sent for an account that must type one (`NAME_REQUIRED`), or
    one was sent for an account whose name is its KYC name (`NAME_LOCKED`). Callers answer 422 with the reason
    as the code. Holds no name (rule 11)."""

    reason: NameRefusalReason

    def __post_init__(self) -> None:
        if self.reason not in ("NAME_REQUIRED", "NAME_LOCKED"):
            raise ValueError(f"unknown name refusal {self.reason!r}")


def _status(status: str) -> str:
    if status not in CLAIM_STATUSES:
        raise ValueError(f"unknown claim status {status!r}")
    return status


def _step(old: str, new: str, *, new_round: bool = False) -> Step:
    return Step(new, new_round, new != old, unreachable_entered=new == "UNREACHABLE" and old != "UNREACHABLE")


def _winner_open(status: str, now_ms: int, deadline_ms: int) -> Refusal | None:
    require_int(now_ms, "now_ms")
    require_int(deadline_ms, "deadline_ms")
    if status not in _PRE_DELIVERY and status != "UNCLAIMED":
        return Refusal("STATUS")
    if now_ms >= deadline_ms:
        return Refusal("DEADLINE_PASSED")
    return None


def confirm(status: str, *, now_ms: int, deadline_ms: int) -> Step | Refusal:
    """The winner confirms details (E1) or changes the contact phone (`POST /awards/{id}/claim`)."""
    status = _status(status)
    if (refused := _winner_open(status, now_ms, deadline_ms)) is not None:
        return refused
    if status == "UNCLAIMED":
        return _step(status, "DETAILS_CONFIRMED", new_round=True)
    if status == "UNREACHABLE":  # a new number is a "call me again" (plan D12)
        return _step(status, "CALLBACK_REQUESTED", new_round=True)
    return _step(status, status)


def claim_name(*, typed: bool, current: str | None, sent: str | None) -> str | NameRefusal:
    """The recipient name after a `POST /awards/{id}/claim` that `confirm` accepted (O16; plan D1, D2).

    `typed`: the name is typed at the claim (the account has no KYC name; on a claim row, `name_typed`).
    `current`: the KYC name, or the name typed before (None: none yet). `sent`: the request's `recipientName`.
    A KYC name is copied and can't be sent; a typed one is needed once, then kept (not sent) or replaced."""
    if not typed:
        if sent is not None:
            return NameRefusal("NAME_LOCKED")
        if current is None:
            raise ValueError("an account that doesn't type its name always has a KYC name")
        return current
    if sent is not None:
        return sent
    if current is None:
        return NameRefusal("NAME_REQUIRED")
    return current


def details_editable(status: str, *, now_ms: int, deadline_ms: int) -> bool:
    """`Claim.detailsEditable` (B23d): the winner may still post the claim, exactly when `confirm` wouldn't
    refuse (UNCLAIMED, or before a delivery is agreed, and before the deadline)."""
    return _winner_open(_status(status), now_ms, deadline_ms) is None


def name_editable(status: str, *, typed: bool, now_ms: int, deadline_ms: int) -> bool:
    """`Claim.nameEditable` (B23d, plan D11): the name is typed (or, while UNCLAIMED, the account has no KYC
    name) and the details are still editable. A KYC name never is."""
    return typed and details_editable(status, now_ms=now_ms, deadline_ms=deadline_ms)


def callback(status: str, *, now_ms: int, deadline_ms: int) -> Step | Refusal:
    """ "Call me again" (G7, `POST /awards/{id}/callback`)."""
    status = _status(status)
    if (refused := _winner_open(status, now_ms, deadline_ms)) is not None:
        return refused
    if status in ("UNREACHABLE", "CALLING"):
        return _step(status, "CALLBACK_REQUESTED", new_round=True)
    if status in ("DETAILS_CONFIRMED", "CALLBACK_REQUESTED"):  # a call is already due
        return _step(status, status)
    return Refusal("STATUS")  # UNCLAIMED: confirm the details first


def unreachable(round_attempts: Sequence[Attempt]) -> bool:
    """The 2 h rule on one round's attempts (any order): ≥ 2 NO_ANSWERs after the round's last REACHED, the
    first and the last at least `NO_ANSWER_GAP_MS` apart."""
    reached = [a.at_ms for a in round_attempts if a.outcome == "REACHED"]
    after = max(reached) if reached else None
    counted = [
        a.at_ms for a in round_attempts if a.outcome == "NO_ANSWER" and (after is None or a.at_ms > after)
    ]
    return len(counted) >= 2 and max(counted) - min(counted) >= NO_ANSWER_GAP_MS


def after_attempt(status: str, round_attempts: Sequence[Attempt]) -> Step | Refusal:
    """The status after a call is logged. `round_attempts`: this round's attempts, the new one last."""
    status = _status(status)
    if not round_attempts:
        raise ValueError("round_attempts must hold at least the new attempt")
    if status in _IN_DELIVERY:  # logged; the delivery goes on
        return _step(status, status)
    if status not in _PRE_DELIVERY:  # UNCLAIMED (nobody to call yet) or final
        return Refusal("STATUS")
    outcome = round_attempts[-1].outcome
    if outcome == "WRONG_NUMBER":
        return _step(status, "UNREACHABLE")
    if outcome == "NO_ANSWER" and (status == "UNREACHABLE" or unreachable(round_attempts)):
        return _step(status, "UNREACHABLE")
    return _step(status, "CALLING")


def admin_set(status: str, target: AdminTarget, round_attempts: Sequence[Attempt]) -> Step | Refusal:
    """An OPS admin's `PATCH /admin/claims/{id}` (contract: which target from which status)."""
    status = _status(status)
    if target not in ADMIN_TARGETS:
        raise ValueError(f"unknown admin target {target!r}")
    if status in FINAL_STATUSES:
        return Refusal("STATUS")
    if target == "FORFEITED":
        return _step(status, "FORFEITED")
    if target == "DELIVERY_AGREED":
        if status in _IN_DELIVERY:  # a new slot
            return _step(status, "DELIVERY_AGREED")
        if status != "CALLING":
            return Refusal("STATUS")
        if not any(a.outcome == "REACHED" for a in round_attempts):
            return Refusal("NOT_REACHED")
        return _step(status, "DELIVERY_AGREED")
    source = "DELIVERY_AGREED" if target == "OUT_FOR_DELIVERY" else "OUT_FOR_DELIVERY"
    return _step(status, target) if status == source else Refusal("STATUS")


def forfeits_at_deadline(status: str) -> bool:
    """Plan D1: the 14-day job forfeits an award nobody claimed or a winner nobody could reach. A winner
    waiting for our call, or with a delivery agreed, is left to OPS (`is_overdue`)."""
    return _status(status) in ("UNCLAIMED", "UNREACHABLE")


def is_overdue(status: str, *, now_ms: int, deadline_ms: int) -> bool:
    """Past the deadline and not ended (`AdminClaimRow.overdue`)."""
    require_int(now_ms, "now_ms")
    require_int(deadline_ms, "deadline_ms")
    return _status(status) in _OPEN and now_ms >= deadline_ms


def contact_purge_due(finished_ms: int | None, now_ms: int) -> bool:
    """The contact phone of a claim that ended (DELIVERED or FORFEITED) at `finished_ms` is deleted 90 days
    later (TDD §8.2; plan D3: forfeited claims too)."""
    require_int(now_ms, "now_ms")
    return (
        finished_ms is not None and now_ms - require_int(finished_ms, "finished_ms") >= CONTACT_RETENTION_MS
    )


def queue_rank(status: str) -> int:
    """Sort key of the call desk's queue: callbacks first, deliveries last."""
    if status not in _QUEUE_ORDER:
        raise ValueError(f"{status!r} is not in the queue")
    return _QUEUE_ORDER.index(status)


def award_status_for(claim_status: str) -> AwardStatus:
    """`awards.fulfilment_status` for a claim status (plan D13)."""
    claim_status = _status(claim_status)
    if claim_status == "UNCLAIMED":
        return "UNCLAIMED"
    if claim_status == "DELIVERED":
        return "FULFILLED"
    if claim_status == "FORFEITED":
        return "FORFEITED"
    return "CLAIMED"


def drop_status_for(claim_status: str) -> str:
    """The drop's status for a claim status: AWARDED until the claim ends (the 0005 guard: AWARDED → FULFILLED
    or FORFEITED)."""
    award = award_status_for(claim_status)
    return award if award in ("FULFILLED", "FORFEITED") else "AWARDED"

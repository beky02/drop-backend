"""Drop lifecycle rules (TDD §3.2, §5.3; B07). Pure: the engine and the admin commands read the drop under its
`FOR UPDATE` and the DB clock (`now`, read once after the lock), then ask these functions. Times are integer
epoch milliseconds, like `core.clock`.

- **Transitions** (`ALLOWED_TRANSITIONS`, mirrored by migration 0005's `drops_status_guard`): TDD §3.2
  minus POSTPONED → SCHEDULED, because a reschedule is a new drop (B05 plan D14). A final status never goes
  back to LIVE (the bid path caches final statuses: B06 plan D9).
- **Funding gate** at T−30 min (PRD §9): due once `now >= start_at − 30 min`, and it runs even when missed
  (the start runs it first). Too few ACTIVE registrations → POSTPONE.
- **Close** (TDD §5.3): only a LIVE drop at or past its deadline closes; a deadline a bid moved is "not due".
- **Admin commands** (plan D10): pause needs LIVE before the deadline; resume needs PAUSED; cancel needs
  SCHEDULED, PAUSED, or LIVE before the deadline. Once the deadline has passed the drop is ending and its
  last bidder wins: neither a pause nor a cancel may take that away.
- **`phase.soon`** (PRD §4.3): the next phase boundary before the safety stop, announced once, at most 60 s
  ahead.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from app.core.clock import Phase, elapsed_since_start_ms, next_phase_at, phase_index, require_phases
from app.core.money import require_int

FUNDING_GATE_LEAD_MS: Final = 30 * 60 * 1000  # PRD §9, TDD §5.3: the gate counts registrations at T−30 min
PHASE_SOON_LEAD_MS: Final = 60 * 1000  # PRD §4.3: "announces the next phase 60 seconds ahead"
CLAIM_WINDOW_MS: Final = 14 * 24 * 3600 * 1000  # PRD §4.5, TDD §5.3: 14 days to claim
RESTORED_TOKEN_VALIDITY_MS: Final = 30 * 24 * 3600 * 1000  # TDD §5.3: tokens restored with a 30-day expiry

STATUSES: Final = (
    "DRAFT",
    "SCHEDULED",
    "POSTPONED",
    "LIVE",
    "PAUSED",
    "CLOSED",
    "AWARDED",
    "NO_WINNER",
    "FULFILLED",
    "FORFEITED",
    "CANCELLED",
)
FINAL_STATUSES: Final = frozenset({"CLOSED", "AWARDED", "NO_WINNER", "FULFILLED", "FORFEITED", "CANCELLED"})
ALLOWED_TRANSITIONS: Final[Mapping[str, frozenset[str]]] = {
    "DRAFT": frozenset({"SCHEDULED"}),
    "SCHEDULED": frozenset({"LIVE", "POSTPONED", "CANCELLED"}),
    "LIVE": frozenset({"PAUSED", "CLOSED", "AWARDED", "NO_WINNER", "CANCELLED"}),
    "PAUSED": frozenset({"LIVE", "CANCELLED"}),
    "CLOSED": frozenset({"AWARDED", "NO_WINNER"}),
    "AWARDED": frozenset({"FULFILLED", "FORFEITED"}),  # B10: delivered, or not claimed in 14 days
    "POSTPONED": frozenset(),
    "NO_WINNER": frozenset(),
    "FULFILLED": frozenset(),
    "FORFEITED": frozenset(),
    "CANCELLED": frozenset(),
}

GateOutcome = Literal["PASS", "POSTPONE"]
CloseCheck = Literal["CLOSE", "NOT_DUE", "NOT_LIVE"]
Command = Literal["pause", "resume", "cancel"]
CommandCheck = Literal["OK", "NOT_LIVE", "DEADLINE_PASSED", "NOT_PAUSED", "NOT_CANCELLABLE"]
_CANCELLABLE: Final = frozenset({"SCHEDULED", "LIVE", "PAUSED"})


def _require_status(status: str) -> str:
    if status not in ALLOWED_TRANSITIONS:
        raise ValueError(f"unknown drop status {status!r}")
    return status


def can_transition(old: str, new: str) -> bool:
    """Whether `old → new` is a lifecycle transition (a status set to itself is not a transition)."""
    return _require_status(new) in ALLOWED_TRANSITIONS[_require_status(old)]


# ------------------------------------------------------------------ funding gate and start
def gate_due(start_at: int, now: int) -> bool:
    """The funding gate is due from T−30 min (and stays due until it has run)."""
    return require_int(now, "now") >= require_int(start_at, "start_at") - FUNDING_GATE_LEAD_MS


def gate_outcome(active_registrations: int, min_registrations: int) -> GateOutcome:
    """PASS with at least `min_registrations` ACTIVE registrations, else POSTPONE (refund every entry fee)."""
    if require_int(active_registrations, "active_registrations") < 0:
        raise ValueError("active_registrations must be >= 0")
    if require_int(min_registrations, "min_registrations") < 0:
        raise ValueError("min_registrations must be >= 0")
    return "PASS" if active_registrations >= min_registrations else "POSTPONE"


def start_due(start_at: int, now: int) -> bool:
    """A SCHEDULED drop starts at `start_at`; a start missed while no engine ran happens late (plan D17)."""
    return require_int(now, "now") >= require_int(start_at, "start_at")


# ------------------------------------------------------------------ close
def close_check(status: str, now: int, deadline: int | None) -> CloseCheck:
    """TDD §5.3 under the drop's `FOR UPDATE`: close only a LIVE drop with `now >= deadline_at`. "NOT_DUE"
    means a bid moved the deadline (the timer re-arms); "NOT_LIVE" means there is nothing to close (paused,
    or another engine closed it)."""
    require_int(now, "now")
    if _require_status(status) != "LIVE":
        return "NOT_LIVE"
    if deadline is None:
        raise ValueError("a LIVE drop must have a deadline")
    return "CLOSE" if now >= require_int(deadline, "deadline") else "NOT_DUE"


def claim_deadline_ms(closed_at: int) -> int:
    """The winner's claim deadline (PRD §4.5): 14 days after the close."""
    return require_int(closed_at, "closed_at") + CLAIM_WINDOW_MS


# ------------------------------------------------------------------ admin commands
def command_check(command: str, status: str, now: int, deadline: int | None) -> CommandCheck:
    """Whether an admin `pause` / `resume` / `cancel` applies to the drop now (plan D10)."""
    require_int(now, "now")
    _require_status(status)
    if command == "pause":
        if status != "LIVE":
            return "NOT_LIVE"
        return "DEADLINE_PASSED" if _past(now, deadline) else "OK"
    if command == "resume":
        return "OK" if status == "PAUSED" else "NOT_PAUSED"
    if command == "cancel":
        if status not in _CANCELLABLE:
            return "NOT_CANCELLABLE"
        return "DEADLINE_PASSED" if status == "LIVE" and _past(now, deadline) else "OK"
    raise ValueError(f"unknown command {command!r}")


def _past(now: int, deadline: int | None) -> bool:
    if deadline is None:
        raise ValueError("a LIVE drop must have a deadline")
    return now >= require_int(deadline, "deadline")


# ------------------------------------------------------------------ phase.soon
@dataclass(frozen=True, slots=True)
class PhaseSoon:
    """The WS `phase.soon` facts: the phase that starts at `at_ms` (live time) and its reset."""

    next_phase_index: int
    at_ms: int
    new_reset_s: int


def current_phase_index(started_at: int, paused_total_ms: int, now: int, phases: Sequence[Phase]) -> int:
    """The phase a LIVE drop is in at `now` (paused time excluded)."""
    return phase_index(elapsed_since_start_ms(started_at, paused_total_ms, now), phases)


def _next_boundary(
    started_at: int,
    paused_total_ms: int,
    now: int,
    phases: Sequence[Phase],
    max_duration_s: int,
    announced_index: int,
) -> tuple[int, int] | None:
    """(phase index, absolute ms) of the next boundary before the safety stop not announced yet, or None."""
    if require_int(announced_index, "announced_index") < 0:
        raise ValueError("announced_index must be >= 0")
    require_phases(phases)
    at = next_phase_at(started_at, paused_total_ms, now, phases, max_duration_s)
    if at is None:
        return None
    index = phase_index(at - started_at - paused_total_ms, phases)
    if index <= announced_index:
        return None
    return index, at


def phase_soon_due_at(
    started_at: int,
    paused_total_ms: int,
    now: int,
    phases: Sequence[Phase],
    max_duration_s: int,
    announced_index: int,
) -> int | None:
    """When the next `phase.soon` is due (the boundary − 60 s; possibly already past), or None if there is
    nothing left to announce."""
    found = _next_boundary(started_at, paused_total_ms, now, phases, max_duration_s, announced_index)
    return None if found is None else found[1] - PHASE_SOON_LEAD_MS


def phase_soon(
    started_at: int,
    paused_total_ms: int,
    now: int,
    phases: Sequence[Phase],
    max_duration_s: int,
    announced_index: int,
) -> PhaseSoon | None:
    """The `phase.soon` to send now: the next boundary before the safety stop, if it is at most 60 s away
    and its phase index is above `announced_index` (`drops.phase_soon_index`). A boundary that already passed
    is never announced; after a resume the caller lowers `announced_index` to the current phase, so a
    boundary the pause moved is announced again."""
    found = _next_boundary(started_at, paused_total_ms, now, phases, max_duration_s, announced_index)
    if found is None:
        return None
    index, at = found
    if now < at - PHASE_SOON_LEAD_MS:
        return None
    return PhaseSoon(index, at, phases[index].reset_s)

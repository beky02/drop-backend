"""What a live snapshot shows of a drop's clock, per status (B08 plan D9; WS `snapshot`). Times are epoch ms.

Built on `core.clock`, so the snapshot and the bid path agree on every phase:

- SCHEDULED, POSTPONED, CANCELLED: no running clock. Every field is None, even for a CANCELLED drop that was
  LIVE (its stored times are history, not a clock).
- LIVE: at `now`, the DB clock read with the snapshot.
- PAUSED: frozen at `paused_at` (the `core.clock` rule: phases and the next-phase time stand still while
  paused), and `paused_at` is shown, so a client renders time left as `deadline_at - paused_at` and time to
  the next phase as `next_phase_at - paused_at`.
- CLOSED (reserved), AWARDED, NO_WINNER: frozen at the close; the deadline shown is the close; no next phase.
  FULFILLED and FORFEITED (B10's prize outcomes) are shown as AWARDED: the auction was won.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from app.core.clock import Phase, elapsed_since_start_ms, next_phase_at, phase_index

# The `status` enum of the WS snapshot (ws-events.schema.json), in the schema's order.
SNAPSHOT_STATUSES: Final = (
    "SCHEDULED",
    "POSTPONED",
    "LIVE",
    "PAUSED",
    "CLOSED",
    "AWARDED",
    "NO_WINNER",
    "CANCELLED",
)
_SHOWN_AS: Final = {"FULFILLED": "AWARDED", "FORFEITED": "AWARDED"}
_NO_CLOCK: Final = frozenset({"SCHEDULED", "POSTPONED", "CANCELLED"})


def public_status(status: str) -> str:
    """The status a snapshot shows. DRAFT (never public) and unknown statuses raise ValueError."""
    shown = _SHOWN_AS.get(status, status)
    if shown not in SNAPSHOT_STATUSES:
        raise ValueError("this status has no live view")
    return shown


@dataclass(frozen=True, slots=True)
class SnapshotClock:
    deadline_at: int | None
    paused_at: int | None
    phase_index: int | None
    reset_s: int | None
    next_phase_at: int | None


NO_CLOCK: Final = SnapshotClock(None, None, None, None, None)


def snapshot_clock(
    status: str,
    *,
    started_at: int | None,
    deadline_at: int | None,
    paused_at: int | None,
    paused_total_ms: int,
    closed_at: int | None,
    now: int,
    phases: Sequence[Phase],
    max_duration_s: int,
) -> SnapshotClock:
    """The snapshot's `deadlineAt`, `pausedAt`, `phaseIndex`, `resetS` and `nextPhaseAt` for a drop in
    `status`. `paused_total_ms` counts completed pauses only (as stored). Raises ValueError for a status with
    no live view, or a started status whose times are missing.
    """
    shown = public_status(status)
    if shown in _NO_CLOCK:
        return NO_CLOCK
    if started_at is None or deadline_at is None:
        raise ValueError(f"a {shown} drop has started_at and deadline_at")
    if shown == "LIVE":
        return _at(
            started_at, paused_total_ms, now, phases, max_duration_s, deadline=deadline_at, paused=None
        )
    if shown == "PAUSED":
        if paused_at is None:
            raise ValueError("a PAUSED drop has paused_at")
        return _at(
            started_at,
            paused_total_ms,
            paused_at,
            phases,
            max_duration_s,
            deadline=deadline_at,
            paused=paused_at,
        )
    # CLOSED, AWARDED, NO_WINNER. B07 closes with closed_at = deadline_at; without closed_at, the deadline.
    end = deadline_at if closed_at is None else closed_at
    index = phase_index(elapsed_since_start_ms(started_at, paused_total_ms, end), phases)
    return SnapshotClock(end, None, index, phases[index].reset_s, None)


def _at(
    started_at: int,
    paused_total_ms: int,
    at: int,
    phases: Sequence[Phase],
    max_duration_s: int,
    *,
    deadline: int,
    paused: int | None,
) -> SnapshotClock:
    index = phase_index(elapsed_since_start_ms(started_at, paused_total_ms, at), phases)
    upcoming = next_phase_at(started_at, paused_total_ms, at, phases, max_duration_s)
    return SnapshotClock(deadline, paused, index, phases[index].reset_s, upcoming)

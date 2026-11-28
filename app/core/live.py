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

`lobby_clock` is the lobby's view (B21a, ADR-019 §3: a LIVE or PAUSED drop seen by someone not in it): the
same clock, plus `join_open` (`core.schedule.join_open`'s rule: LIVE and before the deadline) and
`changes_at`, the next time the view changes with nothing else happening (the next phase, or 0:00 closing the
join), so a caller can tick then. None for any other status: the lobby is only for LIVE and PAUSED.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from app.core.clock import Phase, elapsed_since_start_ms, next_phase_at, phase_index
from app.core.schedule import join_open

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
        return _at(started_at, paused_total_ms, now, phases, deadline=deadline_at, paused=None)
    if shown == "PAUSED":
        if paused_at is None:
            raise ValueError("a PAUSED drop has paused_at")
        return _at(started_at, paused_total_ms, paused_at, phases, deadline=deadline_at, paused=paused_at)
    # CLOSED, AWARDED, NO_WINNER. B07 closes with closed_at = deadline_at; without closed_at, the deadline.
    end = deadline_at if closed_at is None else closed_at
    index = phase_index(elapsed_since_start_ms(started_at, paused_total_ms, end), phases)
    return SnapshotClock(end, None, index, phases[index].reset_s, None)


def _at(
    started_at: int,
    paused_total_ms: int,
    at: int,
    phases: Sequence[Phase],
    *,
    deadline: int,
    paused: int | None,
) -> SnapshotClock:
    index = phase_index(elapsed_since_start_ms(started_at, paused_total_ms, at), phases)
    upcoming = next_phase_at(started_at, paused_total_ms, at, phases)
    return SnapshotClock(deadline, paused, index, phases[index].reset_s, upcoming)


LOBBY_STATUSES: Final = ("LIVE", "PAUSED")  # the WS `lobbyFields.status` enum


@dataclass(frozen=True, slots=True)
class LobbyClock:
    deadline_at: int
    paused_at: int | None
    phase_index: int
    reset_s: int
    next_phase_at: int | None
    join_open: bool
    changes_at: int | None  # the next time a lobby ticks for the clock alone (None: PAUSED, or past 0:00)


def lobby_clock(
    status: str,
    *,
    started_at: int | None,
    deadline_at: int | None,
    paused_at: int | None,
    paused_total_ms: int,
    now: int,
    phases: Sequence[Phase],
) -> LobbyClock | None:
    """The lobby's clock fields at `now` (the DB clock, or the gateway's estimate of it), or None unless
    the drop is LIVE or PAUSED. LIVE changes on its own at the next phase and at the deadline (the join
    closes); past the deadline no more ticks are due (the phase may still move on with `now`, but the closer's
    `closed` follows). PAUSED stands still."""
    if status not in LOBBY_STATUSES:
        return None
    if started_at is None or deadline_at is None:
        raise ValueError(f"a {status} drop has started_at and deadline_at")
    shown_paused: int | None = None
    if status == "LIVE":
        at = now
    elif paused_at is None:
        raise ValueError("a PAUSED drop has paused_at")
    else:
        at, shown_paused = paused_at, paused_at  # frozen at the pause, as the snapshot is
    index = phase_index(elapsed_since_start_ms(started_at, paused_total_ms, at), phases)
    upcoming_phase = next_phase_at(started_at, paused_total_ms, at, phases)
    # registration_opens_at only matters while SCHEDULED: for LIVE and PAUSED the rule is the deadline alone
    open_now = join_open(status, now, deadline_at, now)
    changes_at = None
    if open_now:  # LIVE before 0:00: the next phase, or 0:00 itself (deadline_at > now here)
        changes_at = deadline_at if upcoming_phase is None else min(upcoming_phase, deadline_at)
    return LobbyClock(
        deadline_at=deadline_at,
        paused_at=shown_paused,
        phase_index=index,
        reset_s=phases[index].reset_s,
        next_phase_at=upcoming_phase,
        join_open=open_now,
        changes_at=changes_at,
    )

"""Drop schedule guardrails for admin create/publish (PRD §4.2, §4.3; B05 plan D4, D6).

Times are integer epoch milliseconds (like `core.clock`); the caller floors the DB clock with `to_ms`.

Phases (`validate_phases`), checked in this order, first failure wins:
1. `MAX_DURATION_OUT_OF_RANGE`: admin create's `maxDurationS` is 1..10800 s (the old safety stop: stored, but
   the clock ignores it since B26a, ADR-020; B26c refuses the field).
2. `PHASES_LENGTH`: 1..8 phases.
3. `FIRST_PHASE_NOT_AT_0`: the clock starts in a phase.
4. Phase by phase, in list order: `RESET_BELOW_30S` (below `MIN_RESET_S`, 10 s since B26: "Last call"
   resets to 0:10, ADR-020; the code keeps its old name, the API's `guardrail.reset_below_30s`, until B26c
   renames it with admin create's changes), `PHASES_NOT_INCREASING` (`from_s` strictly increasing),
   `RESET_INCREASES` (the clock steps down, never up), `PHASE_AFTER_SAFETY_STOP` (a phase that would never
   start).
5. `MAX_DURATION_OUT_OF_RANGE` again if the first reset doesn't fit in the safety stop (the first deadline
   would be cut short).

The result names the phase index for the per-phase rules, so the API can point at the field.

`max_duration_s=None` (B18, G3) skips the three safety-stop rules (1, the per-phase `PHASE_AFTER_SAFETY_STOP`,
5) and keeps the others in the same order: the default drop terms are checked so at start-up. The clock has no
hard stop since B26a (ADR-020); admin create still checks `maxDurationS` until B26c passes None everywhere.

Phase kinds (`validate_phase_kinds`, joint plan A3): `PHASE_KINDS` in that order, each at most once, the last
one FINAL or LAST, so 1–5 phases. B26c wires it into admin create; B18 checks the default drop terms with it.

The kinds a drop is served with (`phase_kinds`, B26b): its stored kinds when they are whole and valid; else,
for a drop stored without them (made before B26b, or by admin create until B26c), by its number of phases
(`default_kinds`, anchored at the end: five → all five, 1–4 → the first n−1 of WARMUP, HEATING, HOT, then
FINAL); else none (6–8 phases, which admin create accepts until B26c: no valid naming exists). Never hashed.

The schedule (`validate_schedule`, admin create and publish): the start in the future and at least
`MIN_START_LEAD_MS` (15 min) away, registration opening before it. B25a (no funding gate, O6): the 30 minutes
were the T−30 gate's window (B07 plan D3), and registration had to open by T−30 min; what is left is players'
notice (B25a plan D2): `REMINDER_15M` is sent between T−15 and T−10 min, so a start less than 10 minutes away
would never get it. A join stays open while the drop is LIVE (ADR-019), so a late opening loses nobody.

A postpone's new start (`validate_postpone`, B25, ADR-020 §5): later than the drop's current start
(`START_NOT_LATER`), then admin create's schedule rules (`validate_schedule`) with the drop's own
`registration_opens_at`. No cap on how far ahead or how often (the owner, 1 Dec 2026).
"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise
from typing import Final, Literal, TypeGuard

from app.core.clock import Phase
from app.core.money import require_int

MIN_RESET_S: Final = 10  # B26 (ADR-020): Last call's 0:10; 30 s before
MIN_START_LEAD_MS: Final = 15 * 60 * 1000  # B25a plan D2: players' notice; the funding gate's 30 min before
MAX_PHASES: Final = 8
MAX_DURATION_S: Final = 10_800
PhaseKind = Literal["WARMUP", "HEATING", "HOT", "FINAL", "LAST"]
PHASE_KINDS: Final[tuple[PhaseKind, ...]] = ("WARMUP", "HEATING", "HOT", "FINAL", "LAST")
_ENDING_KINDS: Final = frozenset({"FINAL", "LAST"})

PhaseCheck = Literal[
    "OK",
    "MAX_DURATION_OUT_OF_RANGE",
    "PHASES_LENGTH",
    "FIRST_PHASE_NOT_AT_0",
    "RESET_BELOW_30S",
    "PHASES_NOT_INCREASING",
    "RESET_INCREASES",
    "PHASE_AFTER_SAFETY_STOP",
]
KindCheck = Literal["OK", "KINDS_LENGTH", "KIND_UNKNOWN", "KINDS_NOT_IN_ORDER", "LAST_KIND_NOT_FINAL"]
ScheduleCheck = Literal[
    "OK",
    "START_NOT_IN_FUTURE",
    "START_TOO_SOON",
    "REGISTRATION_NOT_BEFORE_START",
]
PostponeCheck = ScheduleCheck | Literal["START_NOT_LATER"]


def validate_phases(phases: Sequence[Phase], max_duration_s: int | None) -> tuple[PhaseCheck, int | None]:
    """`("OK", None)` or the first broken rule and the index of the phase that breaks it (None if global).
    `max_duration_s=None`: no safety stop, so its three rules are skipped."""
    for p in phases:
        require_int(p.from_s, "phase.from_s")
        require_int(p.reset_s, "phase.reset_s")
    stop = None if max_duration_s is None else require_int(max_duration_s, "max_duration_s")
    if stop is not None and not 1 <= stop <= MAX_DURATION_S:
        return "MAX_DURATION_OUT_OF_RANGE", None
    if not 1 <= len(phases) <= MAX_PHASES:
        return "PHASES_LENGTH", None
    if phases[0].from_s != 0:
        return "FIRST_PHASE_NOT_AT_0", 0
    if phases[0].reset_s < MIN_RESET_S:
        return "RESET_BELOW_30S", 0
    for i, (prev, cur) in enumerate(pairwise(phases), start=1):
        if cur.reset_s < MIN_RESET_S:
            return "RESET_BELOW_30S", i
        if cur.from_s <= prev.from_s:
            return "PHASES_NOT_INCREASING", i
        if cur.reset_s > prev.reset_s:
            return "RESET_INCREASES", i
        if stop is not None and cur.from_s >= stop:
            return "PHASE_AFTER_SAFETY_STOP", i
    if stop is not None and phases[0].reset_s > stop:
        return "MAX_DURATION_OUT_OF_RANGE", None
    return "OK", None


def validate_phase_kinds(kinds: Sequence[str]) -> KindCheck:
    """'OK' or the first broken rule: 1–5 kinds, each one of `PHASE_KINDS`, strictly in that order (so each at
    most once), the last FINAL or LAST."""
    if not 1 <= len(kinds) <= len(PHASE_KINDS):
        return "KINDS_LENGTH"
    if any(kind not in PHASE_KINDS for kind in kinds):
        return "KIND_UNKNOWN"
    ranks = [PHASE_KINDS.index(kind) for kind in kinds]
    if any(b <= a for a, b in pairwise(ranks)):
        return "KINDS_NOT_IN_ORDER"
    if kinds[-1] not in _ENDING_KINDS:
        return "LAST_KIND_NOT_FINAL"
    return "OK"


def _is_kind(value: object) -> TypeGuard[PhaseKind]:
    return isinstance(value, str) and value in PHASE_KINDS


def default_kinds(count: int) -> tuple[PhaseKind, ...] | None:
    """The kinds of a drop of `count` phases stored without them (B26b plan D1): five → the five; 1–4 → the
    first `count − 1` of WARMUP, HEATING, HOT, then FINAL (four → the defaults before B26a); else None (D2: no
    valid naming of 0 or of 6–8 phases). Every result passes `validate_phase_kinds`."""
    if require_int(count, "count") == len(PHASE_KINDS):
        return PHASE_KINDS
    if 1 <= count < len(PHASE_KINDS):
        return (*PHASE_KINDS[: count - 1], "FINAL")
    return None


def phase_kinds(stored: Sequence[object]) -> tuple[PhaseKind, ...] | None:
    """The kinds a drop's phases are served with (B26b): `stored` holds each phase's stored kind (None where
    it has none). The stored kinds when every phase has one and they pass `validate_phase_kinds`; else
    `default_kinds` of the number of phases."""
    kinds = tuple(k for k in stored if _is_kind(k))
    if len(kinds) == len(stored) and validate_phase_kinds(kinds) == "OK":
        return kinds
    return default_kinds(len(stored))


def kind_at(kinds: Sequence[PhaseKind] | None, index: int) -> PhaseKind | None:
    """Phase `index`'s kind as sent (B26b): None for a drop `phase_kinds` can't name (plan D2). A negative
    index is a caller bug (IndexError), not the last phase."""
    if require_int(index, "index") < 0:
        raise IndexError("index must be >= 0")
    return None if kinds is None else kinds[index]


def validate_schedule(registration_opens_at: int, start_at: int, now: int) -> ScheduleCheck:
    """A new or published drop starts in the future, at least `MIN_START_LEAD_MS` (15 min) away, and
    registration opens before it starts (B25a: no T−30 rule, the funding gate is gone). Start rules first,
    then the registration rule; the first failure wins."""
    require_int(registration_opens_at, "registration_opens_at")
    if require_int(start_at, "start_at") <= require_int(now, "now"):
        return "START_NOT_IN_FUTURE"
    if start_at - now < MIN_START_LEAD_MS:
        return "START_TOO_SOON"
    if registration_opens_at >= start_at:
        return "REGISTRATION_NOT_BEFORE_START"
    return "OK"


def validate_postpone(
    current_start_at: int, new_start_at: int, registration_opens_at: int, now: int
) -> PostponeCheck:
    """A postpone's new start (B25): later than the current start (`START_NOT_LATER`), then admin create's
    schedule rules (`validate_schedule`: in the future, at least 15 min away, registration opening before
    it, which always holds for a start that only moves later). No upper bound (the owner,
    1 Dec 2026: no cap). The caller checks the drop's status and that its current start hasn't come."""
    if require_int(new_start_at, "new_start_at") <= require_int(current_start_at, "current_start_at"):
        return "START_NOT_LATER"
    return validate_schedule(registration_opens_at, new_start_at, now)


def join_open(status: str, registration_opens_at: int, deadline_at: int | None, now: int) -> bool:
    """Joining is open now (ADR-019 §1, O3; B20a): SCHEDULED from `registration_opens_at`, also past the start
    until the engine starts the drop, and LIVE before `deadline_at`. At 0:00 it is closed, as a bid would be
    TOO_LATE (O31). Closed while PAUSED (O3), CANCELLED, over, and for the old POSTPONED status (B25 keeps a
    postponed drop SCHEDULED). `DropSummary.joinOpen` and the join's two checks (unlocked, then under the drop
    lock) all use it."""
    require_int(registration_opens_at, "registration_opens_at")
    require_int(now, "now")
    if deadline_at is not None:
        require_int(deadline_at, "deadline_at")
    if status == "SCHEDULED":
        return registration_opens_at <= now
    if status == "LIVE":
        return deadline_at is not None and now < deadline_at
    return False


def join_exclusive(status: str, start_at: int, now: int) -> bool:
    """Whether a join takes the drop `FOR UPDATE` rather than `FOR SHARE` (B20a, D1): from the start time on,
    so LIVE, or SCHEDULED at or past `start_at` (the engine is about to start it). A new `FOR SHARE` is
    granted ahead of a waiting `FOR UPDATE`, so share-locking joins could keep a bid, the close or the start
    waiting for as long as they kept coming; `FOR UPDATE` requests queue in turn. Before the start time
    nothing that bids or closes waits on the row, and joins share it (B05)."""
    require_int(start_at, "start_at")
    require_int(now, "now")
    return status == "LIVE" or (status == "SCHEDULED" and now >= start_at)

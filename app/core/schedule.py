"""Drop schedule guardrails for admin create/publish (PRD §4.2, §4.3; B05 plan D4, D6).

Times are integer epoch milliseconds (like `core.clock`); the caller floors the DB clock with `to_ms`.

Phases (`validate_phases`; admin create, publish and the default drop terms at start-up), checked in this
order, first failure wins:
1. `PHASES_LENGTH`: 1..`MAX_PHASES` phases, one per kind (5; 8 before B26c).
2. `FIRST_PHASE_NOT_AT_0`: the clock starts in a phase.
3. Phase by phase, in list order: `RESET_TOO_SHORT` (below `MIN_RESET_S`, 10 s since B26a: "Last call" resets
   to 0:10, ADR-020; `RESET_BELOW_30S` before B26c), `RESET_TOO_LONG` (above `MAX_RESET_S`, an hour); from the
   second phase on, `PHASES_NOT_INCREASING` (`from_s` strictly increasing), `RESET_INCREASES` (the clock steps
   down, never up), `PHASE_TOO_LATE` (`from_s` above `MAX_FROM_S`, three hours).

The result names the phase index for the per-phase rules, so the API can point at the field. B26c (ADR-020):
no safety stop, so its rules (`MAX_DURATION_OUT_OF_RANGE`, `PHASE_AFTER_SAFETY_STOP`) went with admin create's
`maxDurationS`, and the two caps bound what the clock's arithmetic receives instead (the safety stop's 10800 s
bounded every `from_s` and the first reset until then): a reset of an hour at most (12× the default Warm-up
5:00; a countdown within 60:00), a phase starting within three hours (refuses nothing the safety stop took).

Phase kinds (`validate_phase_kinds`, joint plan A3): `PHASE_KINDS` in that order, each at most once, the last
one FINAL or LAST, so 1–5 phases; with the index of the first bad kind. Admin create takes one per phase
(B26c), and B18 checks the default drop terms with it. A DRAFT's stored kinds at publish
(`validate_stored_kinds`): none stored (a DRAFT made before B26c) passes, as `phase_kinds` names it by count;
otherwise the kind rule, so a partial set (only through SQL) is refused.

The kinds a drop is served with (`phase_kinds`, B26b): its stored kinds when they are whole and valid; else,
for a drop stored without them (made before B26c), by its number of phases (`default_kinds`, anchored at the
end: five → all five, 1–4 → the first n−1 of WARMUP, HEATING, HOT, then FINAL); else none (6–8 phases, which
admin create accepted before B26c: no valid naming exists). Never hashed.

The schedule (`validate_schedule`, admin create and publish): the start in the future and at least the lead
away, registration opening before it. B25a (no funding gate, O6): the 30 minutes were the T−30 gate's window
(B07 plan D3), and registration had to open by T−30 min; what is left is players' notice (B25a plan D2):
`REMINDER_15M` is sent between T−15 and T−10 min, so a start less than 10 minutes away would never get it. A
join stays open while the drop is LIVE (ADR-019), so a late opening loses nobody. B25e: the lead is the
caller's (`lead_ms`, the server's `MIN_START_LEAD_S`), by default `MIN_START_LEAD_MS` (15 min), which
production never goes below; a test environment may take 1 minute, and a drop that close gets no reminder.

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
MAX_RESET_S: Final = 3_600  # B26c plan D2: an hour (12× the default Warm-up 5:00)
MAX_FROM_S: Final = 10_800  # B26c plan D2: three hours (the old safety stop's bound on every phase start)
MIN_START_LEAD_MS: Final = 15 * 60 * 1000  # B25a plan D2: players' notice; the funding gate's 30 min before
PhaseKind = Literal["WARMUP", "HEATING", "HOT", "FINAL", "LAST"]
PHASE_KINDS: Final[tuple[PhaseKind, ...]] = ("WARMUP", "HEATING", "HOT", "FINAL", "LAST")
MAX_PHASES: Final = len(PHASE_KINDS)  # B26c: one kind per phase (8 before)
_ENDING_KINDS: Final = frozenset({"FINAL", "LAST"})

PhaseCheck = Literal[
    "OK",
    "PHASES_LENGTH",
    "FIRST_PHASE_NOT_AT_0",
    "RESET_TOO_SHORT",
    "RESET_TOO_LONG",
    "PHASES_NOT_INCREASING",
    "RESET_INCREASES",
    "PHASE_TOO_LATE",
]
KindCheck = Literal["OK", "KINDS_LENGTH", "KIND_UNKNOWN", "KINDS_NOT_IN_ORDER", "LAST_KIND_NOT_FINAL"]
ScheduleCheck = Literal[
    "OK",
    "START_NOT_IN_FUTURE",
    "START_TOO_SOON",
    "REGISTRATION_NOT_BEFORE_START",
]
PostponeCheck = ScheduleCheck | Literal["START_NOT_LATER"]


def _reset_check(reset_s: int) -> PhaseCheck:
    if reset_s < MIN_RESET_S:
        return "RESET_TOO_SHORT"
    if reset_s > MAX_RESET_S:
        return "RESET_TOO_LONG"
    return "OK"


def validate_phases(phases: Sequence[Phase]) -> tuple[PhaseCheck, int | None]:
    """`("OK", None)` or the first broken rule and the index of the phase that breaks it (None if global)."""
    for p in phases:
        require_int(p.from_s, "phase.from_s")
        require_int(p.reset_s, "phase.reset_s")
    if not 1 <= len(phases) <= MAX_PHASES:
        return "PHASES_LENGTH", None
    if phases[0].from_s != 0:
        return "FIRST_PHASE_NOT_AT_0", 0
    if (check := _reset_check(phases[0].reset_s)) != "OK":
        return check, 0
    for i, (prev, cur) in enumerate(pairwise(phases), start=1):
        if (check := _reset_check(cur.reset_s)) != "OK":
            return check, i
        if cur.from_s <= prev.from_s:
            return "PHASES_NOT_INCREASING", i
        if cur.reset_s > prev.reset_s:
            return "RESET_INCREASES", i
        if cur.from_s > MAX_FROM_S:
            return "PHASE_TOO_LATE", i
    return "OK", None


def _is_kind(value: object) -> TypeGuard[PhaseKind]:
    return isinstance(value, str) and value in PHASE_KINDS


def validate_phase_kinds(kinds: Sequence[object]) -> tuple[KindCheck, int | None]:
    """`("OK", None)` or the first broken rule and the index of the first kind that breaks it (None for the
    length): 1–5 kinds, each one of `PHASE_KINDS` (anything else, None included, is `KIND_UNKNOWN`), strictly
    in that order (so each at most once), the last FINAL or LAST."""
    if not 1 <= len(kinds) <= len(PHASE_KINDS):
        return "KINDS_LENGTH", None
    known: list[PhaseKind] = []
    for i, kind in enumerate(kinds):
        if not _is_kind(kind):
            return "KIND_UNKNOWN", i
        known.append(kind)
    ranks = [PHASE_KINDS.index(kind) for kind in known]
    for i, (a, b) in enumerate(pairwise(ranks), start=1):
        if b <= a:
            return "KINDS_NOT_IN_ORDER", i
    if known[-1] not in _ENDING_KINDS:
        return "LAST_KIND_NOT_FINAL", len(known) - 1
    return "OK", None


def validate_stored_kinds(stored: Sequence[object]) -> tuple[KindCheck, int | None]:
    """A DRAFT's stored kinds at publish (B26c plan D1), one entry per phase (None where it has none): none
    stored (made before B26c) is `("OK", None)`, as `phase_kinds` names such a drop by its number of phases
    (the phase rules check that number); otherwise `validate_phase_kinds`, so a partial set is refused."""
    if all(kind is None for kind in stored):
        return "OK", None
    return validate_phase_kinds(stored)


def default_kinds(count: int) -> tuple[PhaseKind, ...] | None:
    """The kinds of a drop of `count` phases stored without them (B26b plan D1): five → the five; 1–4 → the
    first `count − 1` of WARMUP, HEATING, HOT, then FINAL (four → the defaults before B26a); else None (D2: no
    valid naming of 0 or of 6–8 phases, which only drops made before B26c can have). Every result passes
    `validate_phase_kinds`."""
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
    if len(kinds) == len(stored) and validate_phase_kinds(kinds)[0] == "OK":
        return kinds
    return default_kinds(len(stored))


def kind_at(kinds: Sequence[PhaseKind] | None, index: int) -> PhaseKind | None:
    """Phase `index`'s kind as sent (B26b): None for a drop `phase_kinds` can't name (plan D2). A negative
    index is a caller bug (IndexError), not the last phase."""
    if require_int(index, "index") < 0:
        raise IndexError("index must be >= 0")
    return None if kinds is None else kinds[index]


def _lead(lead_ms: int) -> int:
    if require_int(lead_ms, "lead_ms") < 0:
        raise ValueError("lead_ms must be >= 0")
    return lead_ms


def validate_schedule(
    registration_opens_at: int, start_at: int, now: int, *, lead_ms: int = MIN_START_LEAD_MS
) -> ScheduleCheck:
    """A new or published drop starts in the future, at least `lead_ms` away (the server's start lead, B25e;
    by default `MIN_START_LEAD_MS`, 15 min), and registration opens before it starts (B25a: no T−30 rule, the
    funding gate is gone). Start rules first, then the registration rule; the first failure wins."""
    require_int(registration_opens_at, "registration_opens_at")
    lead = _lead(lead_ms)
    if require_int(start_at, "start_at") <= require_int(now, "now"):
        return "START_NOT_IN_FUTURE"
    if start_at - now < lead:
        return "START_TOO_SOON"
    if registration_opens_at >= start_at:
        return "REGISTRATION_NOT_BEFORE_START"
    return "OK"


def validate_postpone(
    current_start_at: int,
    new_start_at: int,
    registration_opens_at: int,
    now: int,
    *,
    lead_ms: int = MIN_START_LEAD_MS,
) -> PostponeCheck:
    """A postpone's new start (B25): later than the current start (`START_NOT_LATER`), then admin create's
    schedule rules (`validate_schedule` with the same `lead_ms`: in the future, at least the lead away,
    registration opening before it, which always holds for a start that only moves later). No upper bound
    (the owner, 1 Dec 2026: no cap). The caller checks the drop's status and that its current start hasn't
    come."""
    _lead(lead_ms)
    if require_int(new_start_at, "new_start_at") <= require_int(current_start_at, "current_start_at"):
        return "START_NOT_LATER"
    return validate_schedule(registration_opens_at, new_start_at, now, lead_ms=lead_ms)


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

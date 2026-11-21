"""Drop schedule guardrails for admin create/publish (PRD §4.2, §4.3; B05 plan D4, D6).

Times are integer epoch milliseconds (like `core.clock`); the caller floors the DB clock with `to_ms`.

Phases (`validate_phases`), checked in this order, first failure wins:
1. `MAX_DURATION_OUT_OF_RANGE`: the safety stop is 1..10800 s (PRD: "cannot run longer than 3 hours").
2. `PHASES_LENGTH`: 1..8 phases.
3. `FIRST_PHASE_NOT_AT_0`: the clock starts in a phase.
4. Phase by phase, in list order: `RESET_BELOW_30S` (PRD: "30 seconds is the minimum reset"),
   `PHASES_NOT_INCREASING` (`from_s` strictly increasing), `RESET_INCREASES` (the clock steps down, never
   up), `PHASE_AFTER_SAFETY_STOP` (a phase that would never start).
5. `MAX_DURATION_OUT_OF_RANGE` again if the first reset doesn't fit in the safety stop (the first deadline
   would be cut short).

The result names the phase index for the per-phase rules, so the API can point at the field.
"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise
from typing import Final, Literal

from app.core.clock import Phase
from app.core.lifecycle import FUNDING_GATE_LEAD_MS
from app.core.money import require_int

MIN_RESET_S: Final = 30
MAX_PHASES: Final = 8
MAX_DURATION_S: Final = 10_800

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
ScheduleCheck = Literal[
    "OK",
    "START_NOT_IN_FUTURE",
    "START_TOO_SOON",
    "REGISTRATION_NOT_BEFORE_START",
    "REGISTRATION_AFTER_FUNDING_GATE",
]


def validate_phases(phases: Sequence[Phase], max_duration_s: int) -> tuple[PhaseCheck, int | None]:
    """`("OK", None)` or the first broken rule and the index of the phase that breaks it (None if global)."""
    for p in phases:
        require_int(p.from_s, "phase.from_s")
        require_int(p.reset_s, "phase.reset_s")
    if not 1 <= require_int(max_duration_s, "max_duration_s") <= MAX_DURATION_S:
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
        if cur.from_s >= max_duration_s:
            return "PHASE_AFTER_SAFETY_STOP", i
    if phases[0].reset_s > max_duration_s:
        return "MAX_DURATION_OUT_OF_RANGE", None
    return "OK", None


def validate_schedule(registration_opens_at: int, start_at: int, now: int) -> ScheduleCheck:
    """A new or published drop starts in the future, registration opens before it starts, and the funding gate
    (T−30 min, B07 plan D3) has a full window: the start is at least 30 min away and registration opens at or
    before T−30 min. Start rules first, then registration rules; the first failure wins."""
    require_int(registration_opens_at, "registration_opens_at")
    if require_int(start_at, "start_at") <= require_int(now, "now"):
        return "START_NOT_IN_FUTURE"
    if start_at - now < FUNDING_GATE_LEAD_MS:
        return "START_TOO_SOON"
    if registration_opens_at >= start_at:
        return "REGISTRATION_NOT_BEFORE_START"
    if registration_opens_at > start_at - FUNDING_GATE_LEAD_MS:
        return "REGISTRATION_AFTER_FUNDING_GATE"
    return "OK"


def registration_open(registration_opens_at: int, start_at: int, now: int) -> bool:
    """Join window `[registration_opens_at, start_at)`: it closes at the start (PRD §1.1, TDD §5.5)."""
    require_int(registration_opens_at, "registration_opens_at")
    require_int(start_at, "start_at")
    return registration_opens_at <= require_int(now, "now") < start_at

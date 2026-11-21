"""`app.core.schedule`: phase, safety-stop and schedule guardrails for admin drop creation (B05 D4, D6)."""

from __future__ import annotations

import pytest

from app.core.clock import DEFAULT_MAX_DURATION_S, DEFAULT_PHASES, Phase
from app.core.lifecycle import FUNDING_GATE_LEAD_MS as GATE
from app.core.schedule import (
    MAX_DURATION_S,
    MAX_PHASES,
    MIN_RESET_S,
    registration_open,
    validate_phases,
    validate_schedule,
)


def P(*pairs: tuple[int, int]) -> tuple[Phase, ...]:  # noqa: N802 - reads like a literal
    return tuple(Phase(f, r) for f, r in pairs)


def test_constants_follow_the_prd() -> None:
    assert MIN_RESET_S == 30  # PRD §4.3: "30 seconds is the minimum reset"
    assert MAX_DURATION_S == DEFAULT_MAX_DURATION_S == 10_800  # "cannot run longer than 3 hours"
    assert MAX_PHASES == 8


def test_default_phases_are_valid() -> None:
    assert validate_phases(DEFAULT_PHASES, DEFAULT_MAX_DURATION_S) == ("OK", None)


@pytest.mark.parametrize(
    ("phases", "max_duration_s", "expected"),
    [
        (P((0, 300)), 10_800, ("OK", None)),
        (P((0, 30)), 30, ("OK", None)),  # the smallest drop: one 30 s phase, a 30 s safety stop
        (P((0, 300), (1200, 300)), 10_800, ("OK", None)),  # equal resets are not "increasing"
        (P(*((i * 60, 300 - i * 10) for i in range(8))), 10_800, ("OK", None)),  # 8 phases
        ((), 10_800, ("PHASES_LENGTH", None)),
        (P(*((i * 60, 300) for i in range(9))), 10_800, ("PHASES_LENGTH", None)),
        (P((10, 300)), 10_800, ("FIRST_PHASE_NOT_AT_0", 0)),
        (P((0, 29)), 10_800, ("RESET_BELOW_30S", 0)),
        (P((0, 300), (1200, 29)), 10_800, ("RESET_BELOW_30S", 1)),
        (P((0, 300), (0, 180)), 10_800, ("PHASES_NOT_INCREASING", 1)),
        (P((0, 300), (1200, 180), (600, 60)), 10_800, ("PHASES_NOT_INCREASING", 2)),
        (P((0, 180), (1200, 300)), 10_800, ("RESET_INCREASES", 1)),
        (P((0, 300), (10_800, 30)), 10_800, ("PHASE_AFTER_SAFETY_STOP", 1)),
        (P((0, 300), (3600, 30)), 3600, ("PHASE_AFTER_SAFETY_STOP", 1)),
        (P((0, 300)), 0, ("MAX_DURATION_OUT_OF_RANGE", None)),
        (P((0, 300)), 10_801, ("MAX_DURATION_OUT_OF_RANGE", None)),
        # the first reset must fit in the safety stop
        (P((0, 300)), 299, ("MAX_DURATION_OUT_OF_RANGE", None)),
    ],
)
def test_validate_phases(
    phases: tuple[Phase, ...], max_duration_s: int, expected: tuple[str, int | None]
) -> None:
    assert validate_phases(phases, max_duration_s) == expected


def test_checks_run_in_a_fixed_order() -> None:
    """The first broken rule wins, so the admin console always sees the same error for the same form."""
    # duration first, then length, then the first phase, then phase by phase
    assert validate_phases((), 0) == ("MAX_DURATION_OUT_OF_RANGE", None)
    assert validate_phases(P((5, 10)), 10_800) == ("FIRST_PHASE_NOT_AT_0", 0)
    # inside one phase: reset minimum, then ordering, then step-down, then the safety stop
    assert validate_phases(P((0, 300), (0, 10)), 10_800) == ("RESET_BELOW_30S", 1)
    assert validate_phases(P((0, 300), (0, 400)), 10_800) == ("PHASES_NOT_INCREASING", 1)
    assert validate_phases(P((0, 300), (20_000, 400)), 10_800) == ("RESET_INCREASES", 1)
    # an earlier phase's problem wins over a later one's
    assert validate_phases(P((0, 300), (60, 10), (30, 10)), 10_800) == ("RESET_BELOW_30S", 1)


@pytest.mark.parametrize("bad", [1.5, "60", True, None])
def test_phase_fields_must_be_ints(bad: object) -> None:
    with pytest.raises(TypeError):
        validate_phases((Phase(0, bad),), 10_800)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        validate_phases((Phase(bad, 300),), 10_800)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        validate_phases(DEFAULT_PHASES, bad)  # type: ignore[arg-type]


# ------------------------------------------------------------------ schedule (epoch ms)
NOW = 1_800_000_000_000
HOUR = 3_600_000


@pytest.mark.parametrize(
    ("opens", "start", "expected"),
    [
        (NOW - HOUR, NOW + HOUR, "OK"),  # already open
        (NOW + HOUR, NOW + 2 * HOUR, "OK"),  # opens later
        (NOW + 2 * HOUR - GATE, NOW + 2 * HOUR, "OK"),  # B07: opens exactly at the funding gate
        (NOW - HOUR, NOW + GATE, "OK"),  # B07: exactly 30 min ahead
        (NOW - 2 * HOUR, NOW, "START_NOT_IN_FUTURE"),  # starting right now is too late
        (NOW - 2 * HOUR, NOW - 1, "START_NOT_IN_FUTURE"),
        (NOW - HOUR, NOW + GATE - 1, "START_TOO_SOON"),  # B07: the funding gate would run at once
        (NOW - HOUR, NOW + 1, "START_TOO_SOON"),
        (NOW + HOUR, NOW + HOUR, "REGISTRATION_NOT_BEFORE_START"),
        (NOW + 2 * HOUR, NOW + HOUR, "REGISTRATION_NOT_BEFORE_START"),
        (NOW + 2 * HOUR - GATE + 1, NOW + 2 * HOUR, "REGISTRATION_AFTER_FUNDING_GATE"),  # B07
        (NOW + 2 * HOUR - 1, NOW + 2 * HOUR, "REGISTRATION_AFTER_FUNDING_GATE"),  # a 1 ms window: too late
        (NOW + 2 * HOUR, NOW, "START_NOT_IN_FUTURE"),  # both broken: the start wins
        (NOW + 2 * HOUR, NOW + 1, "START_TOO_SOON"),  # the start rules come before the registration rules
    ],
)
def test_validate_schedule(opens: int, start: int, expected: str) -> None:
    assert validate_schedule(opens, start, NOW) == expected


@pytest.mark.parametrize(
    ("opens", "start", "now", "expected"),
    [
        (NOW, NOW + HOUR, NOW, True),  # opens exactly now: open
        (NOW, NOW + HOUR, NOW - 1, False),  # 1 ms before it opens
        (NOW, NOW + HOUR, NOW + HOUR - 1, True),  # last ms before the start
        (NOW, NOW + HOUR, NOW + HOUR, False),  # at the start: closed (PRD §1.1 "closes at start")
    ],
)
def test_registration_open(opens: int, start: int, now: int, expected: bool) -> None:
    assert registration_open(opens, start, now) is expected


@pytest.mark.parametrize("bad", [1.0, "1", True, None])
def test_schedule_times_must_be_ints(bad: object) -> None:
    for args in ((bad, NOW + HOUR, NOW), (NOW, bad, NOW), (NOW, NOW + HOUR, bad)):
        with pytest.raises(TypeError):
            validate_schedule(*args)
        with pytest.raises(TypeError):
            registration_open(*args)

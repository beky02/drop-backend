"""`app.core.schedule`: phase, `maxDurationS` and schedule guardrails for admin drop creation (B05 D4, D6)."""

from __future__ import annotations

import pytest

from app.core.clock import DEFAULT_PHASES, Phase
from app.core.schedule import (
    MAX_DURATION_S,
    MAX_PHASES,
    MIN_RESET_S,
    MIN_START_LEAD_MS,
    PHASE_KINDS,
    PhaseKind,
    default_kinds,
    join_exclusive,
    join_open,
    kind_at,
    phase_kinds,
    validate_phase_kinds,
    validate_phases,
    validate_postpone,
    validate_schedule,
)


def P(*pairs: tuple[int, int]) -> tuple[Phase, ...]:  # noqa: N802 - reads like a literal
    return tuple(Phase(f, r) for f, r in pairs)


def test_constants_follow_the_prd() -> None:
    assert MIN_RESET_S == 10  # B26a (ADR-020, PRD §4.3): Last call's 0:10 is the minimum reset
    assert MAX_DURATION_S == 10_800  # admin create's `maxDurationS` bound until B26c (no longer a stop)
    assert MAX_PHASES == 8
    assert MIN_START_LEAD_MS == 15 * 60_000  # B25a D2: players' notice (REMINDER_15M), no funding gate



def test_default_phases_are_valid() -> None:
    assert validate_phases(DEFAULT_PHASES, MAX_DURATION_S) == ("OK", None)  # five, Last call 0:10 last
    assert validate_phases(DEFAULT_PHASES, None) == ("OK", None)


@pytest.mark.parametrize(
    ("phases", "max_duration_s", "expected"),
    [
        (P((0, 300)), 10_800, ("OK", None)),
        (P((0, 30)), 30, ("OK", None)),
        (P((0, 10)), 10, ("OK", None)),  # the smallest drop: one 10 s phase (B26a), a 10 s maxDurationS
        (P((0, 300), (3600, 10)), 10_800, ("OK", None)),  # a 10 s Last call
        (P((0, 300), (1200, 300)), 10_800, ("OK", None)),  # equal resets are not "increasing"
        (P(*((i * 60, 300 - i * 10) for i in range(8))), 10_800, ("OK", None)),  # 8 phases
        ((), 10_800, ("PHASES_LENGTH", None)),
        (P(*((i * 60, 300) for i in range(9))), 10_800, ("PHASES_LENGTH", None)),
        (P((10, 300)), 10_800, ("FIRST_PHASE_NOT_AT_0", 0)),
        (P((0, 9)), 10_800, ("RESET_BELOW_30S", 0)),  # below MIN_RESET_S (10 s since B26a; old name)
        (P((0, 300), (1200, 9)), 10_800, ("RESET_BELOW_30S", 1)),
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
    assert validate_phases(P((0, 300), (0, 9)), 10_800) == ("RESET_BELOW_30S", 1)
    assert validate_phases(P((0, 300), (0, 400)), 10_800) == ("PHASES_NOT_INCREASING", 1)
    assert validate_phases(P((0, 300), (20_000, 400)), 10_800) == ("RESET_INCREASES", 1)
    # an earlier phase's problem wins over a later one's
    assert validate_phases(P((0, 300), (60, 9), (30, 9)), 10_800) == ("RESET_BELOW_30S", 1)


@pytest.mark.parametrize("bad", [1.5, "60", True, None])
def test_phase_fields_must_be_ints(bad: object) -> None:
    with pytest.raises(TypeError):
        validate_phases((Phase(0, bad),), 10_800)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        validate_phases((Phase(bad, 300),), 10_800)  # type: ignore[arg-type]
    if bad is None:  # B18: None is no safety stop (test_phases_without_a_safety_stop)
        return
    with pytest.raises(TypeError):
        validate_phases(DEFAULT_PHASES, bad)  # type: ignore[arg-type]


# ------------------------------------------------------------------ schedule (epoch ms)
NOW = 1_800_000_000_000
HOUR = 3_600_000
LEAD = MIN_START_LEAD_MS


@pytest.mark.parametrize(
    ("opens", "start", "expected"),
    [
        (NOW - HOUR, NOW + HOUR, "OK"),  # already open
        (NOW + HOUR, NOW + 2 * HOUR, "OK"),  # opens later
        (NOW + 2 * HOUR - 30 * 60_000, NOW + 2 * HOUR, "OK"),  # B07's T−30 opening still passes
        (NOW + 2 * HOUR - 1, NOW + 2 * HOUR, "OK"),  # B25a: no funding gate, so 1 ms before the start passes
        (NOW - HOUR, NOW + LEAD, "OK"),  # B25a D2: exactly 15 min ahead
        (NOW - HOUR, NOW + 20 * 60_000, "OK"),  # 20 min ahead: B07's 30 minutes are gone
        (NOW - 2 * HOUR, NOW, "START_NOT_IN_FUTURE"),  # starting right now is too late
        (NOW - 2 * HOUR, NOW - 1, "START_NOT_IN_FUTURE"),
        (NOW - HOUR, NOW + LEAD - 1, "START_TOO_SOON"),  # B25a D2: players get 15 minutes' notice
        (NOW - HOUR, NOW + 1, "START_TOO_SOON"),
        (NOW + HOUR, NOW + HOUR, "REGISTRATION_NOT_BEFORE_START"),
        (NOW + 2 * HOUR, NOW + HOUR, "REGISTRATION_NOT_BEFORE_START"),
        (NOW + 2 * HOUR, NOW, "START_NOT_IN_FUTURE"),  # both broken: the start wins
        (NOW + 2 * HOUR, NOW + 1, "START_TOO_SOON"),  # the start rules come before the registration rules
    ],
)
def test_validate_schedule(opens: int, start: int, expected: str) -> None:
    assert validate_schedule(opens, start, NOW) == expected


DEADLINE = NOW + 2 * HOUR


@pytest.mark.parametrize(
    ("status", "opens", "deadline", "now", "expected"),
    [
        ("SCHEDULED", NOW, None, NOW, True),  # opens exactly now: open
        ("SCHEDULED", NOW, None, NOW - 1, False),  # 1 ms before it opens
        ("SCHEDULED", NOW, None, NOW + HOUR, True),  # B20a: past the start, until the engine starts it
        ("LIVE", NOW, DEADLINE, DEADLINE - 1, True),  # the last ms before 0:00 (ADR-019, O3)
        ("LIVE", NOW, DEADLINE, DEADLINE, False),  # at 0:00: closed, as a bid would be TOO_LATE (O31)
        ("LIVE", NOW, DEADLINE, DEADLINE + 50, False),  # past it, the closer not run yet
        ("LIVE", NOW, None, NOW, False),  # a LIVE row without a deadline is broken: never open
        ("PAUSED", NOW, DEADLINE, NOW, False),  # closed while paused (O3)
        ("POSTPONED", NOW, None, NOW, False),  # the old status (B25 keeps a postponed drop SCHEDULED)
        ("CANCELLED", NOW, None, NOW, False),
        ("AWARDED", NOW, DEADLINE, NOW, False),
        ("NO_WINNER", NOW, DEADLINE, NOW, False),
        ("DRAFT", NOW, None, NOW, False),
    ],
)
def test_join_open(status: str, opens: int, deadline: int | None, now: int, expected: bool) -> None:
    assert join_open(status, opens, deadline, now) is expected


@pytest.mark.parametrize(
    ("status", "start", "now", "expected"),
    [
        ("SCHEDULED", NOW + HOUR, NOW, False),  # before the start time: FOR SHARE (B05)
        ("SCHEDULED", NOW + HOUR, NOW + HOUR - 1, False),
        ("SCHEDULED", NOW + HOUR, NOW + HOUR, True),  # from the start time: FOR UPDATE (B20a D1)
        ("SCHEDULED", NOW, NOW + HOUR, True),  # past it, the engine not there yet
        ("LIVE", NOW + HOUR, NOW, True),  # LIVE: always exclusive
        ("PAUSED", NOW, NOW + HOUR, False),  # never locked: the join is closed
        ("CANCELLED", NOW, NOW + HOUR, False),
    ],
)
def test_join_exclusive(status: str, start: int, now: int, expected: bool) -> None:
    assert join_exclusive(status, start, now) is expected


@pytest.mark.parametrize("bad", [1.0, "1", True, None])
def test_schedule_times_must_be_ints(bad: object) -> None:
    for args in ((bad, NOW + HOUR, NOW), (NOW, bad, NOW), (NOW, NOW + HOUR, bad)):
        with pytest.raises(TypeError):
            validate_schedule(*args)
    for pair in ((bad, NOW), (NOW, bad)):
        with pytest.raises(TypeError):
            join_exclusive("SCHEDULED", *pair)
    for args in ((bad, DEADLINE, NOW), (NOW, DEADLINE, bad)):
        with pytest.raises(TypeError):
            join_open("LIVE", *args)


@pytest.mark.parametrize("bad", [1.0, "1", True])
def test_join_open_deadline_must_be_an_int_or_none(bad: object) -> None:
    with pytest.raises(TypeError):
        join_open("LIVE", NOW, bad, NOW)  # type: ignore[arg-type]


# ---------------------------------------------------------------- B18: no safety stop, phase kinds
@pytest.mark.parametrize(
    ("phases", "expected"),
    [
        (DEFAULT_PHASES, ("OK", None)),
        (P((0, 300), (20_000, 30)), ("OK", None)),  # a phase past 3 h: no safety stop to pass
        (P((0, 20_000)), ("OK", None)),  # a first reset longer than any safety stop
        ((), ("PHASES_LENGTH", None)),
        (P(*((i * 60, 300) for i in range(9))), ("PHASES_LENGTH", None)),
        (P((10, 300)), ("FIRST_PHASE_NOT_AT_0", 0)),
        (P((0, 9)), ("RESET_BELOW_30S", 0)),
        (P((0, 300), (1200, 9)), ("RESET_BELOW_30S", 1)),
        (P((0, 300), (3600, 10)), ("OK", None)),  # Last call's 0:10 (B26a)
        (P((0, 300), (0, 180)), ("PHASES_NOT_INCREASING", 1)),
        (P((0, 180), (1200, 300)), ("RESET_INCREASES", 1)),
    ],
)
def test_phases_without_a_safety_stop(phases: tuple[Phase, ...], expected: tuple[str, int | None]) -> None:
    """G3 (B18): the default drop terms are checked with today's guardrails minus the safety-stop rules
    (`max_duration_s=None`); every other rule and its order is the same."""
    assert validate_phases(phases, None) == expected


def test_a_safety_stop_still_applies_when_given() -> None:
    assert validate_phases(P((0, 300), (20_000, 30)), MAX_DURATION_S) == ("PHASE_AFTER_SAFETY_STOP", 1)


def test_phase_kinds_follow_the_v2_order() -> None:
    assert PHASE_KINDS == ("WARMUP", "HEATING", "HOT", "FINAL", "LAST")


@pytest.mark.parametrize(
    ("kinds", "expected"),
    [
        (("WARMUP", "HEATING", "HOT", "FINAL"), "OK"),  # today's four default phases
        (("WARMUP", "HEATING", "HOT", "FINAL", "LAST"), "OK"),  # B26's five
        (("FINAL",), "OK"),
        (("LAST",), "OK"),
        (("WARMUP", "FINAL"), "OK"),  # kinds may be skipped
        (("HOT", "LAST"), "OK"),
        ((), "KINDS_LENGTH"),
        (("WARMUP", "HEATING", "HOT", "FINAL", "LAST", "LAST"), "KINDS_LENGTH"),
        (("WARMUP", "BOOST", "FINAL"), "KIND_UNKNOWN"),
        (("warmup", "FINAL"), "KIND_UNKNOWN"),
        (("HEATING", "WARMUP", "FINAL"), "KINDS_NOT_IN_ORDER"),
        (("WARMUP", "WARMUP", "FINAL"), "KINDS_NOT_IN_ORDER"),  # at most once
        (("WARMUP", "HEATING", "HOT"), "LAST_KIND_NOT_FINAL"),
        (("WARMUP",), "LAST_KIND_NOT_FINAL"),
    ],
)
def test_phase_kinds(kinds: tuple[str, ...], expected: str) -> None:
    """Joint plan A3: in order, each at most once, the last FINAL or LAST (so 1–5 phases). B26 wires it into
    admin create; B18 checks the default drop terms with it."""
    assert validate_phase_kinds(kinds) == expected


# ------------------------------------------------------------------ B26b: the kinds a drop is served with
FIVE: tuple[PhaseKind, ...] = ("WARMUP", "HEATING", "HOT", "FINAL", "LAST")


@pytest.mark.parametrize(
    ("count", "expected"),
    [
        (1, ("FINAL",)),
        (2, ("WARMUP", "FINAL")),
        (3, ("WARMUP", "HEATING", "FINAL")),
        (4, ("WARMUP", "HEATING", "HOT", "FINAL")),  # the defaults before B26a
        (5, FIVE),  # the five defaults (B26a): the only valid naming of five phases
    ],
)
def test_default_kinds_by_count(count: int, expected: tuple[str, ...]) -> None:
    """Plan D1: by count, anchored at the end: the first n-1 of WARMUP, HEATING, HOT, then FINAL; 5 → all."""
    assert default_kinds(count) == expected


@pytest.mark.parametrize("count", range(1, len(PHASE_KINDS) + 1))
def test_default_kinds_pass_the_kind_rule(count: int) -> None:
    kinds = default_kinds(count)
    assert kinds is not None and len(kinds) == count and validate_phase_kinds(kinds) == "OK"


@pytest.mark.parametrize("count", [0, 6, 7, MAX_PHASES])
def test_no_kinds_past_five_phases(count: int) -> None:
    """Plan D2: no valid naming of 6-8 phases (admin create accepts them until B26c), and none of none."""
    assert default_kinds(count) is None
    assert phase_kinds([None] * count) is None


@pytest.mark.parametrize(
    "stored",
    [
        ("WARMUP", "HOT", "LAST"),
        ("HOT", "FINAL"),
        ("LAST",),
        FIVE,
    ],
)
def test_stored_kinds_win(stored: tuple[str, ...]) -> None:
    assert phase_kinds(stored) == stored


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        ((None, None, None, None), ("WARMUP", "HEATING", "HOT", "FINAL")),  # stored before B26b
        (("WARMUP", None, "LAST"), ("WARMUP", "HEATING", "FINAL")),  # one missing
        (("WARMUP", "HEATING", "HOT"), ("WARMUP", "HEATING", "FINAL")),  # the last not FINAL or LAST
        (("HOT", "WARMUP"), ("WARMUP", "FINAL")),  # out of order
        (("BOOST",), ("FINAL",)),  # unknown
        (("final",), ("FINAL",)),
        ((300,), ("FINAL",)),  # not a string
        (("WARMUP", "HEATING", "HOT", "FINAL", "LAST", "LAST"), None),  # six phases: none
    ],
)
def test_incomplete_or_invalid_stored_kinds_fall_back(
    stored: tuple[object, ...], expected: tuple[str, ...] | None
) -> None:
    """Stored kinds are used only whole and valid; anything else is named by the rule (or not at all)."""
    assert phase_kinds(stored) == expected


def test_kind_at() -> None:
    assert [kind_at(FIVE, i) for i in range(5)] == list(FIVE)
    assert kind_at(None, 3) is None  # a drop the rule can't name: every phase null
    with pytest.raises(IndexError):
        kind_at(("FINAL",), 1)
    for kinds in (FIVE, None):  # never the last phase by a negative index (concurrency-clock NIT 2)
        with pytest.raises(IndexError):
            kind_at(kinds, -1)
    with pytest.raises(TypeError):
        kind_at(FIVE, 1.0)  # type: ignore[arg-type]


# ---------------------------------------------------------------- B25: a postpone's new start
CURRENT = NOW + 2 * HOUR  # the drop's start now
OPENS = NOW - HOUR  # registration already open
YEAR_MS = 366 * 24 * HOUR


@pytest.mark.parametrize(
    ("new_start", "expected"),
    [
        (CURRENT + 1, "OK"),  # 1 ms later is later
        (CURRENT + 24 * HOUR, "OK"),
        (CURRENT + YEAR_MS, "OK"),  # no cap on how far ahead (the owner, 1 Dec 2026)
        (CURRENT, "START_NOT_LATER"),  # the same start moves nothing
        (CURRENT - 1, "START_NOT_LATER"),  # never earlier
        (NOW + LEAD, "START_NOT_LATER"),  # earlier than the current start, though far enough ahead
    ],
)
def test_validate_postpone(new_start: int, expected: str) -> None:
    assert validate_postpone(CURRENT, new_start, OPENS, NOW) == expected


@pytest.mark.parametrize(
    ("current", "new_start", "expected"),
    [
        # the current start is close (or past: the caller refuses that); the new one must meet admin create
        (NOW + 10 * 60_000, NOW + LEAD, "OK"),  # exactly 15 min ahead (B25a D2)
        (NOW + 10 * 60_000, NOW + LEAD - 1, "START_TOO_SOON"),  # later than the current start, too soon
        (NOW - 1, NOW, "START_NOT_IN_FUTURE"),  # later than a start that passed, not in the future
        (NOW - HOUR, NOW + 1, "START_TOO_SOON"),
    ],
)
def test_validate_postpone_keeps_admin_creates_schedule_rules(
    current: int, new_start: int, expected: str
) -> None:
    assert validate_postpone(current, new_start, current - 2 * HOUR, NOW) == expected


def test_validate_postpone_registration_rule_holds_for_a_later_start() -> None:
    """Registration opened before the current start, so it does before any later start too (B25a: no T−30
    rule for registration)."""
    opens = CURRENT - 1
    assert validate_postpone(CURRENT, CURRENT + 1, opens, NOW) == "OK"


@pytest.mark.parametrize("bad", [1.0, "1", True, None])
def test_validate_postpone_times_must_be_ints(bad: object) -> None:
    for args in (
        (bad, CURRENT + 1, OPENS, NOW),
        (CURRENT, bad, OPENS, NOW),
        (CURRENT, CURRENT + 1, bad, NOW),
        (CURRENT, CURRENT + 1, OPENS, bad),
    ):
        with pytest.raises(TypeError):
            validate_postpone(*args)

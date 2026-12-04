"""`app.core.schedule`: phase, kind and schedule guardrails for admin drop creation (B05 D4, D6; B26c)."""

from __future__ import annotations

from typing import get_args

import pytest

import app.core.schedule as schedule_module
from app.core.clock import DEFAULT_PHASES, Phase
from app.core.schedule import (
    MAX_FROM_S,
    MAX_PHASES,
    MAX_RESET_S,
    MIN_RESET_S,
    MIN_START_LEAD_MS,
    PHASE_KINDS,
    PhaseCheck,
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
    validate_stored_kinds,
)


def P(*pairs: tuple[int, int]) -> tuple[Phase, ...]:  # noqa: N802 - reads like a literal
    return tuple(Phase(f, r) for f, r in pairs)


def test_constants_follow_the_prd() -> None:
    assert MIN_RESET_S == 10  # B26a (ADR-020, PRD §4.3): Last call's 0:10 is the minimum reset
    assert MAX_RESET_S == 3_600  # B26c plan D2: an hour, 12× the default Warm-up 5:00
    assert MAX_FROM_S == 10_800  # B26c plan D2: three hours, the old safety stop's bound on a phase start
    assert MAX_PHASES == len(PHASE_KINDS) == 5  # B26c: one kind per phase (8 before)
    assert MIN_START_LEAD_MS == 15 * 60_000  # B25a D2: players' notice (REMINDER_15M), no funding gate


def test_no_safety_stop_rules() -> None:
    """B26c (ADR-020): the safety stop's bound and rules went with admin create's `maxDurationS`; the caps
    replace the bound it gave, and the minimum's code names no number."""
    assert not hasattr(schedule_module, "MAX_DURATION_S")
    assert set(get_args(PhaseCheck)) == {
        "OK",
        "PHASES_LENGTH",
        "FIRST_PHASE_NOT_AT_0",
        "RESET_TOO_SHORT",
        "RESET_TOO_LONG",
        "PHASES_NOT_INCREASING",
        "RESET_INCREASES",
        "PHASE_TOO_LATE",
    }


def test_default_phases_are_valid() -> None:
    assert validate_phases(DEFAULT_PHASES) == ("OK", None)  # five, Last call 0:10 last
    assert validate_phase_kinds(PHASE_KINDS) == ("OK", None)


@pytest.mark.parametrize(
    ("phases", "expected"),
    [
        (P((0, 300)), ("OK", None)),
        (P((0, 10)), ("OK", None)),  # the smallest drop: one 10 s phase (B26a)
        (P((0, 300), (3600, 10)), ("OK", None)),  # a 10 s Last call
        (P((0, 300), (1200, 300)), ("OK", None)),  # equal resets are not "increasing"
        (P(*((i * 60, 300 - i * 10) for i in range(5))), ("OK", None)),  # five phases
        (P((0, 3600)), ("OK", None)),  # the longest reset (B26c)
        (P((0, 300), (10_800, 30)), ("OK", None)),  # the latest start (B26c; the safety stop refused it)
        ((), ("PHASES_LENGTH", None)),
        (P(*((i * 60, 300 - i * 10) for i in range(6))), ("PHASES_LENGTH", None)),  # six (B26c: 8 before)
        (P((10, 300)), ("FIRST_PHASE_NOT_AT_0", 0)),
        (P((0, 9)), ("RESET_TOO_SHORT", 0)),  # below MIN_RESET_S (RESET_BELOW_30S before B26c)
        (P((0, 300), (1200, 9)), ("RESET_TOO_SHORT", 1)),
        (P((0, 3601)), ("RESET_TOO_LONG", 0)),
        (P((0, 20_000)), ("RESET_TOO_LONG", 0)),  # B18 took it without a safety stop; B26c caps it
        (P((0, 300), (0, 180)), ("PHASES_NOT_INCREASING", 1)),
        (P((0, 300), (1200, 180), (600, 60)), ("PHASES_NOT_INCREASING", 2)),
        (P((0, 180), (1200, 300)), ("RESET_INCREASES", 1)),
        (P((0, 300), (10_801, 30)), ("PHASE_TOO_LATE", 1)),
        (P((0, 300), (3600, 60), (20_000, 30)), ("PHASE_TOO_LATE", 2)),
    ],
)
def test_validate_phases(phases: tuple[Phase, ...], expected: tuple[str, int | None]) -> None:
    assert validate_phases(phases) == expected


def test_caps_are_inclusive() -> None:
    assert validate_phases(P((0, MAX_RESET_S), (MAX_FROM_S, MIN_RESET_S))) == ("OK", None)
    assert validate_phases(P((0, MAX_RESET_S + 1), (MAX_FROM_S, MIN_RESET_S))) == ("RESET_TOO_LONG", 0)
    assert validate_phases(P((0, MAX_RESET_S), (MAX_FROM_S + 1, MIN_RESET_S))) == ("PHASE_TOO_LATE", 1)
    assert validate_phases(P((0, MAX_RESET_S), (MAX_FROM_S, MIN_RESET_S - 1))) == ("RESET_TOO_SHORT", 1)


def test_checks_run_in_a_fixed_order() -> None:
    """The first broken rule wins, so the admin console always sees the same error for the same form."""
    # length first, then the first phase, then phase by phase
    assert validate_phases(P(*((i, 9) for i in range(1, 7)))) == ("PHASES_LENGTH", None)
    assert validate_phases(P((5, 9))) == ("FIRST_PHASE_NOT_AT_0", 0)
    # inside one phase: the reset minimum, the reset cap, ordering, step-down, then the start cap
    assert validate_phases(P((0, 300), (0, 9))) == ("RESET_TOO_SHORT", 1)
    assert validate_phases(P((0, 300), (0, 4000))) == ("RESET_TOO_LONG", 1)
    assert validate_phases(P((0, 300), (0, 400))) == ("PHASES_NOT_INCREASING", 1)
    assert validate_phases(P((0, 300), (20_000, 400))) == ("RESET_INCREASES", 1)
    # an earlier phase's problem wins over a later one's
    assert validate_phases(P((0, 4000), (60, 9))) == ("RESET_TOO_LONG", 0)
    assert validate_phases(P((0, 300), (60, 9), (30, 9))) == ("RESET_TOO_SHORT", 1)


@pytest.mark.parametrize("bad", [1.5, "60", True, None])
def test_phase_fields_must_be_ints(bad: object) -> None:
    with pytest.raises(TypeError):
        validate_phases((Phase(0, bad),))  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        validate_phases((Phase(bad, 300),))  # type: ignore[arg-type]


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


MINUTE = 60_000


@pytest.mark.parametrize(
    ("lead", "start", "expected"),
    [
        (MINUTE, NOW + MINUTE, "OK"),  # B25e: a test environment's 1-minute lead, exactly
        (MINUTE, NOW + MINUTE - 1, "START_TOO_SOON"),  # 59 999 ms: under a minute
        (MINUTE, NOW + 5 * MINUTE, "OK"),  # the owner's 5-minute test drop
        (MINUTE, NOW, "START_NOT_IN_FUTURE"),  # the start rule still comes first
        (90_000, NOW + 90_000, "OK"),  # any lead, not only whole minutes
        (90_000, NOW + 89_999, "START_TOO_SOON"),
        (LEAD, NOW + 5 * MINUTE, "START_TOO_SOON"),  # production's 15 minutes refuse the 5-minute drop
        (0, NOW + 1, "OK"),  # no lead: only "in the future" is left
    ],
)
def test_validate_schedule_takes_the_lead(lead: int, start: int, expected: str) -> None:
    """B25e: the lead is the caller's (the server's `MIN_START_LEAD_S`); the default stays 15 minutes."""
    assert validate_schedule(NOW - HOUR, start, NOW, lead_ms=lead) == expected


def test_the_default_lead_is_still_15_minutes() -> None:
    for start in (NOW + LEAD - 1, NOW + LEAD):
        assert validate_schedule(NOW - HOUR, start, NOW) == validate_schedule(
            NOW - HOUR, start, NOW, lead_ms=MIN_START_LEAD_MS
        )
    soon = NOW + 10 * MINUTE  # the drop's current start
    for new_start in (NOW + LEAD - 1, NOW + LEAD):
        assert validate_postpone(soon, new_start, OPENS, NOW) == validate_postpone(
            soon, new_start, OPENS, NOW, lead_ms=MIN_START_LEAD_MS
        )


@pytest.mark.parametrize("bad", [1.0, "60000", True, None])
def test_the_lead_must_be_an_int(bad: object) -> None:
    with pytest.raises(TypeError):
        validate_schedule(NOW - HOUR, NOW + HOUR, NOW, lead_ms=bad)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        validate_postpone(CURRENT, CURRENT + 1, OPENS, NOW, lead_ms=bad)  # type: ignore[arg-type]


def test_a_negative_lead_is_a_caller_bug() -> None:
    with pytest.raises(ValueError, match="lead_ms"):
        validate_schedule(NOW - HOUR, NOW + HOUR, NOW, lead_ms=-1)
    with pytest.raises(ValueError, match="lead_ms"):
        validate_postpone(CURRENT, CURRENT + 1, OPENS, NOW, lead_ms=-1)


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


# ---------------------------------------------------------------- phase kinds (B18, B26c)
def test_phase_kinds_follow_the_v2_order() -> None:
    assert PHASE_KINDS == ("WARMUP", "HEATING", "HOT", "FINAL", "LAST")


@pytest.mark.parametrize(
    ("kinds", "expected"),
    [
        (("WARMUP", "HEATING", "HOT", "FINAL"), ("OK", None)),  # the four default phases before B26a
        (("WARMUP", "HEATING", "HOT", "FINAL", "LAST"), ("OK", None)),  # B26's five
        (("FINAL",), ("OK", None)),
        (("LAST",), ("OK", None)),
        (("WARMUP", "FINAL"), ("OK", None)),  # kinds may be skipped
        (("HOT", "LAST"), ("OK", None)),
        (("FINAL", "LAST"), ("OK", None)),
        ((), ("KINDS_LENGTH", None)),
        (("WARMUP", "HEATING", "HOT", "FINAL", "LAST", "LAST"), ("KINDS_LENGTH", None)),
        (("WARMUP", "BOOST", "FINAL"), ("KIND_UNKNOWN", 1)),
        (("warmup", "FINAL"), ("KIND_UNKNOWN", 0)),
        (("WARMUP", None, "FINAL"), ("KIND_UNKNOWN", 1)),  # a missing kind (B26c: a partial stored set)
        (("HEATING", "WARMUP", "FINAL"), ("KINDS_NOT_IN_ORDER", 1)),
        (("WARMUP", "WARMUP", "FINAL"), ("KINDS_NOT_IN_ORDER", 1)),  # at most once
        (("WARMUP", "HOT", "HEATING", "FINAL"), ("KINDS_NOT_IN_ORDER", 2)),
        (("LAST", "FINAL"), ("KINDS_NOT_IN_ORDER", 1)),
        (("WARMUP", "HEATING", "HOT"), ("LAST_KIND_NOT_FINAL", 2)),
        (("WARMUP",), ("LAST_KIND_NOT_FINAL", 0)),
    ],
)
def test_phase_kinds(kinds: tuple[object, ...], expected: tuple[str, int | None]) -> None:
    """Joint plan A3: in order, each at most once, the last FINAL or LAST (so 1–5 phases), with the index of
    the first bad kind (B26c: admin create points at `phases[i].kind`); B18 checks the default terms."""
    assert validate_phase_kinds(kinds) == expected


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        ((None, None, None), ("OK", None)),  # a DRAFT made before B26c: named by count (D1)
        ((None,) * 6, ("OK", None)),  # the phase rules refuse its count, not this check
        (("WARMUP", "HOT", "LAST"), ("OK", None)),
        (("WARMUP", None, "LAST"), ("KIND_UNKNOWN", 1)),  # a partial set (only through SQL)
        ((None, "FINAL"), ("KIND_UNKNOWN", 0)),
        (("HOT", "WARMUP"), ("KINDS_NOT_IN_ORDER", 1)),
        (("WARMUP", "HEATING"), ("LAST_KIND_NOT_FINAL", 1)),
        ((300, "FINAL"), ("KIND_UNKNOWN", 0)),  # not a string
    ],
)
def test_validate_stored_kinds(stored: tuple[object, ...], expected: tuple[str, int | None]) -> None:
    """B26c plan D1: publish takes a DRAFT stored without kinds and checks a stored set again."""
    assert validate_stored_kinds(stored) == expected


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
    assert kinds is not None and len(kinds) == count and validate_phase_kinds(kinds) == ("OK", None)


@pytest.mark.parametrize("count", [0, 6, 7, 8])
def test_no_kinds_past_five_phases(count: int) -> None:
    """Plan D2: no valid naming of 6-8 phases (admin create accepted them before B26c), and none of none."""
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


@pytest.mark.parametrize(
    ("lead", "new_start", "expected"),
    [
        (MINUTE, NOW + 5 * MINUTE, "OK"),  # B25e: a 1-minute lead takes a new start 5 minutes out
        (MINUTE, NOW + MINUTE, "OK"),
        (MINUTE, NOW + MINUTE - 1, "START_TOO_SOON"),
        (LEAD, NOW + 5 * MINUTE, "START_TOO_SOON"),  # 15 minutes refuse it
    ],
)
def test_validate_postpone_takes_the_lead(lead: int, new_start: int, expected: str) -> None:
    """B25e: the postpone's new start (its request and its approval) uses the same lead as admin create."""
    current = NOW + 30_000  # the drop's start comes in 30 s
    assert validate_postpone(current, new_start, current - HOUR, NOW, lead_ms=lead) == expected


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

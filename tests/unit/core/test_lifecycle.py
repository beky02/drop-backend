"""`app.core.lifecycle`: the drop lifecycle rules of TDD §3.2 / §5.3 (B07), pure and on epoch ms."""

from __future__ import annotations

import itertools

import pytest

from app.core.clock import DEFAULT_PHASES, Phase
from app.core.lifecycle import (
    ALLOWED_TRANSITIONS,
    CLAIM_WINDOW_MS,
    FINAL_STATUSES,
    FUNDING_GATE_LEAD_MS,
    PHASE_SOON_LEAD_MS,
    STATUSES,
    PhaseSoon,
    can_transition,
    claim_deadline_ms,
    close_check,
    command_check,
    current_phase_index,
    gate_due,
    gate_outcome,
    phase_soon,
    phase_soon_due_at,
    start_due,
)

P = DEFAULT_PHASES
T0 = 1_764_608_400_000  # 2025-12-01T17:00:00Z
MIN = 60_000


def test_constants_follow_the_docs() -> None:
    assert FUNDING_GATE_LEAD_MS == 30 * MIN  # PRD §9, TDD §5.3: the gate runs at T−30 min
    assert PHASE_SOON_LEAD_MS == MIN  # PRD §4.3: the next phase is announced 60 s ahead
    assert CLAIM_WINDOW_MS == 14 * 24 * 60 * MIN  # PRD §4.5, TDD §5.3: 14 days to claim


# ------------------------------------------------------------------ transitions (mirrors migration 0005)
EXPECTED = {
    "DRAFT": {"SCHEDULED"},
    "SCHEDULED": {"LIVE", "POSTPONED", "CANCELLED"},
    "LIVE": {"PAUSED", "CLOSED", "AWARDED", "NO_WINNER", "CANCELLED"},
    "PAUSED": {"LIVE", "CANCELLED"},
    "CLOSED": {"AWARDED", "NO_WINNER"},
    "AWARDED": {"FULFILLED", "FORFEITED"},
    "POSTPONED": set(),
    "NO_WINNER": set(),
    "FULFILLED": set(),
    "FORFEITED": set(),
    "CANCELLED": set(),
}


def test_transitions_are_tdd_3_2_without_reschedule() -> None:
    assert set(STATUSES) == set(EXPECTED)
    assert {k: set(v) for k, v in ALLOWED_TRANSITIONS.items()} == EXPECTED


@pytest.mark.parametrize(("old", "new"), list(itertools.product(sorted(EXPECTED), sorted(EXPECTED))))
def test_can_transition_every_pair(old: str, new: str) -> None:
    assert can_transition(old, new) is (new in EXPECTED[old])


def test_no_transition_leaves_a_final_status_for_live() -> None:
    """B06: the bid path answers NOT_LIVE from a per-process cache for final statuses."""
    for status in FINAL_STATUSES:
        assert not can_transition(status, "LIVE")
    assert not can_transition("POSTPONED", "SCHEDULED")  # B05 D14: a reschedule is a new drop


def test_unknown_status_rejected() -> None:
    with pytest.raises(ValueError, match="unknown"):
        can_transition("LIVE", "EXPLODED")
    with pytest.raises(ValueError, match="unknown"):
        can_transition("DONE", "LIVE")


# ------------------------------------------------------------------ gate and start
def test_gate_due_at_t_minus_30_min() -> None:
    start = T0 + 60 * MIN
    assert not gate_due(start, start - FUNDING_GATE_LEAD_MS - 1)
    assert gate_due(start, start - FUNDING_GATE_LEAD_MS)  # exactly T−30 min
    assert gate_due(start, start + 5 * MIN)  # missed (engine down): still due, before the start runs


@pytest.mark.parametrize(
    ("registered", "minimum", "expected"),
    [(0, 1, "POSTPONE"), (1, 2, "POSTPONE"), (2, 2, "PASS"), (500, 2, "PASS"), (0, 0, "PASS")],
)
def test_gate_outcome(registered: int, minimum: int, expected: str) -> None:
    assert gate_outcome(registered, minimum) == expected


def test_gate_outcome_rejects_negative_counts() -> None:
    with pytest.raises(ValueError):
        gate_outcome(-1, 2)
    with pytest.raises(ValueError):
        gate_outcome(1, -2)


def test_start_due_at_start_at() -> None:
    assert not start_due(T0, T0 - 1)
    assert start_due(T0, T0)
    assert start_due(T0, T0 + 3_600_000)  # late (engine down): start now (plan D17)


# ------------------------------------------------------------------ close (TDD §5.3)
@pytest.mark.parametrize(
    ("status", "now", "deadline", "expected"),
    [
        ("LIVE", T0 - 1, T0, "NOT_DUE"),  # a bid moved the deadline: re-arm
        ("LIVE", T0, T0, "CLOSE"),  # clock_timestamp() >= deadline_at
        ("LIVE", T0 + 5_000, T0, "CLOSE"),  # overdue (sweeper)
        ("PAUSED", T0 + 5_000, T0, "NOT_LIVE"),  # paused: the deadline is frozen, never closed
        ("AWARDED", T0 + 5_000, T0, "NOT_LIVE"),  # another engine closed it
        ("CANCELLED", T0 + 5_000, T0, "NOT_LIVE"),
    ],
)
def test_close_check(status: str, now: int, deadline: int, expected: str) -> None:
    assert close_check(status, now, deadline) == expected


def test_close_check_needs_a_deadline_when_live() -> None:
    with pytest.raises(ValueError, match="deadline"):
        close_check("LIVE", T0, None)
    assert close_check("SCHEDULED", T0, None) == "NOT_LIVE"


def test_claim_deadline_is_14_days_after_the_close() -> None:
    assert claim_deadline_ms(T0) == T0 + 14 * 24 * 3_600_000


# ------------------------------------------------------------------ admin commands (plan D10)
@pytest.mark.parametrize(
    ("command", "status", "now", "expected"),
    [
        ("pause", "LIVE", T0 - 1, "OK"),
        ("pause", "LIVE", T0, "DEADLINE_PASSED"),  # the drop is ending: the closer decides, not a pause
        ("pause", "PAUSED", T0 - 1, "NOT_LIVE"),
        ("pause", "SCHEDULED", T0 - 1, "NOT_LIVE"),
        ("pause", "AWARDED", T0 - 1, "NOT_LIVE"),
        ("resume", "PAUSED", T0 + 10, "OK"),  # a paused drop's old deadline may be past: irrelevant
        ("resume", "LIVE", T0 - 1, "NOT_PAUSED"),
        ("resume", "CANCELLED", T0 - 1, "NOT_PAUSED"),
        ("cancel", "SCHEDULED", T0 - 1, "OK"),
        ("cancel", "PAUSED", T0 + 10, "OK"),
        ("cancel", "LIVE", T0 - 1, "OK"),
        ("cancel", "LIVE", T0, "DEADLINE_PASSED"),  # the last bidder already won
        ("cancel", "POSTPONED", T0 - 1, "NOT_CANCELLABLE"),
        ("cancel", "DRAFT", T0 - 1, "NOT_CANCELLABLE"),
        ("cancel", "AWARDED", T0 - 1, "NOT_CANCELLABLE"),
        ("cancel", "NO_WINNER", T0 - 1, "NOT_CANCELLABLE"),
        ("cancel", "CANCELLED", T0 - 1, "NOT_CANCELLABLE"),
    ],
)
def test_command_check(command: str, status: str, now: int, expected: str) -> None:
    deadline = None if status in ("SCHEDULED", "DRAFT", "POSTPONED") else T0
    assert command_check(command, status, now, deadline) == expected


def test_command_check_rejects_unknown_commands() -> None:
    with pytest.raises(ValueError, match="command"):
        command_check("publish", "DRAFT", T0, None)


@pytest.mark.parametrize("command", ["pause", "cancel"])
def test_command_check_needs_a_deadline_when_live(command: str) -> None:
    with pytest.raises(ValueError, match="deadline"):
        command_check(command, "LIVE", T0, None)


def test_command_ok_means_the_transition_is_allowed() -> None:
    target = {"pause": "PAUSED", "resume": "LIVE", "cancel": "CANCELLED"}
    for command, status in itertools.product(target, EXPECTED):
        deadline = None if status in ("SCHEDULED", "DRAFT", "POSTPONED") else T0 + 1
        if command_check(command, status, T0, deadline) == "OK":
            assert can_transition(status, target[command]), (command, status)


# ------------------------------------------------------------------ phase.soon (PRD §4.3)
BOUNDARY = T0 + 1_200_000  # heating at live 20:00


def test_phase_soon_60_s_before_the_boundary() -> None:
    assert phase_soon(T0, 0, BOUNDARY - MIN - 1, P, 0) is None  # 60.001 s before: not yet
    assert phase_soon(T0, 0, BOUNDARY - MIN, P, 0) == PhaseSoon(1, BOUNDARY, 180)
    assert phase_soon(T0, 0, BOUNDARY - 1, P, 0) == PhaseSoon(1, BOUNDARY, 180)
    assert phase_soon_due_at(T0, 0, T0, P, 0) == BOUNDARY - MIN


def test_phase_soon_once_per_boundary() -> None:
    assert phase_soon(T0, 0, BOUNDARY - 1, P, 1) is None  # phase 1 was announced
    assert phase_soon_due_at(T0, 0, BOUNDARY - 1, P, 1) is None
    # past the boundary the next one is up: hot at 35:00
    assert phase_soon(T0, 0, T0 + 2_040_000, P, 1) == PhaseSoon(2, T0 + 2_100_000, 60)
    assert phase_soon_due_at(T0, 0, BOUNDARY, P, 1) == T0 + 2_100_000 - MIN


def test_phase_soon_counts_live_time_only() -> None:
    paused = 300_000  # 5 min paused: the 20:00 boundary is at wall time 25:00
    assert phase_soon(T0, paused, BOUNDARY - MIN, P, 0) is None
    moved = BOUNDARY + paused
    assert phase_soon(T0, paused, moved - MIN, P, 0) == PhaseSoon(1, moved, 180)


def test_last_call_is_announced_and_then_nothing() -> None:
    last_call = T0 + 3_600_000  # B26a: Final → Last call at live 60:00
    assert phase_soon(T0, 0, last_call - MIN, P, 3) == PhaseSoon(4, last_call, 10)
    assert phase_soon(T0, 0, T0 + 3_600_000, P, 4) is None  # Last call: nothing after it
    assert phase_soon_due_at(T0, 0, T0 + 3_600_000, P, 4) is None


def test_phase_soon_past_three_hours() -> None:
    # B26a (ADR-020): no safety stop hides a boundary; a phase from 4 h live is announced 60 s ahead
    late = (Phase(0, 300), Phase(14_400, 60))
    at = T0 + 14_400_000
    assert phase_soon_due_at(T0, 0, T0, late, 0) == at - MIN
    assert phase_soon(T0, 0, at - MIN, late, 0) == PhaseSoon(1, at, 60)


def test_phase_soon_skips_boundaries_already_passed() -> None:
    """After downtime the engine announces the next boundary only, never one that already happened."""
    assert phase_soon(T0, 0, T0 + 2_650_000, P, 0) == PhaseSoon(3, T0 + 2_700_000, 30)


def test_phase_soon_right_after_the_start_for_an_early_boundary() -> None:
    early = (Phase(0, 300), Phase(30, 120))
    assert phase_soon(T0, 0, T0, early, 0) == PhaseSoon(1, T0 + 30_000, 120)
    assert phase_soon_due_at(T0, 0, T0, early, 0) == T0 + 30_000 - MIN  # due before now: due at once


def test_current_phase_index_excludes_pauses() -> None:
    assert current_phase_index(T0, 0, T0 + 1_400_000, P) == 1
    assert current_phase_index(T0, 300_000, T0 + 1_400_000, P) == 0  # clock_cases: paused_shifts_phase


def test_phase_soon_validates_inputs() -> None:
    with pytest.raises(ValueError):
        phase_soon(T0, 0, T0, P, -1)
    with pytest.raises(TypeError):
        phase_soon(T0, 0, T0, P, 1.0)  # type: ignore[arg-type]

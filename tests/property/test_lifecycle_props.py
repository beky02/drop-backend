"""Properties of the B07 lifecycle maths: resume, `phase.soon`, the transition graph and the gate."""

from __future__ import annotations

from hypothesis import event, given
from hypothesis import strategies as st

from app.core.clock import (
    MS_PER_S,
    Phase,
    next_phase_at,
    phase_index,
    reset_seconds,
    resume_deadline,
)
from app.core.lifecycle import (
    ALLOWED_TRANSITIONS,
    FINAL_STATUSES,
    FUNDING_GATE_LEAD_MS,
    PHASE_SOON_LEAD_MS,
    STATUSES,
    can_transition,
    current_phase_index,
    gate_due,
    phase_soon,
    phase_soon_due_at,
)
from tests.property._settings import PROPERTY
from tests.property._strategies import step_down_phases, valid_phases


@st.composite
def pauses(draw: st.DrawFn) -> tuple[int, int, int, int, int, tuple[Phase, ...]]:
    """A LIVE drop paused at `paused_at` (up to 6 h of live time: no safety stop, B26a), resumed at `now`."""
    started = draw(st.integers(0, 2_000_000_000_000))
    paused_total = draw(st.integers(0, 5_000_000))
    phases = draw(st.one_of(valid_phases(), step_down_phases()))
    paused_at = started + paused_total + draw(st.integers(0, 21_600_000))
    deadline = paused_at + draw(st.integers(-60_000, 3_600_000))
    now = draw(st.integers(paused_at, paused_at + 20_000_000))
    return started, paused_total, paused_at, deadline, now, phases


@PROPERTY
@given(pauses())
def test_resume_never_loses_time(case: tuple[int, int, int, int, int, tuple[Phase, ...]]) -> None:
    started, paused_total, paused_at, deadline, now, phases = case
    total, new = resume_deadline(started, paused_total, paused_at, deadline, now, phases)
    left_at_pause = max(deadline - paused_at, 0)
    assert total == paused_total + (now - paused_at)  # the whole pause is excluded
    assert new - now >= left_at_pause  # nobody loses time (TDD §5.3)
    assert new >= deadline  # a resume never brings the deadline forward
    # the phase stood still: live time at the resume = live time at the pause
    at_pause = phase_index(paused_at - started - paused_total, phases)
    assert phase_index(now - started - total, phases) == at_pause
    reset = reset_seconds(paused_at - started - paused_total, phases) * MS_PER_S
    event("kept the time left" if left_at_pause > reset else "reset")
    if paused_at - started - paused_total >= 10_800_000:
        event("paused past the old 3 h stop")
    assert new - now == max(left_at_pause, reset)  # uncapped (B26a, ADR-020)


@st.composite
def live_drops(draw: st.DrawFn) -> tuple[int, int, tuple[Phase, ...], list[int]]:
    started = draw(st.integers(0, 2_000_000_000_000))
    paused_total = draw(st.integers(0, 3_000_000))
    phases = draw(step_down_phases())
    gaps = draw(st.lists(st.integers(1, 120_000), min_size=1, max_size=60))
    return started, paused_total, phases, gaps


@PROPERTY
@given(live_drops())
def test_phase_soon_announces_each_boundary_once_and_60s_ahead(
    case: tuple[int, int, tuple[Phase, ...], list[int]],
) -> None:
    """An engine polling at arbitrary moments announces every boundary at most once, never late by its own
    rule (at most 60 s before it, never after it), past the old 3 h stop too (B26a)."""
    started, paused_total, phases, gaps = case
    now = started + paused_total
    announced = current_phase_index(started, paused_total, now, phases)
    seen: list[int] = []
    for gap in gaps:
        due = phase_soon_due_at(started, paused_total, now, phases, announced)
        soon = phase_soon(started, paused_total, now, phases, announced)
        if soon is not None:
            assert due is not None and due <= now  # due_at and phase_soon agree
            assert soon.at_ms - PHASE_SOON_LEAD_MS <= now < soon.at_ms
            assert soon.next_phase_index > announced
            assert soon.new_reset_s == phases[soon.next_phase_index].reset_s
            assert soon.at_ms == next_phase_at(started, paused_total, now, phases)
            seen.append(soon.next_phase_index)
            announced = soon.next_phase_index
        elif due is not None:
            assert due > now
        now += gap
    assert seen == sorted(set(seen))  # strictly increasing: once per boundary
    event(f"announced {len(seen)}")


@PROPERTY
@given(st.lists(st.sampled_from(sorted(STATUSES)), min_size=1, max_size=12))
def test_status_walks_follow_the_graph(steps: list[str]) -> None:
    """Whatever an engine or admin tries, applying only allowed moves keeps a final status final (the B06 bid
    path caches them), never moves POSTPONED, and enters LIVE only from SCHEDULED or PAUSED."""
    status = "DRAFT"
    for target in steps:
        if not can_transition(status, target):
            continue
        assert status != "POSTPONED"
        if status in FINAL_STATUSES:
            assert target in FINAL_STATUSES  # CLOSED → AWARDED / NO_WINNER, AWARDED → FULFILLED / FORFEITED
        if target == "LIVE":
            assert status in ("SCHEDULED", "PAUSED")
        status = target
    assert set(ALLOWED_TRANSITIONS) == set(STATUSES)


@PROPERTY
@given(st.integers(0, 4_000_000_000_000), st.integers(-10_000_000, 10_000_000))
def test_gate_due_is_monotonic(start: int, offset: int) -> None:
    now = start - FUNDING_GATE_LEAD_MS + offset
    assert gate_due(start, now) is (offset >= 0)
    if gate_due(start, now):
        assert gate_due(start, now + 1)

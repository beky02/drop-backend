"""Clock properties over random bid sequences (TDD §5.1, §10.3).

Bids arrive at a random fraction of the time left, so every run has bids and runs regularly cross phase
boundaries, hit "keep the current deadline" (after a phase change to a shorter reset) and the safety stop.
`event()` labels show how often each case is hit (`--hypothesis-show-statistics`).
"""

from __future__ import annotations

from dataclasses import dataclass

from hypothesis import event, given
from hypothesis import strategies as st

from app.core.clock import DEFAULT_PHASES, Phase, hard_stop, new_deadline, start_deadline
from tests.property._settings import PROPERTY
from tests.property._strategies import step_down_phases, valid_phases


@dataclass(frozen=True)
class Step:
    now: int
    before: int
    reset_s: int
    after: int


@dataclass(frozen=True)
class Run:
    phases: tuple[Phase, ...]
    hard_stop: int
    steps: list[Step]


@st.composite
def bid_runs(draw: st.DrawFn) -> Run:
    """A live drop, from its start or joined mid-way, then 1–60 accepted bids before the current deadline."""
    started_at = draw(st.integers(0, 2_000_000_000_000))
    paused = draw(st.integers(0, 3_600_000))
    phases = draw(st.one_of(st.just(DEFAULT_PHASES), step_down_phases(), valid_phases()))
    max_s = draw(st.one_of(st.just(10_800), st.integers(60, 14_400)))
    stop = hard_stop(started_at, paused, max_s)
    if draw(st.booleans()):  # from the start (the pause happened before the first bid)
        now = started_at + paused
        deadline = min(start_deadline(started_at, phases, max_s) + paused, stop)
    else:  # mid-drop: any deadline an earlier bid could have left, possibly from a longer phase
        last_boundary = max(p.from_s for p in phases) * 1000
        now = started_at + paused + draw(st.integers(0, min(last_boundary + 600_000, max_s * 1000 - 1)))
        deadline = min(now + draw(st.integers(1, max(p.reset_s for p in phases) * 1000)), stop)
    steps: list[Step] = []
    # per-mille of the time left before the deadline; 0 = immediately, 999 = in the last moment
    for frac in draw(st.lists(st.integers(0, 999), min_size=1, max_size=60)):
        now = now + (deadline - now) * frac // 1000
        reset_s, after = new_deadline(started_at, paused, deadline, now, phases, max_s)
        steps.append(Step(now, deadline, reset_s, after))
        deadline = after
        if deadline <= now + 1:  # capped at the stop with no time left: the drop closes
            break
    return Run(phases, stop, steps)


def _label(run: Run) -> None:
    resets = {s.reset_s for s in run.steps}
    event(f"phases crossed: {min(len(resets), 3)}{'+' if len(resets) >= 3 else ''}")
    if any(s.before > s.now + s.reset_s * 1000 and s.after == s.before for s in run.steps):
        event("kept a later current deadline (never-shorten branch)")
    if any(s.after == run.hard_stop for s in run.steps):
        event("capped at the hard stop")


@PROPERTY
@given(bid_runs())
def test_deadline_never_decreases(run: Run) -> None:
    _label(run)
    assert run.steps
    for s in run.steps:
        assert s.after >= s.before


@PROPERTY
@given(bid_runs())
def test_deadline_never_after_hard_stop(run: Run) -> None:
    _label(run)
    for s in run.steps:
        assert s.after <= run.hard_stop
        # and a bid always buys the full reset unless the safety stop cuts it
        assert s.after >= min(s.now + s.reset_s * 1000, run.hard_stop)


@PROPERTY
@given(bid_runs())
def test_reset_is_one_of_the_phase_resets(run: Run) -> None:
    _label(run)
    resets = {p.reset_s for p in run.phases}
    for s in run.steps:
        assert s.reset_s in resets

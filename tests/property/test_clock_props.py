"""Clock properties over random bid sequences (TDD §5.1, §10.3; no hard stop since B26a, ADR-020).

Bids arrive at a random fraction of the time left, so every run has bids and runs regularly cross phase
boundaries, hit "keep the current deadline" (after a phase change to a shorter reset) and run past the old
3 h stop. `event()` labels show how often each case is hit (`--hypothesis-show-statistics`).
"""

from __future__ import annotations

from dataclasses import dataclass

from hypothesis import event, given
from hypothesis import strategies as st

from app.core.clock import DEFAULT_PHASES, Phase, new_deadline, start_deadline
from tests.property._settings import PROPERTY
from tests.property._strategies import step_down_phases, valid_phases

OLD_STOP_MS = 10_800_000  # the 3 h safety stop B26a removed: runs that pass it are labelled


@dataclass(frozen=True)
class Step:
    now: int
    before: int
    reset_s: int
    after: int


@dataclass(frozen=True)
class Run:
    started_at: int
    paused: int
    phases: tuple[Phase, ...]
    steps: list[Step]


@st.composite
def bid_runs(draw: st.DrawFn) -> Run:
    """A live drop, from its start or joined mid-way (up to 5 h of live time), then 1–60 accepted bids
    before the current deadline."""
    started_at = draw(st.integers(0, 2_000_000_000_000))
    paused = draw(st.integers(0, 3_600_000))
    phases = draw(st.one_of(st.just(DEFAULT_PHASES), step_down_phases(), valid_phases()))
    if draw(st.booleans()):  # from the start (the pause happened before the first bid)
        now = started_at + paused
        deadline = start_deadline(started_at, phases) + paused
    else:  # mid-drop: any deadline an earlier bid could have left, possibly from a longer phase
        now = started_at + paused + draw(st.integers(0, 18_000_000))
        deadline = now + draw(st.integers(1, max(p.reset_s for p in phases) * 1000))
    steps: list[Step] = []
    # per-mille of the time left before the deadline; 0 = immediately, 999 = in the last moment
    for frac in draw(st.lists(st.integers(0, 999), min_size=1, max_size=60)):
        now = now + (deadline - now) * frac // 1000
        reset_s, after = new_deadline(started_at, paused, deadline, now, phases)
        steps.append(Step(now, deadline, reset_s, after))
        deadline = after
    return Run(started_at, paused, phases, steps)


def _label(run: Run) -> None:
    resets = {s.reset_s for s in run.steps}
    event(f"phases crossed: {min(len(resets), 3)}{'+' if len(resets) >= 3 else ''}")
    if any(s.before > s.now + s.reset_s * 1000 and s.after == s.before for s in run.steps):
        event("kept a later current deadline (never-shorten branch)")
    if any(s.after > run.started_at + run.paused + OLD_STOP_MS for s in run.steps):
        event("past the old 3 h stop")


@PROPERTY
@given(bid_runs())
def test_deadline_never_decreases(run: Run) -> None:
    """A bid never shortens the clock (ADR-020 §1): every accepted bid leaves the deadline where it was or
    later, also across phase boundaries and past the old 3 h stop."""
    _label(run)
    assert run.steps
    for s in run.steps:
        assert s.after >= s.before


@PROPERTY
@given(bid_runs())
def test_bid_buys_the_full_reset(run: Run) -> None:
    """Uncapped: the deadline is exactly `max(current, now + reset)`, so a bid always buys its phase's full
    reset (no safety stop cuts it, B26a)."""
    _label(run)
    for s in run.steps:
        assert s.after == max(s.before, s.now + s.reset_s * 1000)
        assert s.after > s.now  # time is always left after an accepted bid


@PROPERTY
@given(bid_runs())
def test_reset_is_one_of_the_phase_resets(run: Run) -> None:
    _label(run)
    resets = {p.reset_s for p in run.phases}
    for s in run.steps:
        assert s.reset_s in resets

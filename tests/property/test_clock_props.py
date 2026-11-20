"""Clock properties over random bid sequences (TDD §5.1, §10.3)."""

from __future__ import annotations

from dataclasses import dataclass

from hypothesis import given
from hypothesis import strategies as st

from app.core.clock import Phase, hard_stop, new_deadline
from tests.property._settings import PROPERTY
from tests.property._strategies import valid_phases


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
    """A live drop: start, then accepted bids, each strictly before the current deadline."""
    started_at = draw(st.integers(0, 2_000_000_000_000))
    paused = draw(st.integers(0, 3_600_000))
    phases = draw(valid_phases())
    max_s = draw(st.integers(60, 14_400))
    stop = hard_stop(started_at, paused, max_s)
    deadline = min(started_at + paused + phases[0].reset_s * 1000, stop)  # engine start (TDD §5.3)
    now = started_at + paused
    steps: list[Step] = []
    for gap in draw(st.lists(st.integers(0, 900_000), max_size=40)):
        now = now + gap
        if now >= deadline:  # the bid would be TOO_LATE; the drop has closed
            break
        reset_s, after = new_deadline(started_at, paused, deadline, now, phases, max_s)
        steps.append(Step(now, deadline, reset_s, after))
        deadline = after
    return Run(phases, stop, steps)


@PROPERTY
@given(bid_runs())
def test_deadline_never_decreases(run: Run) -> None:
    for s in run.steps:
        assert s.after >= s.before


@PROPERTY
@given(bid_runs())
def test_deadline_never_after_hard_stop(run: Run) -> None:
    for s in run.steps:
        assert s.after <= run.hard_stop
        # and a bid always buys the full reset unless the safety stop cuts it
        assert s.after >= min(s.now + s.reset_s * 1000, run.hard_stop)


@PROPERTY
@given(bid_runs())
def test_reset_is_one_of_the_phase_resets(run: Run) -> None:
    resets = {p.reset_s for p in run.phases}
    for s in run.steps:
        assert s.reset_s in resets

"""Properties of `core.live.snapshot_clock` (B08 plan D9): what a snapshot shows of a drop's clock."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from app.core.clock import MS_PER_S, Phase
from app.core.live import NO_CLOCK, snapshot_clock
from tests.property._settings import PROPERTY
from tests.property._strategies import step_down_phases, valid_phases

T0 = 1_764_608_400_000
times = st.integers(min_value=0, max_value=4 * 3600 * MS_PER_S)


def _view(
    status: str, phases: tuple[Phase, ...], *, now: int, paused_at: int | None = None, total: int = 0
) -> tuple[int | None, ...]:
    got = snapshot_clock(
        status,
        started_at=T0,
        deadline_at=T0 + 5_000,
        paused_at=paused_at,
        paused_total_ms=total,
        closed_at=T0 + 5_000,
        now=now,
        phases=phases,
        max_duration_s=10_800,
    )
    return (got.deadline_at, got.paused_at, got.phase_index, got.reset_s, got.next_phase_at)


@PROPERTY
@given(phases=valid_phases(), at=times, later=times, total=st.integers(0, 3600 * MS_PER_S))
def test_paused_does_not_depend_on_now(phases: tuple[Phase, ...], at: int, later: int, total: int) -> None:
    paused_at = T0 + at
    first = _view("PAUSED", phases, now=paused_at, paused_at=paused_at, total=total)
    assert _view("PAUSED", phases, now=paused_at + later, paused_at=paused_at, total=total) == first
    assert first[1] == paused_at


@PROPERTY
@given(phases=step_down_phases(), a=times, b=times, total=st.integers(0, 3600 * MS_PER_S))
def test_live_never_goes_back_a_phase(phases: tuple[Phase, ...], a: int, b: int, total: int) -> None:
    early, late = sorted((a, b))
    first = _view("LIVE", phases, now=T0 + early, total=total)
    second = _view("LIVE", phases, now=T0 + late, total=total)
    assert first[2] is not None and second[2] is not None
    assert second[2] >= first[2]
    assert first[3] is not None and second[3] is not None
    assert second[3] <= first[3]  # resets only step down (the admin guardrail; these phases follow it)


@PROPERTY
@given(phases=valid_phases(), a=times, total=st.integers(0, 3600 * MS_PER_S))
def test_live_next_phase_is_ahead_of_now(phases: tuple[Phase, ...], a: int, total: int) -> None:
    now = T0 + a
    next_at = _view("LIVE", phases, now=now, total=total)[4]
    assert next_at is None or next_at > now


@PROPERTY
@given(phases=valid_phases(), a=times, b=times, status=st.sampled_from(["AWARDED", "NO_WINNER", "FULFILLED"]))
def test_finished_is_frozen(phases: tuple[Phase, ...], a: int, b: int, status: str) -> None:
    first = _view(status, phases, now=T0 + a)
    assert _view(status, phases, now=T0 + b) == first
    assert first[0] == T0 + 5_000 and first[1] is None and first[4] is None


@PROPERTY
@given(phases=valid_phases(), a=times, status=st.sampled_from(["SCHEDULED", "POSTPONED", "CANCELLED"]))
def test_no_clock_statuses_show_nothing(phases: tuple[Phase, ...], a: int, status: str) -> None:
    assert _view(status, phases, now=T0 + a) == (
        NO_CLOCK.deadline_at,
        NO_CLOCK.paused_at,
        NO_CLOCK.phase_index,
        NO_CLOCK.reset_s,
        NO_CLOCK.next_phase_at,
    )

"""Properties of `core.live.snapshot_clock` (B08 plan D9): what a snapshot shows of a drop's clock."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from app.core.clock import MS_PER_S, Phase
from app.core.live import NO_CLOCK, LobbyClock, lobby_clock, snapshot_clock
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


# ------------------------------------------------------------------ the lobby (B21a)
def _lobby(
    status: str, phases: tuple[Phase, ...], *, now: int, deadline_ms: int, total: int, paused_at: int | None
) -> LobbyClock | None:
    return lobby_clock(
        status,
        started_at=T0,
        deadline_at=deadline_ms,
        paused_at=paused_at,
        paused_total_ms=total,
        now=now,
        phases=phases,
    )


@PROPERTY
@given(
    phases=valid_phases(),
    a=times,
    left=st.integers(1, 3600 * MS_PER_S),
    total=st.integers(0, 3600 * MS_PER_S),
    paused=st.booleans(),
)
def test_lobby_clock_is_the_snapshot_clock(
    phases: tuple[Phase, ...], a: int, left: int, total: int, paused: bool
) -> None:
    """The lobby shows a LIVE or PAUSED drop's clock as its snapshot does."""
    now = T0 + a
    status, paused_at = ("PAUSED", now - 1) if paused else ("LIVE", None)
    deadline = now + left
    got = _lobby(status, phases, now=now, deadline_ms=deadline, total=total, paused_at=paused_at)
    snap = snapshot_clock(
        status,
        started_at=T0,
        deadline_at=deadline,
        paused_at=paused_at,
        paused_total_ms=total,
        closed_at=None,
        now=now,
        phases=phases,
    )
    assert got is not None
    assert (got.deadline_at, got.paused_at, got.phase_index, got.reset_s, got.next_phase_at) == (
        snap.deadline_at,
        snap.paused_at,
        snap.phase_index,
        snap.reset_s,
        snap.next_phase_at,
    )
    assert got.join_open is (status == "LIVE")


@PROPERTY
@given(
    phases=valid_phases(),
    a=times,
    left=st.integers(-3600 * MS_PER_S, 3600 * MS_PER_S),
    total=st.integers(0, 3600 * MS_PER_S),
    step=st.integers(0, 4 * 3600 * MS_PER_S),
)
def test_lobby_clock_changes_only_at_changes_at(
    phases: tuple[Phase, ...], a: int, left: int, total: int, step: int
) -> None:
    """Nothing in a LIVE lobby changes before `changes_at`, and something does at it: a tick timer armed there
    (and only there) misses no change and sends none for nothing."""
    now = T0 + a
    deadline = now + left
    first = _lobby("LIVE", phases, now=now, deadline_ms=deadline, total=total, paused_at=None)
    assert first is not None
    later = now + step
    if first.changes_at is None:  # past 0:00: no tick is due (the closer's `closed` follows)
        assert first.join_open is False and left <= 0
        return
    assert first.changes_at > now
    probe = min(later, first.changes_at - 1)
    same = _lobby("LIVE", phases, now=probe, deadline_ms=deadline, total=total, paused_at=None)
    assert same is not None and _fields(same) == _fields(first)
    at = _lobby("LIVE", phases, now=first.changes_at, deadline_ms=deadline, total=total, paused_at=None)
    assert at is not None and _fields(at) != _fields(first)


def _fields(c: LobbyClock) -> tuple[object, ...]:
    return (c.deadline_at, c.paused_at, c.phase_index, c.reset_s, c.next_phase_at, c.join_open)

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

import app.core.clock as clock_module
from app.core.clock import (
    DEFAULT_PHASES,
    Phase,
    elapsed_since_start_ms,
    from_ms,
    new_deadline,
    next_phase_at,
    phase_index,
    require_aware,
    require_phases,
    reset_seconds,
    resume_deadline,
    start_deadline,
    to_ms,
)

P = DEFAULT_PHASES
T0 = 1_764_608_400_000  # 2025-12-01T17:00:00Z, a non-zero start so offsets are exercised


def test_default_phases_end_in_last_call() -> None:
    # Warm-up, Heating, Hot, Final, and Last call 0:10 from 60 min (ADR-020, O4/O18)
    assert (Phase(0, 300), Phase(1200, 180), Phase(2100, 60), Phase(2700, 30), Phase(3600, 10)) == P


def test_no_hard_stop_left_in_core() -> None:
    # B26 (ADR-020): no safety stop, so nothing in core.clock computes one
    assert not hasattr(clock_module, "hard_stop")
    assert not hasattr(clock_module, "DEFAULT_MAX_DURATION_S")


def test_elapsed_excludes_pauses() -> None:
    assert elapsed_since_start_ms(T0, 0, T0 + 5_000) == 5_000
    assert elapsed_since_start_ms(T0, 2_000, T0 + 5_000) == 3_000


def test_elapsed_rejects_negative_pause() -> None:
    with pytest.raises(ValueError, match="paused_total_ms"):
        elapsed_since_start_ms(T0, -1, T0)


@pytest.mark.parametrize(
    ("elapsed", "index", "reset"),
    [
        (-1, 0, 300),  # before start (clock skew in a caller): still phase 0
        (0, 0, 300),
        (1_199_999, 0, 300),
        (1_200_000, 1, 180),
        (2_699_999, 2, 60),
        (2_700_000, 3, 30),
        (3_599_999, 3, 30),
        (3_600_000, 4, 10),
        (99_999_999, 4, 10),
    ],
)
def test_phase_boundaries(elapsed: int, index: int, reset: int) -> None:
    assert phase_index(elapsed, P) == index
    assert reset_seconds(elapsed, P) == reset


def test_single_phase() -> None:
    assert phase_index(10**9, [Phase(0, 45)]) == 0
    assert reset_seconds(10**9, [Phase(0, 45)]) == 45


def test_empty_phases_rejected() -> None:
    with pytest.raises(ValueError, match="phases"):
        phase_index(0, [])
    with pytest.raises(ValueError, match="phases"):
        reset_seconds(0, [])


def test_new_deadline_resets_and_extends() -> None:
    # first bid in warm-up: now + 5:00
    assert new_deadline(T0, 0, T0 + 300_000, T0 + 10_000, P) == (300, T0 + 310_000)
    # never shortens
    assert new_deadline(T0, 0, T0 + 1_500_000, T0 + 1_210_000, P) == (180, T0 + 1_500_000)
    # Last call: now + 0:10
    assert new_deadline(T0, 0, T0 + 3_610_000, T0 + 3_605_000, P) == (10, T0 + 3_615_000)
    # Last call starts at 60:00, the Final bid's later deadline is kept
    assert new_deadline(T0, 0, T0 + 3_620_000, T0 + 3_600_000, P) == (10, T0 + 3_620_000)


def test_no_hard_stop_past_three_hours() -> None:
    # 5 s before the old 3 h stop: a full 0:10, past it (O4)
    assert new_deadline(T0, 0, T0 + 10_799_000, T0 + 10_795_000, P) == (10, T0 + 10_805_000)
    # a day of live time (pauses aside): the clock still resets, uncapped
    day = 86_400_000
    assert new_deadline(T0, 0, T0 + day + 5_000, T0 + day, P) == (10, T0 + day + 10_000)
    # one phase, a long reset, no stop at all
    assert new_deadline(T0, 0, T0 + 20_000, T0 + 10_000, [Phase(0, 3600)]) == (3600, T0 + 3_610_000)


def test_next_phase_at() -> None:
    assert next_phase_at(T0, 0, T0, P) == T0 + 1_200_000
    assert next_phase_at(T0, 0, T0 + 1_200_000, P) == T0 + 2_100_000
    assert next_phase_at(T0, 300_000, T0 + 1_400_000, P) == T0 + 1_500_000  # pause pushes it later
    assert next_phase_at(T0, 0, T0 + 2_700_000, P) == T0 + 3_600_000  # Final → Last call
    assert next_phase_at(T0, 0, T0 + 3_600_000, P) is None  # Last call is the last phase
    assert next_phase_at(T0, 0, T0, [Phase(0, 30)]) is None


def test_next_phase_at_past_three_hours() -> None:
    # B26: no safety stop to hide a boundary behind; a phase from 4 h live is announced
    late = [Phase(0, 300), Phase(14_400, 60)]
    assert next_phase_at(T0, 0, T0, late) == T0 + 14_400_000
    assert next_phase_at(T0, 600_000, T0 + 10_000_000, late) == T0 + 15_000_000  # a pause pushes it later


def test_next_phase_at_with_duplicate_boundaries() -> None:
    dup = [Phase(0, 300), Phase(1200, 180), Phase(1200, 60)]
    at = next_phase_at(T0, 0, T0, dup)
    assert at == T0 + 1_200_000
    assert reset_seconds(at - T0, dup) == 60  # the reset that really applies from then on


def test_paused_drop_is_frozen_when_now_is_paused_at() -> None:
    """Module rule: while PAUSED, callers pass now = paused_at (the current pause isn't in the total yet)."""
    paused_at = T0 + 1_140_000  # paused at live 19:00
    assert phase_index(paused_at - T0, P) == 0
    assert next_phase_at(T0, 0, paused_at, P) == T0 + 1_200_000
    # what goes wrong if a caller uses the wall clock six minutes into the pause:
    assert phase_index(paused_at + 360_000 - T0, P) == 1


def test_start_deadline() -> None:
    assert start_deadline(T0, P) == T0 + 300_000
    assert start_deadline(T0, [Phase(0, 10)]) == T0 + 10_000  # the first reset, whatever it is
    assert start_deadline(T0, [Phase(0, 7200)]) == T0 + 7_200_000  # uncapped (B26)


def test_new_deadline_rejects_too_late_bids() -> None:
    with pytest.raises(ValueError, match="TOO_LATE"):
        new_deadline(T0, 0, T0 + 300_000, T0 + 300_000, P)  # exactly at the deadline
    with pytest.raises(ValueError, match="TOO_LATE"):
        new_deadline(T0, 0, T0 + 300_000, T0 + 302_000, P)


@pytest.mark.parametrize(
    "bad",
    [[Phase(0, 300.0)], [Phase(True, 300)], [Phase(0.0, 300)]],  # type: ignore[arg-type]
)
def test_phase_fields_must_be_int(bad: list[Phase]) -> None:
    with pytest.raises(TypeError):
        require_phases(bad)
    with pytest.raises(TypeError):
        reset_seconds(0, bad)


def test_phase_reset_must_be_positive() -> None:
    with pytest.raises(ValueError, match="reset_s"):
        require_phases([Phase(0, 0)])


@pytest.mark.parametrize("bad", [1.5, True])
def test_times_must_be_int(bad: object) -> None:
    with pytest.raises(TypeError):
        elapsed_since_start_ms(bad, 0, T0)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        new_deadline(T0, 0, bad, T0, P)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        from_ms(bad)  # type: ignore[arg-type]


def test_to_ms_and_from_ms_round_trip() -> None:
    dt = datetime(2026, 12, 1, 17, 0, 12, 345_000, tzinfo=UTC)
    ms = to_ms(dt)
    assert ms == 1_796_144_412_345
    assert from_ms(ms) == dt
    assert from_ms(ms).tzinfo is UTC


def test_to_ms_floors_microseconds() -> None:
    base = datetime(2026, 12, 1, 17, 0, 12, 345_999, tzinfo=UTC)
    assert to_ms(base) == to_ms(base.replace(microsecond=345_000))
    before_epoch = datetime(1969, 12, 31, 23, 59, 59, 999_999, tzinfo=UTC)
    assert to_ms(before_epoch) == -1  # floor, not truncation toward zero


def test_to_ms_converts_offsets() -> None:
    addis = timezone(timedelta(hours=3))
    assert to_ms(datetime(2026, 12, 1, 20, 0, tzinfo=addis)) == to_ms(
        datetime(2026, 12, 1, 17, 0, tzinfo=UTC)
    )


def test_naive_datetimes_rejected() -> None:
    naive = datetime(2026, 12, 1, 17, 0)  # noqa: DTZ001 — deliberately naive
    with pytest.raises(ValueError, match="timezone-aware"):
        to_ms(naive)
    with pytest.raises(ValueError, match="timezone-aware"):
        require_aware(naive)


# ------------------------------------------------------------------ resume (B07; TDD §5.3; uncapped: B26)
def test_resume_adds_the_pause_and_gives_at_least_a_reset() -> None:
    # paused at live 10:00 with 10 s left; resumed 5 min later: a full 5:00, the pause counted
    assert resume_deadline(T0, 0, T0 + 600_000, T0 + 610_000, T0 + 900_000, P) == (
        300_000,
        T0 + 1_200_000,
    )


def test_resume_keeps_more_time_than_the_reset() -> None:
    # heating (3:00) but 4:10 left from a warm-up bid: the 4:10 is kept
    assert resume_deadline(T0, 0, T0 + 1_300_000, T0 + 1_550_000, T0 + 1_600_000, P) == (
        300_000,
        T0 + 1_850_000,
    )


def test_resume_uses_the_phase_of_the_pause() -> None:
    """Paused 1 s before heating: wall time is past 20:00 at the resume, live time isn't."""
    total, deadline = resume_deadline(T0, 0, T0 + 1_199_000, T0 + 1_210_000, T0 + 1_499_000, P)
    assert (total, deadline) == (300_000, T0 + 1_799_000)
    assert phase_index(T0 + 1_499_000 - T0 - total, P) == 0  # still warm-up after the resume


def test_resume_is_not_capped_past_three_hours() -> None:
    # paused 5 s before the old 3 h stop, resumed 100 s later: a full Last call 0:10, past the old stop (O4)
    total, deadline = resume_deadline(T0, 0, T0 + 10_795_000, T0 + 10_800_000, T0 + 10_900_000, P)
    assert (total, deadline) == (105_000, T0 + 10_910_000)
    assert deadline > T0 + total + 10_800_000  # the old stop moved by the pause, and still passed
    # and the next bid never shortens it
    assert new_deadline(T0, total, deadline, deadline - 1, P) == (10, deadline + 9_999)


def test_resume_keeps_a_long_time_left() -> None:
    # 20 min left (a 10 min reset), paused at 3 h live: all 20 min kept after the pause, nothing caps it
    one = [Phase(0, 600)]
    paused_at = T0 + 10_800_000
    total, deadline = resume_deadline(T0, 0, paused_at, paused_at + 1_200_000, paused_at + 60_000, one)
    assert (total, deadline) == (60_000, paused_at + 60_000 + 1_200_000)


def test_resume_in_the_same_ms() -> None:
    assert resume_deadline(T0, 0, T0 + 600_000, T0 + 610_000, T0 + 600_000, P) == (0, T0 + 900_000)


def test_resume_never_gives_less_than_what_was_left() -> None:
    # paused with the deadline already in the past (a bug upstream): still at least a reset
    assert resume_deadline(T0, 0, T0 + 600_000, T0 + 590_000, T0 + 600_000, P) == (0, T0 + 900_000)


def test_resume_preconditions() -> None:
    with pytest.raises(ValueError, match="paused_at"):
        resume_deadline(T0, 0, T0 + 600_000, T0 + 610_000, T0 + 599_999, P)  # resumed before paused
    with pytest.raises(ValueError, match="started_at"):
        resume_deadline(T0, 0, T0 - 1, T0 + 610_000, T0, P)  # paused before the start
    with pytest.raises(TypeError):
        resume_deadline(T0, 0, T0 + 600_000, T0 + 610_000, 1.5, P)  # type: ignore[arg-type]

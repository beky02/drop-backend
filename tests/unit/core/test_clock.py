from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.core.clock import (
    DEFAULT_MAX_DURATION_S,
    DEFAULT_PHASES,
    Phase,
    elapsed_since_start_ms,
    from_ms,
    hard_stop,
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


def test_default_phases() -> None:
    assert (Phase(0, 300), Phase(1200, 180), Phase(2100, 60), Phase(2700, 30)) == P
    assert DEFAULT_MAX_DURATION_S == 10_800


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
        (99_999_999, 3, 30),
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


def test_hard_stop() -> None:
    assert hard_stop(T0, 0, 10_800) == T0 + 10_800_000
    assert hard_stop(T0, 600_000, 10_800) == T0 + 11_400_000


@pytest.mark.parametrize(("paused", "max_s"), [(-1, 10_800), (0, 0), (0, -5)])
def test_hard_stop_rejects_bad_input(paused: int, max_s: int) -> None:
    with pytest.raises(ValueError):
        hard_stop(T0, paused, max_s)


def test_new_deadline_resets_extends_and_caps() -> None:
    # first bid in warm-up: now + 5:00
    assert new_deadline(T0, 0, T0 + 300_000, T0 + 10_000, P, 10_800) == (300, T0 + 310_000)
    # never shortens
    assert new_deadline(T0, 0, T0 + 1_500_000, T0 + 1_210_000, P, 10_800) == (180, T0 + 1_500_000)
    # capped at the safety stop
    assert new_deadline(T0, 0, T0 + 10_790_000, T0 + 10_785_000, P, 10_800) == (30, T0 + 10_800_000)


def test_next_phase_at() -> None:
    assert next_phase_at(T0, 0, T0, P, 10_800) == T0 + 1_200_000
    assert next_phase_at(T0, 0, T0 + 1_200_000, P, 10_800) == T0 + 2_100_000
    assert next_phase_at(T0, 300_000, T0 + 1_400_000, P, 10_800) == T0 + 1_500_000  # pause pushes it later
    assert next_phase_at(T0, 0, T0 + 2_700_000, P, 10_800) is None  # final phase
    assert next_phase_at(T0, 0, T0, [Phase(0, 30)], 10_800) is None


def test_next_phase_at_never_points_past_the_hard_stop() -> None:
    assert next_phase_at(T0, 0, T0, P, 1_000) is None  # 20:00 boundary after a 16:40 safety stop
    assert next_phase_at(T0, 0, T0, P, 1_200) is None  # boundary exactly at the stop never applies
    assert next_phase_at(T0, 0, T0, P, 1_201) == T0 + 1_200_000


def test_next_phase_at_with_duplicate_boundaries() -> None:
    dup = [Phase(0, 300), Phase(1200, 180), Phase(1200, 60)]
    at = next_phase_at(T0, 0, T0, dup, 10_800)
    assert at == T0 + 1_200_000
    assert reset_seconds(at - T0, dup) == 60  # the reset that really applies from then on


def test_paused_drop_is_frozen_when_now_is_paused_at() -> None:
    """Module rule: while PAUSED, callers pass now = paused_at (the current pause isn't in the total yet)."""
    paused_at = T0 + 1_140_000  # paused at live 19:00
    assert phase_index(paused_at - T0, P) == 0
    assert next_phase_at(T0, 0, paused_at, P, 10_800) == T0 + 1_200_000
    # what goes wrong if a caller uses the wall clock six minutes into the pause:
    assert phase_index(paused_at + 360_000 - T0, P) == 1


def test_start_deadline() -> None:
    assert start_deadline(T0, P, 10_800) == T0 + 300_000
    assert start_deadline(T0, P, 60) == T0 + 60_000  # never beyond the safety stop


def test_new_deadline_rejects_too_late_bids() -> None:
    with pytest.raises(ValueError, match="TOO_LATE"):
        new_deadline(T0, 0, T0 + 300_000, T0 + 300_000, P, 10_800)  # exactly at the deadline
    with pytest.raises(ValueError, match="TOO_LATE"):
        new_deadline(T0, 0, T0 + 300_000, T0 + 302_000, P, 10_800)


def test_new_deadline_rejects_a_deadline_past_the_hard_stop() -> None:
    # e.g. an uncapped start or resume deadline: the next bid would otherwise shorten the clock
    with pytest.raises(ValueError, match="hard stop"):
        new_deadline(T0, 0, T0 + 300_000, T0 + 10_000, P, 60)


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
        new_deadline(T0, 0, bad, T0, P, 10_800)  # type: ignore[arg-type]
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


# ------------------------------------------------------------------ resume (B07; TDD §5.3 capped, B02 C8)
def test_resume_adds_the_pause_and_gives_at_least_a_reset() -> None:
    # paused at live 10:00 with 10 s left; resumed 5 min later: a full 5:00, the pause counted
    assert resume_deadline(T0, 0, T0 + 600_000, T0 + 610_000, T0 + 900_000, P, 10_800) == (
        300_000,
        T0 + 1_200_000,
    )


def test_resume_keeps_more_time_than_the_reset() -> None:
    # heating (3:00) but 4:10 left from a warm-up bid: the 4:10 is kept
    assert resume_deadline(T0, 0, T0 + 1_300_000, T0 + 1_550_000, T0 + 1_600_000, P, 10_800) == (
        300_000,
        T0 + 1_850_000,
    )


def test_resume_uses_the_phase_of_the_pause() -> None:
    """Paused 1 s before heating: wall time is past 20:00 at the resume, live time isn't."""
    total, deadline = resume_deadline(T0, 0, T0 + 1_199_000, T0 + 1_210_000, T0 + 1_499_000, P, 10_800)
    assert (total, deadline) == (300_000, T0 + 1_799_000)
    assert phase_index(T0 + 1_499_000 - T0 - total, P) == 0  # still warm-up after the resume


def test_resume_is_capped_at_the_new_hard_stop() -> None:
    # 10 s of live time left before the safety stop, paused 10 s: deadline = the stop, which moved by 10 s
    total, deadline = resume_deadline(T0, 0, T0 + 10_790_000, T0 + 10_795_000, T0 + 10_800_000, P, 10_800)
    assert (total, deadline) == (10_000, T0 + 10_810_000)
    assert deadline == hard_stop(T0, total, 10_800)
    # and the next bid can't shorten it (new_deadline refuses a deadline past the stop, B02 C8)
    assert new_deadline(T0, total, deadline, deadline - 1, P, 10_800) == (30, deadline)


def test_resume_in_the_same_ms() -> None:
    assert resume_deadline(T0, 0, T0 + 600_000, T0 + 610_000, T0 + 600_000, P, 10_800) == (0, T0 + 900_000)


def test_resume_never_gives_less_than_what_was_left() -> None:
    # paused with the deadline already in the past (a bug upstream): still at least a reset
    assert resume_deadline(T0, 0, T0 + 600_000, T0 + 590_000, T0 + 600_000, P, 10_800) == (0, T0 + 900_000)


def test_resume_preconditions() -> None:
    with pytest.raises(ValueError, match="paused_at"):
        resume_deadline(T0, 0, T0 + 600_000, T0 + 610_000, T0 + 599_999, P, 10_800)  # resumed before paused
    with pytest.raises(ValueError, match="started_at"):
        resume_deadline(T0, 0, T0 - 1, T0 + 610_000, T0, P, 10_800)  # paused before the start
    with pytest.raises(ValueError, match="hard stop"):
        resume_deadline(T0, 0, T0 + 600_000, T0 + 10_800_001, T0 + 700_000, P, 10_800)
    with pytest.raises(TypeError):
        resume_deadline(T0, 0, T0 + 600_000, T0 + 610_000, 1.5, P, 10_800)  # type: ignore[arg-type]

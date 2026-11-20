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
    reset_seconds,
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
    assert next_phase_at(T0, 0, T0, P) == T0 + 1_200_000
    assert next_phase_at(T0, 0, T0 + 1_200_000, P) == T0 + 2_100_000
    assert next_phase_at(T0, 300_000, T0 + 1_400_000, P) == T0 + 1_500_000  # pause pushes it later
    assert next_phase_at(T0, 0, T0 + 2_700_000, P) is None  # final phase
    assert next_phase_at(T0, 0, T0, [Phase(0, 30)]) is None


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

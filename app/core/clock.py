"""Step-down clock maths (TDD §5.1). All times are integer epoch milliseconds.

Callers convert database timestamps with `to_ms` / `from_ms`, which floor to the millisecond (the same as
Postgres `date_trunc('milliseconds', …)`). `now` is always `clock_timestamp()` read inside the transaction
that holds the drop row lock (ADR-002); nothing here reads a clock.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Final, NamedTuple

MS_PER_S: Final = 1000
_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
_ONE_MS: Final = timedelta(milliseconds=1)


class Phase(NamedTuple):
    from_s: int  # seconds since start, pauses excluded
    reset_s: int  # the clock resets to this many seconds on each accepted bid


DEFAULT_PHASES: Final[tuple[Phase, ...]] = (
    Phase(0, 300),  # warm-up 5:00
    Phase(1200, 180),  # heating 3:00 from 20 min
    Phase(2100, 60),  # hot 1:00 from 35 min
    Phase(2700, 30),  # final 0:30 from 45 min
)
DEFAULT_MAX_DURATION_S: Final = 10_800  # 3 h safety stop


def elapsed_since_start_ms(started_at: int, paused_total_ms: int, now: int) -> int:
    """Live time since start: wall time minus completed pauses."""
    if paused_total_ms < 0:
        raise ValueError("paused_total_ms must be >= 0")
    return (now - started_at) - paused_total_ms


def phase_index(elapsed_ms: int, phases: Sequence[Phase]) -> int:
    """Index of the last phase (in list order) whose start has been reached; 0 before any has."""
    if not phases:
        raise ValueError("phases must not be empty")
    index = 0
    for i, phase in enumerate(phases):
        if elapsed_ms >= phase.from_s * MS_PER_S:
            index = i
    return index


def reset_seconds(elapsed_ms: int, phases: Sequence[Phase]) -> int:
    return phases[phase_index(elapsed_ms, phases)].reset_s


def hard_stop(started_at: int, paused_total_ms: int, max_duration_s: int) -> int:
    """The safety stop: `max_duration_s` of live time after the start. Pauses push it later."""
    if paused_total_ms < 0:
        raise ValueError("paused_total_ms must be >= 0")
    if max_duration_s <= 0:
        raise ValueError("max_duration_s must be > 0")
    return started_at + paused_total_ms + max_duration_s * MS_PER_S


def new_deadline(
    started_at: int,
    paused_total_ms: int,
    current_deadline: int,
    now: int,
    phases: Sequence[Phase],
    max_duration_s: int,
) -> tuple[int, int]:
    """(reset_s, deadline) after a bid accepted at `now`.

    `max(current, …)`: a bid never shortens the clock, even right after a phase change.
    `min(…, hard_stop)`: the safety stop always wins.
    """
    reset_s = reset_seconds(elapsed_since_start_ms(started_at, paused_total_ms, now), phases)
    stop = hard_stop(started_at, paused_total_ms, max_duration_s)
    return reset_s, min(max(current_deadline, now + reset_s * MS_PER_S), stop)


def next_phase_at(started_at: int, paused_total_ms: int, now: int, phases: Sequence[Phase]) -> int | None:
    """When the next phase starts (assuming no further pause), or None in the last phase.

    Feeds `snapshot.nextPhaseAt` and the `phase.soon` event (TDD §6.2).
    """
    i = phase_index(elapsed_since_start_ms(started_at, paused_total_ms, now), phases)
    if i + 1 >= len(phases):
        return None
    return started_at + paused_total_ms + phases[i + 1].from_s * MS_PER_S


def require_aware(dt: datetime) -> None:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("datetime must be timezone-aware")


def to_ms(dt: datetime) -> int:
    """Aware datetime → epoch ms, floored (sub-millisecond digits are dropped, never rounded)."""
    require_aware(dt)
    return (dt - _EPOCH) // _ONE_MS


def from_ms(ms: int) -> datetime:
    """Epoch ms → aware UTC datetime."""
    return _EPOCH + timedelta(milliseconds=ms)

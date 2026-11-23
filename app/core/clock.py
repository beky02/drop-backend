"""Step-down clock maths (TDD §5.1). All times are integer epoch milliseconds.

Rules for callers (B06 bid, B07 engine, B08 gateway):

- **One `now`.** Read `clock_timestamp()` once, after taking the drop row lock, and use that single value
  for the TOO_LATE check, `accepted_at` and the new deadline (ADR-002). Never use an app server's clock,
  including when the gateway builds a snapshot: read the DB time with the snapshot query.
- **A bid's `now` never goes back** (B15, ADR-002): it is `bid_now(clock, floor)`, the later of the DB clock
  and the drop's last bid time (`started_at` before the first bid). After a step back of the database clock
  the drop's time stands still, and bids carry the last bid's millisecond, until the clock catches up.
- **Millisecond-aligned columns.** Write every stored clock column (`started_at`, `deadline_at`,
  `paused_at`, `closed_at`) as `from_ms(...)` or `date_trunc('milliseconds', clock_timestamp())`, so that
  `to_ms` is exact on read and SQL and Python agree on `now < deadline`. In SQL, convert with
  `floor(extract(epoch FROM ts) * 1000)::bigint`; a plain `::bigint` cast *rounds*, `to_ms` *floors*.
- **Pauses.** `paused_total_ms` counts completed pauses only. While a drop is PAUSED, pass
  `now = paused_at` so the phase and next-phase time stay frozen. A resume (B07) adds the pause to the total
  and sets the deadline with `resume_deadline` (TDD §5.3, capped at the hard stop: B02 plan C8).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Final, NamedTuple

from app.core.money import require_int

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


def require_phases(phases: Sequence[Phase]) -> None:
    """Non-empty, integer fields, positive resets. (Ordering and the 30 s minimum are admin guardrails.)"""
    if not phases:
        raise ValueError("phases must not be empty")
    for p in phases:
        require_int(p.from_s, "phase.from_s")
        if require_int(p.reset_s, "phase.reset_s") < 1:
            raise ValueError("phase.reset_s must be >= 1")


def elapsed_since_start_ms(started_at: int, paused_total_ms: int, now: int) -> int:
    """Live time since start: wall time minus completed pauses."""
    require_int(started_at, "started_at")
    require_int(now, "now")
    if require_int(paused_total_ms, "paused_total_ms") < 0:
        raise ValueError("paused_total_ms must be >= 0")
    return (now - started_at) - paused_total_ms


def phase_index(elapsed_ms: int, phases: Sequence[Phase]) -> int:
    """0-based index of the last phase (in list order) whose start has been reached; 0 before any has."""
    require_int(elapsed_ms, "elapsed_ms")
    require_phases(phases)
    index = 0
    for i, phase in enumerate(phases):
        if elapsed_ms >= phase.from_s * MS_PER_S:
            index = i
    return index


def reset_seconds(elapsed_ms: int, phases: Sequence[Phase]) -> int:
    return phases[phase_index(elapsed_ms, phases)].reset_s


def bid_now(clock: int, floor: int | None) -> tuple[int, int]:
    """(now, behind_ms) for a bid (B15, D1 = A): the later of the DB clock and the drop's `floor` (its last
    bid's time, or `started_at` before the first bid; None if it never started), and by how many ms the
    clock was behind that floor (0 when it wasn't). Ties are allowed: the chain accepts the same
    millisecond."""
    require_int(clock, "clock")
    if floor is None:
        return clock, 0
    require_int(floor, "floor")
    return (floor, floor - clock) if floor > clock else (clock, 0)


def hard_stop(started_at: int, paused_total_ms: int, max_duration_s: int) -> int:
    """The safety stop: `max_duration_s` of live time after the start. Pauses push it later."""
    require_int(started_at, "started_at")
    if require_int(paused_total_ms, "paused_total_ms") < 0:
        raise ValueError("paused_total_ms must be >= 0")
    if require_int(max_duration_s, "max_duration_s") <= 0:
        raise ValueError("max_duration_s must be > 0")
    return started_at + paused_total_ms + max_duration_s * MS_PER_S


def start_deadline(started_at: int, phases: Sequence[Phase], max_duration_s: int) -> int:
    """`deadline_at` when the drop goes LIVE (TDD §5.3): the first reset, capped at the safety stop."""
    return min(started_at + reset_seconds(0, phases) * MS_PER_S, hard_stop(started_at, 0, max_duration_s))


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

    Preconditions, which make "never shortens" hold; violating one raises ValueError rather than returning
    a deadline that a caller might write: `now < current_deadline` (else the bid is TOO_LATE and must have
    been rejected before this call) and `current_deadline <= hard_stop`.
    """
    require_int(current_deadline, "current_deadline")
    reset_s = reset_seconds(elapsed_since_start_ms(started_at, paused_total_ms, now), phases)
    stop = hard_stop(started_at, paused_total_ms, max_duration_s)
    if current_deadline > stop:
        raise ValueError("current_deadline is after the hard stop")
    if now >= current_deadline:
        raise ValueError("bid at or after the deadline is TOO_LATE; reject it before calling new_deadline")
    return reset_s, min(max(current_deadline, now + reset_s * MS_PER_S), stop)


def resume_deadline(
    started_at: int,
    paused_total_ms: int,
    paused_at: int,
    deadline_at: int,
    now: int,
    phases: Sequence[Phase],
    max_duration_s: int,
) -> tuple[int, int]:
    """(paused_total_ms, deadline) when a drop paused at `paused_at` resumes at `now` (TDD §5.3, B07).

    - the total grows by the whole pause, `now - paused_at`: phases and the hard stop count live time only;
    - the reset is the one of the phase the drop was paused in (live time stood still, so it is also the phase
      at `now` with the new total);
    - deadline = min(now + max(time left at the pause, reset), the new hard stop): nobody loses time, and the
      safety stop still wins (B02 plan C8: uncapped, the next bid would shorten the clock).

    The result is never earlier than `deadline_at`, and leaves at least the time that was left at the pause.
    Preconditions (ValueError): `started_at <= paused_at <= now`, and `deadline_at` within the hard stop.
    """
    require_int(deadline_at, "deadline_at")
    if require_int(paused_at, "paused_at") < require_int(started_at, "started_at"):
        raise ValueError("paused_at is before started_at")
    if require_int(now, "now") < paused_at:
        raise ValueError("now is before paused_at")
    if deadline_at > hard_stop(started_at, paused_total_ms, max_duration_s):
        raise ValueError("deadline_at is after the hard stop")
    total = paused_total_ms + (now - paused_at)
    live_at_pause = elapsed_since_start_ms(started_at, paused_total_ms, paused_at)
    reset_ms = reset_seconds(live_at_pause, phases) * MS_PER_S
    left_ms = max(deadline_at - paused_at, 0)
    return total, min(now + max(left_ms, reset_ms), hard_stop(started_at, total, max_duration_s))


def next_phase_at(
    started_at: int, paused_total_ms: int, now: int, phases: Sequence[Phase], max_duration_s: int
) -> int | None:
    """When the next phase boundary is reached (assuming no further pause), or None if there is none
    before the hard stop. The phase that applies from then on is `phase_index` at that moment.

    Feeds `snapshot.nextPhaseAt` and the `phase.soon` event (TDD §6.2).
    """
    elapsed = elapsed_since_start_ms(started_at, paused_total_ms, now)
    require_phases(phases)
    upcoming = [p.from_s * MS_PER_S for p in phases if p.from_s * MS_PER_S > elapsed]
    if not upcoming:
        return None
    at = started_at + paused_total_ms + min(upcoming)
    return at if at < hard_stop(started_at, paused_total_ms, max_duration_s) else None


def require_aware(dt: datetime) -> None:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("datetime must be timezone-aware")


def to_ms(dt: datetime) -> int:
    """Aware datetime → epoch ms, floored (sub-millisecond digits are dropped, never rounded)."""
    require_aware(dt)
    return (dt - _EPOCH) // _ONE_MS


def from_ms(ms: int) -> datetime:
    """Epoch ms → aware UTC datetime."""
    return _EPOCH + timedelta(milliseconds=require_int(ms, "ms"))

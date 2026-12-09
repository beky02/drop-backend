"""B38: each bid's clock in the bid log (`app/core/bidlog.py`, contract 0.13.47), without a database.

The deadline in force when bid `seq` was accepted is a resume's with `lastSeq = seq - 1`, else the previous
bid's `deadline_after`, else (bid 1) the start's. `resetS` is the clock right after the bid, rounded up.
Random honest histories are `tests/property/test_b38_bid_clock_props.py`; the API is
`tests/integration/test_b38_bid_clocks_api.py`.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.core.bidlog import ResumeMark, clock_left_ms, read_resumes, read_start_deadline, reset_s
from app.core.clock import DEFAULT_PHASES, MS_PER_S, new_deadline, resume_deadline, start_deadline, to_ms
from app.core.hashchain import iso_ms

T0 = to_ms(datetime(2026, 12, 8, 17, 0, tzinfo=UTC))
S = MS_PER_S


def _iso(ms: int) -> str:
    return iso_ms(datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=ms))


# ------------------------------------------------------------------ resetS
@pytest.mark.parametrize(
    ("live_s", "reset"),
    [(0, 300), (1199, 300), (1200, 180), (2100, 60), (2700, 30), (3600, 10), (9000, 10)],
)
def test_reset_is_the_phase_reset_in_each_phase(live_s: int, reset: int) -> None:
    """A bid in each phase of the default ladder, the LAST phase's 10 s included (and long after it: no hard
    stop), with the deadline it moves: `resetS` is the phase's reset."""
    at = T0 + live_s * S + 412
    current = at + 1  # 1 ms left: the reset wins
    got_reset, after = new_deadline(T0, 0, current, at, DEFAULT_PHASES)
    assert got_reset == reset
    assert reset_s(at, after) == reset


def test_reset_when_the_earlier_deadline_stands() -> None:
    """A bid 1 s into the 3:00 phase with 4:58.5 left from the 5:00 one: the bid doesn't move the deadline,
    and `resetS` is the clock as it stood, rounded up (298.5 s → 299), not the phase's 180."""
    at = T0 + 1201 * S
    current = at + 298_500
    phase_reset, after = new_deadline(T0, 0, current, at, DEFAULT_PHASES)
    assert (phase_reset, after) == (180, current)
    assert reset_s(at, after) == 299


def test_reset_rounds_up_and_is_at_least_one() -> None:
    assert reset_s(T0, T0 + 1) == 1
    assert reset_s(T0, T0 + 10_000) == 10
    assert reset_s(T0, T0 + 10_001) == 11


@pytest.mark.parametrize("after", [T0, T0 - 1])
def test_reset_null_for_a_broken_row(after: int) -> None:
    """A deadline not after the bid: the bid path never writes one (every reset is ≥ 1 s)."""
    assert reset_s(T0, after) is None


# ------------------------------------------------------------------ clockLeftMs
def test_clock_left_first_bid_from_the_start() -> None:
    """Bid 1 against the first deadline the engine set (a late start: its actual start + 5:00)."""
    first = start_deadline(T0, DEFAULT_PHASES)
    at = T0 + 296_588
    assert clock_left_ms(seq=1, accepted_ms=at, prev_deadline_ms=first, resumes=()) == 3_412


def test_clock_left_bid_n_and_back_to_back() -> None:
    """Bid n against bid n-1's deadline; back to back (the same millisecond) the whole reset is left."""
    _, d1 = new_deadline(T0, 0, start_deadline(T0, DEFAULT_PHASES), T0 + 10 * S, DEFAULT_PHASES)
    assert clock_left_ms(seq=2, accepted_ms=T0 + 70 * S, prev_deadline_ms=d1, resumes=()) == 240 * S
    assert clock_left_ms(seq=2, accepted_ms=T0 + 10 * S, prev_deadline_ms=d1, resumes=()) == 300 * S


def test_clock_left_after_a_resume() -> None:
    """Bid 3 placed 2 s after a 10-minute pause that came after bid 2 with 0:04 left: the resume set
    resume + max(0:04, 5:00), and the pause used none of it."""
    bid2 = T0 + 100 * S
    _, d2 = new_deadline(T0, 0, bid2 + 1, bid2, DEFAULT_PHASES)
    paused_at = d2 - 4 * S
    resumed = paused_at + 600 * S
    total, deadline = resume_deadline(T0, 0, paused_at, d2, resumed, DEFAULT_PHASES)
    assert (total, deadline) == (600 * S, resumed + 300 * S)
    marks = (ResumeMark(2, deadline),)
    at = resumed + 2 * S
    assert clock_left_ms(seq=3, accepted_ms=at, prev_deadline_ms=d2, resumes=marks) == 298 * S
    # the resume is bid 3's: bid 2 and bid 4 don't see it
    assert clock_left_ms(seq=2, accepted_ms=bid2, prev_deadline_ms=bid2 + 5 * S, resumes=marks) == 5 * S
    d3 = at + 300 * S
    assert clock_left_ms(seq=4, accepted_ms=at + S, prev_deadline_ms=d3, resumes=marks) == 299 * S


def test_two_pauses_in_one_gap_take_the_last() -> None:
    """Two pauses between bid 1 and bid 2: the later resume's deadline (a resume never shortens it), whatever
    order the rows come in."""
    marks = (ResumeMark(1, T0 + 400 * S), ResumeMark(1, T0 + 900 * S))
    for rows in (marks, marks[::-1]):
        assert clock_left_ms(seq=2, accepted_ms=T0 + 800 * S, prev_deadline_ms=T0, resumes=rows) == 100 * S


def test_a_pause_before_the_first_bid() -> None:
    """A resume before any bid (`lastSeq` 0) is bid 1's deadline, even without a start row."""
    marks = (ResumeMark(0, T0 + 700 * S),)
    assert clock_left_ms(seq=1, accepted_ms=T0 + 650 * S, prev_deadline_ms=None, resumes=marks) == 50 * S


def test_clock_left_at_the_floor_edge() -> None:
    """B15: a bid at the floor's millisecond, 1 ms before its deadline: 1 ms left, never negative; and 0 at
    the deadline itself (which the bid path refuses as TOO_LATE, so it is shown as is, not nulled)."""
    assert clock_left_ms(seq=5, accepted_ms=T0 - 1, prev_deadline_ms=T0, resumes=()) == 1
    assert clock_left_ms(seq=5, accepted_ms=T0, prev_deadline_ms=T0, resumes=()) == 0


def test_null_without_a_start_row() -> None:
    assert clock_left_ms(seq=1, accepted_ms=T0, prev_deadline_ms=None, resumes=()) is None


def test_null_without_the_previous_bid() -> None:
    marks = (ResumeMark(5, T0 + S),)  # a resume after bid 5 is bid 6's, not bid 7's
    assert clock_left_ms(seq=7, accepted_ms=T0, prev_deadline_ms=None, resumes=marks) is None


def test_a_resume_in_the_gap_needs_no_previous_bid() -> None:
    """Review NIT 2: the resume's deadline is the one in force, exact even when bid seq-1's row is missing."""
    marks = (ResumeMark(6, T0 + 30 * S),)
    assert clock_left_ms(seq=7, accepted_ms=T0, prev_deadline_ms=None, resumes=marks) == 30 * S


def test_null_for_a_drop_with_an_old_resume_row() -> None:
    assert clock_left_ms(seq=1, accepted_ms=T0, prev_deadline_ms=T0 + S, resumes=None) is None


def test_null_below_zero() -> None:
    """Records that disagree (a bid after its deadline in force): null, not clamped to 0."""
    assert clock_left_ms(seq=2, accepted_ms=T0 + 1, prev_deadline_ms=T0, resumes=()) is None


def test_clock_left_refuses_a_bad_seq() -> None:
    with pytest.raises(ValueError, match="seq"):
        clock_left_ms(seq=0, accepted_ms=T0, prev_deadline_ms=T0, resumes=())


# ------------------------------------------------------------------ the audit rows
def test_read_resumes_since_b21f() -> None:
    rows = [("0", _iso(T0)), ("12", "2026-12-08T17:31:37.412+00:00")]
    assert read_resumes(rows) == (
        ResumeMark(0, T0),
        ResumeMark(12, to_ms(datetime(2026, 12, 8, 17, 31, 37, 412_000, tzinfo=UTC))),
    )
    assert read_resumes([]) == ()


@pytest.mark.parametrize(
    "row",
    [
        (None, "2026-12-08T17:00:00.000Z"),  # before B21f: no lastSeq
        ("-1", "2026-12-08T17:00:00.000Z"),
        ("1.0", "2026-12-08T17:00:00.000Z"),
        ("٣", "2026-12-08T17:00:00.000Z"),  # a non-ASCII digit
        ("9" * 5000, "2026-12-08T17:00:00.000Z"),  # past int()'s digit limit
        ("3", None),
        ("3", "not a time"),
        ("3", "2026-12-08T17:00:00"),  # naive
    ],
)
def test_read_resumes_any_unreadable_row_nulls_the_drop(row: tuple[str | None, str | None]) -> None:
    assert read_resumes([("1", _iso(T0)), row]) is None


def test_read_start_deadline() -> None:
    assert read_start_deadline([_iso(T0)]) == T0
    assert read_start_deadline([]) is None  # a stand-in start or a dev seed
    assert read_start_deadline([_iso(T0), _iso(T0)]) is None  # a drop starts once
    assert read_start_deadline([None]) is None
    assert read_start_deadline(["garbage"]) is None

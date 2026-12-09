"""B38: each bid's clock over random honest histories (`app/core/bidlog.py`).

A drop runs through `core.clock` as the services call it, on a database clock that never steps back: the start
(`start_deadline`), bids (`bid_now` on the floor, `new_deadline`), pauses and resumes (`resume_deadline`). Steps
include 0 ms (a bid or a pause in the previous one's millisecond: B15's floor edge), bids up to 1 ms before the
deadline, pauses before the first bid, pauses longer than the time left, several pauses between two bids. The
audit rows are written as `lifecycle.start_drop` / `_resume` write them (`deadlineAt`, `lastSeq`) and read back
through `read_start_deadline` / `read_resumes`.

For every bid, `clock_left_ms` is exactly the true deadline in force minus its time (never negative, so the
pause used none of it), and `reset_s` is the clock right after it rounded up: the phase's reset whenever the reset
set the deadline.
"""

from __future__ import annotations

from dataclasses import dataclass

from hypothesis import event, given
from hypothesis import strategies as st

from app.core.bidlog import clock_left_ms, read_resumes, read_start_deadline, reset_s
from app.core.clock import (
    DEFAULT_PHASES,
    MS_PER_S,
    Phase,
    bid_now,
    elapsed_since_start_ms,
    from_ms,
    new_deadline,
    resume_deadline,
    reset_seconds,
    start_deadline,
)
from app.core.hashchain import iso_ms
from tests.property._settings import PROPERTY
from tests.property._strategies import step_down_phases


@dataclass(frozen=True)
class Bid:
    at: int
    in_force: int  # `drops.deadline_at` when it was accepted
    deadline_after: int
    phase_reset: int  # the reset `new_deadline` applied


@dataclass(frozen=True)
class History:
    bids: list[Bid]
    start_row: str  # the ENGINE `drop.started` row's `deadlineAt`
    resume_rows: list[tuple[str | None, str | None]]  # each `drop.resumed` row's (`lastSeq`, `deadlineAt`)
    resumes_before: list[int]  # how many bids came before each resume


@st.composite
def histories(draw: st.DrawFn) -> History:
    phases: tuple[Phase, ...] = draw(st.one_of(st.just(DEFAULT_PHASES), step_down_phases()))
    started = draw(st.integers(1_700_000_000_000, 1_900_000_000_000))
    clock, total, deadline = started, 0, start_deadline(started, phases)
    floor, paused_at = started, None
    bids: list[Bid] = []
    resume_rows: list[tuple[str | None, str | None]] = []
    resumes_before: list[int] = []
    for _ in range(draw(st.integers(1, 40))):
        if paused_at is None:
            kind = draw(st.sampled_from(["bid", "bid", "pause"]))
            # per-mille of the time left: 0 = the same millisecond, 999 = the last moment; or 1 ms before it
            step = draw(st.one_of(st.integers(0, 999).map(lambda p: (deadline - clock) * p // 1000),
                                  st.just(deadline - clock - 1)))
            clock += step
            at, behind = bid_now(clock, floor)
            assert behind == 0 and at < deadline
            if kind == "bid":
                applied, after = new_deadline(started, total, deadline, at, phases)
                assert applied == reset_seconds(elapsed_since_start_ms(started, total, at), phases)
                bids.append(Bid(at, deadline, after, applied))
                floor, deadline = at, after
            else:
                paused_at = at
        else:
            clock += draw(st.one_of(st.just(0), st.integers(1, 2_000), st.integers(2_000, 1_800_000)))
            at, behind = bid_now(clock, paused_at)
            assert behind == 0
            total, deadline = resume_deadline(started, total, paused_at, deadline, at, phases)
            resume_rows.append((str(len(bids)), iso_ms(from_ms(deadline))))
            resumes_before.append(len(bids))
            floor, paused_at = at, None
    start_row = iso_ms(from_ms(start_deadline(started, phases)))
    return History(bids, start_row, resume_rows, resumes_before)


@PROPERTY
@given(histories())
def test_derived_clocks_match_the_engine(h: History) -> None:
    resumes = read_resumes(h.resume_rows)
    assert resumes is not None
    if any(n == 0 for n in h.resumes_before):
        event("a resume before the first bid")
    if any(h.resumes_before.count(n) >= 2 for n in h.resumes_before):
        event("two or more resumes between two bids")
    prev_deadline = read_start_deadline([h.start_row])
    for seq, bid in enumerate(h.bids, start=1):
        left = clock_left_ms(seq=seq, accepted_ms=bid.at, prev_deadline_ms=prev_deadline, resumes=resumes)
        assert left == bid.in_force - bid.at
        assert left >= 1  # a bid is accepted before its deadline
        clock_after = bid.deadline_after - bid.at
        got = reset_s(bid.at, bid.deadline_after)
        assert got == -(-clock_after // MS_PER_S)
        assert clock_after == max(left, bid.phase_reset * MS_PER_S)  # the contract's rule for the clock after
        if bid.deadline_after == bid.at + bid.phase_reset * MS_PER_S:
            assert got == bid.phase_reset
        else:
            event("the earlier deadline stood")
            assert left > bid.phase_reset * MS_PER_S
        if left <= MS_PER_S:
            event("a bid with 1 s or less left")
        prev_deadline = bid.deadline_after

"""B21d (concurrency-clock MINOR 1): the bid chain's deadline in force over random honest histories.

A drop runs on a database clock that never steps back (a step back right after a resume is B21f's). Bids,
pauses and resumes come in any order the drop allows, through `core.clock` as the services call it:
- `bid_now` on B15's floor for a bid and B21b's for a pause. B21f's stored floor (the latest start, bid,
  pause or resume) gives the same times here, because the model's clock never steps back (B21i review NIT 4);
- `new_deadline` for a bid; `resume_deadline` for a resume.

The steps include 0 ms (a pause or a resume in a bid's own millisecond), pauses before the first bid, pauses
longer than the time left, and several pauses between two bids. The pause and resume audit rows are written
as `lifecycle._pause` / `_resume` write them and read back through `_pair_resumes`: since B21f (B21i), with
`lastSeq` and `resumedAt`, or (drawn) as before B21f, without them.

For every bid after the first, `_deadline_in_force` is:
- never earlier than the true deadline (`drops.deadline_at` when the bid was accepted), so an honest bid is
  never flagged;
- exactly it, so a bid accepted at or after its true deadline is flagged. The one exception is on rows from
  before B21f: a pause and its resume that follow the bid in its own millisecond raise that bid's bound alone
  (`_deadline_in_force`'s docstring). On B21f's rows the resume is placed by `lastSeq`, after the bid
  (B21i criterion 2).

On B21f's rows a bid forged to a later time keeps that bound, so a following resume never excuses it
(`test_a_forged_later_time_gains_nothing`, B21i review MINOR 3).

B12c: after the whole history, `_deadline_now` (the `deadline_not_last_bid` invariant) is exactly the drop's
`deadline_at` (`test_the_deadline_now_is_the_true_one`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from hypothesis import event, given
from hypothesis import strategies as st

from app.core.clock import (
    DEFAULT_PHASES,
    Phase,
    bid_now,
    from_ms,
    new_deadline,
    resume_deadline,
    start_deadline,
    to_ms,
)
from app.core.hashchain import iso_ms
from app.modules.invariants.service import _deadline_in_force, _deadline_now, _pair_resumes
from tests.property._settings import PROPERTY
from tests.property._strategies import step_down_phases

DROP = "d"


@dataclass(frozen=True)
class Bid:
    at: int
    deadline_before: int  # the deadline in force when it was accepted
    deadline_after: int


@dataclass(frozen=True)
class History:
    bids: list[Bid]
    rows: list[tuple[Any, ...]]  # the drop's `drop.paused` / `drop.resumed` rows, in the chain's order
    resumed_after: list[tuple[int, int]]  # (a resume's time, how many bids came before it)
    placed: bool  # B21i: the rows carry B21f's `lastSeq` and `resumedAt`
    deadline: (
        int  # B12c: `drops.deadline_at` at the end (the start's, a bid's or a resume's, the last of them)
    )


@st.composite
def histories(draw: st.DrawFn, placed: bool | None = None) -> History:
    """`placed`: the rows' shape (None: drawn)."""
    phases: tuple[Phase, ...] = draw(st.one_of(st.just(DEFAULT_PHASES), step_down_phases()))
    placed = draw(st.booleans()) if placed is None else placed
    started = draw(st.integers(1_700_000_000_000, 1_900_000_000_000))
    clock, total, deadline = started, 0, start_deadline(started, phases)
    floor = started  # B15: the last bid, or the start before the first
    paused_at: int | None = None
    bids: list[Bid] = []
    rows: list[tuple[Any, ...]] = []
    resumed_after: list[tuple[int, int]] = []
    for _ in range(draw(st.integers(1, 40))):
        if paused_at is None:
            kind = draw(st.sampled_from(["bid", "bid", "pause"]))
            # per-mille of the time left: 0 = the same millisecond, 999 = the last moment
            clock += (deadline - clock) * draw(st.integers(0, 999)) // 1000
            at, behind = bid_now(clock, floor)
            assert behind == 0 and at < deadline  # the clock never steps back, and the drop is still on
            if kind == "bid":
                _, after = new_deadline(started, total, deadline, at, phases)
                bids.append(Bid(at, deadline, after))
                floor, deadline = at, after
            else:
                paused_at = at
                last_seq = str(len(bids)) if placed else None  # the drop's `last_seq` at the command
                rows.append((DROP, "drop.paused", iso_ms(from_ms(at)), None, None, last_seq, None))
        else:
            clock += draw(st.one_of(st.just(0), st.integers(1, 2_000), st.integers(2_000, 1_800_000)))
            at, behind = bid_now(clock, paused_at)
            assert behind == 0
            total, deadline = resume_deadline(started, total, paused_at, deadline, at, phases)
            resumed = (str(len(bids)), iso_ms(from_ms(at))) if placed else (None, None)
            paused_ms, deadline_at = str(at - paused_at), iso_ms(from_ms(deadline))
            rows.append((DROP, "drop.resumed", None, paused_ms, deadline_at, *resumed))
            resumed_after.append((at, len(bids)))
            paused_at = None
    return History(bids, rows, resumed_after, placed, deadline)


def _label(h: History) -> None:
    shape = "lastSeq" if h.placed else "before B21f"  # B21i review NIT 4: each event by the rows' shape
    event(f"{shape}: rows")
    gaps = [sum(1 for _, n in h.resumed_after if n == i) for i in range(1, len(h.bids))]
    if any(n >= 2 for n in gaps):
        event(f"{shape}: two or more resumes between two bids")
    if any(n == 0 for _, n in h.resumed_after):
        event(f"{shape}: a resume before the first bid")
    if any(b.at >= a.deadline_after for a, b in zip(h.bids, h.bids[1:], strict=False)):
        event(f"{shape}: a bid after the previous bid's deadline_after (a pause longer than the time left)")
    bid_times = {b.at for b in h.bids}
    if any(at in bid_times for at, _ in h.resumed_after):
        event(f"{shape}: a resume in a bid's own millisecond")


@PROPERTY
@given(histories())
def test_the_deadline_in_force_is_the_true_one(h: History) -> None:
    _label(h)
    resumes = _pair_resumes(h.rows).get(DROP, [])
    assert len(resumes) == len(h.resumed_after)  # every honest row is read
    positions = [n if h.placed else None for _, n in h.resumed_after]
    assert [r.after_seq for r in resumes] == positions  # B21i: placed after the bids before it, or by time
    for i in range(1, len(h.bids)):
        prev, bid = h.bids[i - 1], h.bids[i]
        found = to_ms(
            _deadline_in_force(
                from_ms(prev.deadline_after), from_ms(prev.at), from_ms(bid.at), resumes, seq=i + 1
            )
        )
        assert bid.at < bid.deadline_before <= found  # an honest bid is in time, and never flagged
        tie_after = not h.placed and any(n > i and at == bid.at for at, n in h.resumed_after)
        if not tie_after:
            assert found == bid.deadline_before  # exact: a bid at or after it is flagged


@PROPERTY
@given(histories(placed=True), st.data())
def test_a_forged_later_time_gains_nothing(h: History, data: st.DataObject) -> None:
    """B21i (review MINOR 3), on B21f's rows: bid i's `accepted_at` forged to any later time, past the pauses
    and resumes that follow it and up to 30 min after the drop's last event, keeps its true bound, so it is
    flagged once it reaches it (criterion 1; by time alone a following resume could raise it, B21d report §7).
    Forged earlier, back to the previous bid, its bound is never higher."""
    resumes = _pair_resumes(h.rows).get(DROP, [])
    last = max([b.at for b in h.bids] + [at for at, _ in h.resumed_after], default=0)  # 0: no bid to forge
    for i in range(1, len(h.bids)):
        prev, bid = h.bids[i - 1], h.bids[i]

        def bound(at: int, prev: Bid = prev, seq: int = i + 1) -> int:
            in_force = _deadline_in_force(
                from_ms(prev.deadline_after), from_ms(prev.at), from_ms(at), resumes, seq=seq
            )
            return to_ms(in_force)

        later = data.draw(st.integers(bid.at, last + 1_800_000))
        earlier = data.draw(st.integers(prev.at, bid.at))
        assert bound(later) == bid.deadline_before
        assert bound(earlier) <= bid.deadline_before


@PROPERTY
@given(histories())
def test_the_deadline_now_is_the_true_one(h: History) -> None:
    """B12c (`deadline_not_last_bid`): after any honest history with a bid, paused or not, `_deadline_now`
    is exactly the drop's `deadline_at`, on B21f's rows and on rows from before it (a resume in the last bid's
    own millisecond included)."""
    if not h.bids:
        return  # the invariant skips drops without bids
    _label(h)
    resumes = _pair_resumes(h.rows).get(DROP, [])
    last = h.bids[-1]
    found = _deadline_now(from_ms(last.deadline_after), from_ms(last.at), resumes, last_seq=len(h.bids))
    assert to_ms(found) == h.deadline
    if any(n == len(h.bids) for _, n in h.resumed_after):
        event("a resume after the last bid")

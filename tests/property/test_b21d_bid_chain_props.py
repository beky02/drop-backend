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

B12d: the rows are `_CLOCK_SQL`'s: the ENGINE's `drop.started` row first (its `startedAt`), each resume with
its `pausedTotalMs`. `_recompute` rebuilds every bid's deadline from the start, the phases and the rows alone,
and finds each stored `deadline_after` exactly, the first bid in time, and the paused total at each bid
(`test_the_recomputed_chain_is_exact`; from the start, and from the first bid when the drop has no start row).
A bid forged to its deadline in force or later is flagged, the first one (criterion 1,
`test_a_late_first_bid_is_flagged`) and any later one even with every stored `deadline_after` before it raised
(criterion 3, `test_a_raised_earlier_deadline_excuses_nothing`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from hypothesis import assume, event, given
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
from app.modules.invariants.service import (
    ChainBid,
    _deadline_in_force,
    _deadline_now,
    _pair_resumes,
    _paused_total,
    _recompute,
    _starts,
)
from tests.property._settings import PROPERTY
from tests.property._strategies import step_down_phases

DROP = "d"


@dataclass(frozen=True)
class Bid:
    at: int
    deadline_before: int  # the deadline in force when it was accepted
    deadline_after: int
    paused_total: int  # B12d: `drops.paused_total_ms` when it was accepted


@dataclass(frozen=True)
class History:
    bids: list[Bid]
    rows: list[tuple[Any, ...]]  # the drop's `drop.paused` / `drop.resumed` rows, in the chain's order
    resumed_after: list[tuple[int, int]]  # (a resume's time, how many bids came before it)
    placed: bool  # B21i: the rows carry B21f's `lastSeq` and `resumedAt`
    # B12c: `drops.deadline_at` at the end (the start's, a bid's or a resume's, the last of them)
    deadline: int
    started: int  # B12d: the start (`startedAt`, `drops.started_at`)
    phases: tuple[Phase, ...]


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
    # B12d: the ENGINE's start row comes first, as `lifecycle.start_drop` writes it
    rows: list[tuple[Any, ...]] = [(DROP, "drop.started", *[None] * 6, iso_ms(from_ms(started)))]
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
                bids.append(Bid(at, deadline, after, total))
                floor, deadline = at, after
            else:
                paused_at = at
                last_seq = str(len(bids)) if placed else None  # the drop's `last_seq` at the command
                pause_row = (DROP, "drop.paused", iso_ms(from_ms(at)), None, None, last_seq, None, None, None)
                rows.append(pause_row)
        else:
            clock += draw(st.one_of(st.just(0), st.integers(1, 2_000), st.integers(2_000, 1_800_000)))
            at, behind = bid_now(clock, paused_at)
            assert behind == 0
            total, deadline = resume_deadline(started, total, paused_at, deadline, at, phases)
            resumed = (str(len(bids)), iso_ms(from_ms(at))) if placed else (None, None)
            paused_ms, deadline_at = str(at - paused_at), iso_ms(from_ms(deadline))
            rows.append((DROP, "drop.resumed", None, paused_ms, deadline_at, *resumed, str(total), None))
            resumed_after.append((at, len(bids)))
            paused_at = None
    return History(bids, rows, resumed_after, placed, deadline, started, phases)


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
    assume(h.bids)  # the invariant skips drops without bids
    _label(h)
    resumes = _pair_resumes(h.rows).get(DROP, [])
    last = h.bids[-1]
    found = _deadline_now(from_ms(last.deadline_after), from_ms(last.at), resumes, last_seq=len(h.bids))
    assert to_ms(found) == h.deadline
    if any(n == len(h.bids) for _, n in h.resumed_after):
        event("a resume after the last bid")


def _chain(bids: list[Bid]) -> list[ChainBid]:
    return [ChainBid(i + 1, from_ms(b.at), from_ms(b.deadline_after)) for i, b in enumerate(bids)]


@PROPERTY
@given(histories())
def test_the_recomputed_chain_is_exact(h: History) -> None:
    """B12d criteria 1, 3 and 4: from the start row, the phases and the pause and resume rows alone, every
    honest bid is in time (the first against the start's deadline or a resume's before it), every stored
    `deadline_after` is the recomputed one, and the tail is the last bid with it; on B21f's rows and on rows
    from before B21f. The paused total at each bid is the drop's then (plan D2: by time, a resume in a bid's
    own millisecond after it paused 0 ms). Seeded from the first bid (a drop without a start row): the
    same."""
    assume(h.bids)
    _label(h)
    resumes = _pair_resumes(h.rows).get(DROP, [])
    starts = _starts(h.rows)
    assert starts == {DROP: from_ms(h.started)}
    for i, bid in enumerate(h.bids):
        assert _paused_total(resumes, from_ms(bid.at), seq=i + 1) == bid.paused_total
    last = h.bids[-1]
    for from_start in (True, False):
        found = _recompute(
            _chain(h.bids), resumes, started=starts[DROP], phases=h.phases, from_start=from_start
        )
        assert (found.in_time, found.exact) == (True, True)
        assert found.tail == (len(h.bids), from_ms(last.at), from_ms(last.deadline_after))
    first = h.bids[0]
    if first.deadline_before != start_deadline(h.started, h.phases):
        event("a resume before the first bid sets its deadline")


@PROPERTY
@given(histories(placed=True), st.data())
def test_a_late_first_bid_is_flagged(h: History, data: st.DataObject) -> None:
    """B12d criterion 1 (B21d concurrency NIT 4), on B21f's rows: the first bid forged (re-hashed) to its
    deadline in force (the start's, or a resume's before it) or later, up to 30 min after it, is late;
    forged to before the start, it is flagged too. 1 ms before its deadline it is in time."""
    assume(h.bids)
    resumes = _pair_resumes(h.rows).get(DROP, [])
    first = h.bids[0]

    def verdict(at: int) -> bool:
        forged = [ChainBid(1, from_ms(at), from_ms(first.deadline_after))]
        found = _recompute(forged, resumes, started=from_ms(h.started), phases=h.phases, from_start=True)
        return found.in_time

    late = data.draw(st.integers(first.deadline_before, first.deadline_before + 1_800_000))
    assert not verdict(late)
    assert verdict(first.deadline_before - 1)
    assert not verdict(h.started - data.draw(st.integers(1, 60_000)))


@PROPERTY
@given(histories(placed=True), st.data())
def test_a_raised_earlier_deadline_excuses_nothing(h: History, data: st.DataObject) -> None:
    """B12d criterion 3 (B21i concurrency MINOR 1), on B21f's rows: bid i forged (re-hashed) to its true
    deadline in force or later, and every stored `deadline_after` before it raised past the forged time (never
    going down, no hash changed). The stored values used to set the bound, and excused it; the recompute keeps
    the true bound, so the bid is late, and each raised value is flagged on its own (plan D3)."""
    assume(len(h.bids) >= 2)
    resumes = _pair_resumes(h.rows).get(DROP, [])
    i = data.draw(st.integers(1, len(h.bids) - 1))  # 0-based: bid i + 1, after at least one bid
    bid = h.bids[i]
    late = data.draw(st.integers(bid.deadline_before, bid.deadline_before + 1_800_000))
    raised = late + 3_600_000
    chain = [ChainBid(k + 1, from_ms(b.at), from_ms(raised + k)) for k, b in enumerate(h.bids[:i])]
    chain.append(ChainBid(i + 1, from_ms(late), from_ms(raised + i)))
    found = _recompute(chain, resumes, started=from_ms(h.started), phases=h.phases, from_start=True)
    assert not found.in_time
    assert found.tail is None
    honest = _recompute(chain[:-1], resumes, started=from_ms(h.started), phases=h.phases, from_start=True)
    assert (honest.in_time, honest.exact) == (True, False)  # the raised values alone: flagged, in time

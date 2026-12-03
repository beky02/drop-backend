"""B12d: the bid chain's deadlines from the drop's own terms and history (`invariants.service`), no database.

- Criterion 1 (B21d concurrency NIT 4): the first bid against the start's deadline, or a resume's before it
  (`_recompute` with the start as bid 0, from the ENGINE's `drop.started` row: `_starts`).
- Criterion 3 (B21i concurrency MINOR 1): each `deadline_after` recomputed (`new_deadline` with
  `_paused_total`), so raising a stored one excuses nothing; a stored one off the recomputed value is flagged
  on its own (plan D3).
- `_bid_chain` over its rows: the links, the recompute, the tails `deadline_not_last_bid` reads.

Random honest histories are in `tests/property/test_b21d_bid_chain_props.py`; the database runs in
`tests/integration/test_b15_clock_step.py` (B12d's section).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.core.clock import DEFAULT_PHASES, from_ms, new_deadline, resume_deadline, to_ms
from app.core.hashchain import hn, iso_ms
from app.modules.invariants.service import (
    ChainBid,
    Resume,
    Tail,
    _bid_chain,
    _paused_total,
    _phases,
    _recompute,
    _starts,
)

T = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)  # the start
S = timedelta(seconds=1)
MS = timedelta(milliseconds=1)
FIRST = T + 300 * S  # the start's deadline: the first reset (5:00) after it


def _after(at: datetime, in_force: datetime, paused_total_ms: int = 0) -> datetime:
    """The `deadline_after` the bid path writes for a bid at `at` (`new_deadline`)."""
    _, ms = new_deadline(to_ms(T), paused_total_ms, to_ms(in_force), to_ms(at), DEFAULT_PHASES)
    return from_ms(ms)


def _check(bids: list[ChainBid], resumes: list[Resume] | None = None, *, from_start: bool = True) -> Any:
    return _recompute(bids, resumes or [], started=T, phases=DEFAULT_PHASES, from_start=from_start)


# ------------------------------------------------------------------ criterion 1: the first bid
def test_a_first_bid_at_the_start_deadline_is_late() -> None:
    """The first deadline is the start's (`start_deadline`): 1 ms before it the bid is in time, and its
    `deadline_after` is the one the bid path wrote; at it, late (the bound is strict, as TOO_LATE)."""
    in_time = FIRST - MS
    found = _check([ChainBid(1, in_time, _after(in_time, FIRST))])
    assert found == (True, True, Tail(1, in_time, _after(in_time, FIRST)))
    assert _check([ChainBid(1, FIRST, FIRST + 300 * S)]) == (False, True, None)
    assert _check([ChainBid(1, FIRST + 10 * S, FIRST + 310 * S)]).in_time is False


def test_a_first_bid_before_the_start_is_flagged() -> None:
    """The start is bid 0: no bid before it (B15's floor before the first bid). At the start itself: in
    time."""
    assert _check([ChainBid(1, T - MS, _after(T, FIRST))]).in_time is False
    assert _check([ChainBid(1, T, _after(T, FIRST))]) == (True, True, Tail(1, T, _after(T, FIRST)))


def _long_pause_before_the_first_bid() -> tuple[Resume, int, datetime]:
    """Paused at T + 10 s (4:50 left), resumed 20 min later: the resume's deadline (`resume_deadline`)."""
    paused_at, resumed_at = T + 10 * S, T + 1210 * S
    total, deadline_ms = resume_deadline(
        to_ms(T), 0, to_ms(paused_at), to_ms(FIRST), to_ms(resumed_at), DEFAULT_PHASES
    )
    return Resume(resumed_at, from_ms(deadline_ms), 0, total), total, from_ms(deadline_ms)


@pytest.mark.parametrize("placed", [True, False], ids=["lastSeq 0", "before B21f, by time"])
def test_a_resume_before_the_first_bid_sets_its_deadline(placed: bool) -> None:
    """A pause longer than the time left, before any bid: the first bid after the start's deadline is in time
    for the resume's, with the resume's paused total in its phase; at the resume's deadline it is late."""
    resume, total, deadline = _long_pause_before_the_first_bid()
    resume = resume if placed else resume._replace(after_seq=None)
    at = T + 1211 * S
    assert FIRST < at < deadline
    honest = ChainBid(1, at, _after(at, deadline, total))
    assert _check([honest], [resume]) == (True, True, Tail(1, at, honest.deadline_after))
    assert _check([ChainBid(1, deadline, deadline + 300 * S)], [resume]).in_time is False
    assert (
        _check([ChainBid(1, deadline - MS, _after(deadline - MS, deadline, total))], [resume]).exact is True
    )


def test_a_resume_after_the_first_bid_is_not_its() -> None:
    """A resume placed after bid 1 (`lastSeq` 1) raises neither its bound nor its paused total, wherever bid 1
    is forged to (B21i's placement, now for the first bid too)."""
    resume, total, deadline = _long_pause_before_the_first_bid()
    after = resume._replace(after_seq=1)
    forged = T + 1211 * S
    assert _check([ChainBid(1, forged, _after(forged, deadline, total))], [after]).in_time is False
    assert _paused_total([after], forged, seq=1) == 0
    assert _paused_total([after], forged, seq=2) == total


def test_without_a_start_row_the_first_bid_seeds_the_chain() -> None:
    """Plan D1: a drop with no ENGINE start row (a test's stand-in start, the dev seeds) takes its first bid's
    stored `deadline_after` as the seed, unchecked, and checks the bids after it against it."""
    first = ChainBid(1, FIRST + 60 * S, FIRST + 600 * S)  # late by the start's deadline, and its own seed
    assert _check([first], from_start=False) == (True, True, Tail(1, first.accepted_at, first.deadline_after))
    second_at = first.deadline_after - MS
    second = ChainBid(2, second_at, _after(second_at, first.deadline_after))
    assert _check([first, second], from_start=False) == (
        True,
        True,
        Tail(2, second_at, second.deadline_after),
    )
    late = ChainBid(2, first.deadline_after, first.deadline_after + 300 * S)
    assert _check([first, late], from_start=False).in_time is False


# ------------------------------------------------------------------ criterion 3: recomputed, never trusted
def _two_bids() -> list[ChainBid]:
    one = T + 10 * S
    one_after = _after(one, FIRST)
    two = one + 100 * S
    return [ChainBid(1, one, one_after), ChainBid(2, two, _after(two, one_after))]


def test_an_honest_chain_is_exact() -> None:
    bids = _two_bids()
    assert _check(bids) == (True, True, Tail(2, bids[1].accepted_at, bids[1].deadline_after))


def test_a_raised_deadline_after_excuses_nothing() -> None:
    """B21i concurrency MINOR 1: bid 2 re-hashed to 10 min after bid 1's true deadline, and bid 1's
    `deadline_after` (not in the hash) raised past it. Trusted, the raised value excused bid 2; recomputed,
    bid 2 is late. Bid 1's raised value is flagged on its own too (plan D3)."""
    one, _ = _two_bids()
    late = one.deadline_after + 600 * S
    raised = late + 3600 * S
    forged = [one._replace(deadline_after=raised), ChainBid(2, late, raised + 1 * S)]
    assert _check(forged) == (False, False, None)  # late, whatever was stored
    assert _check(forged[:1]) == (True, False, Tail(1, one.accepted_at, one.deadline_after))


@pytest.mark.parametrize("shift", [MS, -MS, 300 * S], ids=["raised 1 ms", "lowered 1 ms", "raised 5 min"])
def test_a_stored_deadline_off_the_recomputed_one_is_flagged(shift: timedelta) -> None:
    """Plan D3: each stored `deadline_after` must be the recomputed one. The tail keeps the recomputed value,
    so `deadline_not_last_bid` compares the drop's deadline with it."""
    one, two = _two_bids()
    found = _check([one, two._replace(deadline_after=two.deadline_after + shift)])
    assert found == (True, False, Tail(2, two.accepted_at, two.deadline_after))


def test_a_bid_before_the_previous_one_stops_the_recompute() -> None:
    one, two = _two_bids()
    assert _check([one, two._replace(accepted_at=one.accepted_at - MS)]) == (False, True, None)


def test_the_paused_total_is_the_last_resume_before_the_bid() -> None:
    """Plan D2: the `pausedTotalMs` of the last resume before bid `seq`, by its place (`lastSeq` < seq) and
    its time (at or before the bid), or by time alone on rows from before B21f; 0 before any."""
    resumes = [Resume(T + 20 * S, FIRST, 0, 5000), Resume(T + 60 * S, FIRST, 1, 9000)]
    assert _paused_total(resumes, T + 10 * S, seq=1) == 0  # before the first resume's time
    assert _paused_total(resumes, T + 30 * S, seq=1) == 5000
    assert _paused_total(resumes, T + 90 * S, seq=1) == 5000  # the second is bid 2's (`lastSeq` 1)
    assert _paused_total(resumes, T + 90 * S, seq=2) == 9000
    assert _paused_total(resumes, T + 50 * S, seq=2) == 5000  # placed before bid 2, but after it by time
    by_time = [r._replace(after_seq=None) for r in resumes]
    assert _paused_total(by_time, T + 60 * S, seq=1) == 9000  # both ends inclusive
    assert _paused_total(resumes[::-1], T + 90 * S, seq=2) == 9000  # review NIT 1: whatever their order


def test_the_paused_total_moves_the_phase() -> None:
    """The recompute counts phases on live time: 20 min paused before a bid at T + 21 min keeps it in the
    warm-up (5:00), where the wall clock would say heating (3:00)."""
    at = T + 1260 * S
    resumes = [Resume(T + 1250 * S, at + 290 * S, 0, 1_200_000)]
    deadline_after = _after(at, at + 290 * S, 1_200_000)
    assert deadline_after == at + 300 * S
    assert _check([ChainBid(1, at, deadline_after)], resumes) == (True, True, Tail(1, at, at + 300 * S))
    assert _check([ChainBid(1, at, at + 180 * S)], resumes).exact is False


# ------------------------------------------------------------------ unreadable terms: flagged, never excused
@pytest.mark.parametrize(
    ("raw", "why"),
    [
        ([], "no phase"),
        ([{"from_s": 0, "reset_s": 0}], "a reset below 1 s"),
        ([{"from_s": 0}], "no reset"),
        ([{"from_s": "soon", "reset_s": 300}], "a boundary that isn't a number"),
        ({"from_s": 0, "reset_s": 300}, "not a list"),
        (None, "none at all"),
    ],
)
def test_unreadable_phases_check_nothing(raw: Any, why: str) -> None:
    assert _phases(raw) is None, why
    assert _recompute(_two_bids(), [], started=T, phases=_phases(raw), from_start=True) == (
        False,
        False,
        None,
    )


def test_the_stored_phases_are_read() -> None:
    raw = [{"from_s": p.from_s, "reset_s": p.reset_s, "kind": "warmup"} for p in DEFAULT_PHASES]
    assert _phases(raw) == DEFAULT_PHASES  # B26b's `kind` is ignored


def test_no_start_time_checks_nothing() -> None:
    assert _recompute(_two_bids(), [], started=None, phases=DEFAULT_PHASES, from_start=False) == (
        False,
        False,
        None,
    )


def _start_row(drop: str, started_at: object) -> tuple[Any, ...]:
    return (drop, "drop.started", *[None] * 6, started_at)


@pytest.mark.parametrize(
    ("started_at", "found"),
    [
        (iso_ms(T), T),
        (None, None),
        ("soon", None),
        ("2026-12-03T12:00:00", None),  # naive
    ],
    ids=["read", "no startedAt", "not a time", "naive"],
)
def test_the_start_row_is_read(started_at: object, found: datetime | None) -> None:
    """`_starts`: the ENGINE `drop.started` row's `startedAt`; None when it can't be read (its drop is then
    flagged); no key for a drop without one. Pause and resume rows are skipped."""
    rows = [_start_row("d1", started_at), ("d2", "drop.paused", iso_ms(T), None, None, "0", None, None, None)]
    assert _starts(rows) == {"d1": found}


def test_a_second_start_row_is_flagged() -> None:
    """Review NIT 3: a drop starts once (`start_drop` acts only on a SCHEDULED drop, under its lock), so a
    second start row, the same time or another, makes the start unreadable: flagged, never excused."""
    assert _starts([_start_row("d1", iso_ms(T)), _start_row("d1", iso_ms(T))]) == {"d1": None}
    assert _starts([_start_row("d1", iso_ms(T)), _start_row("d1", iso_ms(T + S))]) == {"d1": None}


# ------------------------------------------------------------------ `_bid_chain` over its rows
DROP = str(uuid.UUID("01938a5e-0000-7000-8000-000000000001"))
GENESIS = b"\x11" * 32
RAW_PHASES = [{"from_s": p.from_s, "reset_s": p.reset_s} for p in DEFAULT_PHASES]


def _rows(bids: list[ChainBid], *, started_at: datetime | None = T) -> list[tuple[Any, ...]]:
    """`_BIDS_SQL`'s rows for `bids`, hashed as the bid path hashes them."""
    rows: list[tuple[Any, ...]] = []
    prev = GENESIS
    for seq, at, deadline_after in bids:
        digest = bytes.fromhex(hn(prev.hex(), DROP, seq, f"Bidder_{seq}", 1, iso_ms(at)))
        rows.append(
            (DROP, seq, f"Bidder_{seq}", 1, at, deadline_after, prev, digest, GENESIS, started_at, RAW_PHASES)
        )
        prev = digest
    return rows


def test_bid_chain_flags_and_tails() -> None:
    """Clean from the start row, with the tail `deadline_not_last_bid` reads; flagged when the start row can't
    be read; seeded from the first bid without one where stand-ins exist; a drop with a late bid is flagged
    and has no tail."""
    bids = _two_bids()
    tail = Tail(2, bids[1].accepted_at, bids[1].deadline_after)
    for stand_ins in (True, False):
        assert _bid_chain(_rows(bids), {}, {DROP: T}, stand_ins=stand_ins) == ([], {DROP: tail})
        assert _bid_chain(_rows(bids), {}, {DROP: None}, stand_ins=stand_ins) == ([DROP], {})
    assert _bid_chain(_rows(bids), {}, {}, stand_ins=True) == ([], {DROP: tail})  # seeded from bid 1
    assert _bid_chain(_rows(bids, started_at=None), {}, {}, stand_ins=True) == ([DROP], {})
    late = [bids[0], ChainBid(2, bids[0].deadline_after, bids[0].deadline_after + 300 * S)]
    assert _bid_chain(_rows(late), {}, {DROP: T}, stand_ins=False) == ([DROP], {})


def test_without_stand_ins_a_drop_needs_its_start_row() -> None:
    """Review MINOR 1: outside dev and test (`deployment.env`), every drop with bids went through
    `start_drop`, so a drop without its start row is flagged, never seeded from bid 1's stored
    `deadline_after` (which would reopen B21i MINOR 1's forgery for bid 2)."""
    assert _bid_chain(_rows(_two_bids()), {}, {}, stand_ins=False) == ([DROP], {})


@pytest.mark.parametrize("shift", [MS, -MS], ids=["1 ms later", "1 ms earlier"])
def test_a_start_row_off_the_drops_start_is_flagged(shift: timedelta) -> None:
    """Review NIT 3: the start row's `startedAt` is `drops.started_at` (`start_drop` writes both from one
    `now`), the time phases count from on the bid path; a drop where they differ is flagged."""
    rows = _rows(_two_bids(), started_at=T + shift)
    assert _bid_chain(rows, {}, {DROP: T}, stand_ins=True) == ([DROP], {})


def test_bid_chain_still_checks_the_links() -> None:
    """A broken hash or a seq gap is flagged as before, with the deadlines exact (the tail is still read)."""
    bids = _two_bids()
    rows = _rows(bids)
    rows[1] = (*rows[1][:7], b"\x00" * 32, *rows[1][8:])
    tail = Tail(2, bids[1].accepted_at, bids[1].deadline_after)
    assert _bid_chain(rows, {}, {DROP: T}, stand_ins=False) == ([DROP], {DROP: tail})
    gap = _rows([bids[0], bids[1]._replace(seq=3)])
    assert _bid_chain(gap, {}, {DROP: T}, stand_ins=False)[0] == [DROP]

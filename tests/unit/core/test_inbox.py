"""`app.core.inbox` (B22a plan D7): who a run of committed bids outbids, and the inbox's constants."""

from __future__ import annotations

import uuid

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.inbox import PAGE_SIZE, RETENTION_MS, Outbid, SeqBid, outbids

A, B, C = (uuid.UUID(int=n) for n in (1, 2, 3))


def _bids(start: int, *users: uuid.UUID) -> list[SeqBid[uuid.UUID]]:
    return [SeqBid(start + i, u, f"h{start + i}") for i, u in enumerate(users)]


def test_constants_follow_the_contract() -> None:
    assert RETENTION_MS == 90 * 24 * 3600 * 1000  # "kept 90 days" (0019: interval '2160 hours')
    assert PAGE_SIZE == 50  # "Pages of 50"


def test_a_bid_outbids_the_bidder_before_it() -> None:
    assert outbids(None, _bids(1, A, B)) == [Outbid(A, 2, "h2")]


def test_the_first_bid_outbids_no_one() -> None:
    assert outbids(None, _bids(1, A)) == []
    assert outbids(None, []) == []


def test_the_previous_bid_counts_for_the_first_of_the_run() -> None:
    [previous, *run] = _bids(4, C, A)
    assert outbids(previous, run) == [Outbid(C, 5, "h5")]


def test_a_bidder_never_outbids_themself() -> None:
    assert outbids(None, _bids(1, A, A, A)) == []


def test_each_user_gets_their_newest_outbid_only() -> None:
    # A leads, B outbids A (2), C outbids B (3), A outbids C (4), B outbids A (5)
    assert outbids(None, _bids(1, A, B, C, A, B)) == [Outbid(C, 4, "h4"), Outbid(A, 5, "h5")]


def test_an_answered_outbid_is_dropped() -> None:
    # B outbids A (2), A bids again (3): A answered, so only B (outbid by A at 3) is told
    assert outbids(None, _bids(1, A, B, A)) == [Outbid(B, 3, "h3")]


def test_the_leader_after_the_run_is_never_told() -> None:
    found = outbids(None, _bids(1, A, B, C, B))
    assert B not in {o.user_id for o in found}


def test_the_result_is_in_bid_order() -> None:
    found = outbids(None, _bids(1, C, B, A, C))
    assert [o.seq for o in found] == sorted(o.seq for o in found)


@pytest.mark.parametrize(
    ("previous", "run"),
    [
        (None, [SeqBid(1, A, "a"), SeqBid(3, B, "b")]),  # a gap
        (None, [SeqBid(2, A, "a"), SeqBid(1, B, "b")]),  # out of order
        (SeqBid(3, A, "a"), [SeqBid(5, B, "b")]),  # the run doesn't follow the previous bid
        (None, [SeqBid(0, A, "a")]),  # seqs start at 1
    ],
)
def test_a_run_must_be_consecutive(previous: SeqBid[uuid.UUID] | None, run: list[SeqBid[uuid.UUID]]) -> None:
    with pytest.raises(ValueError, match="consecutive"):
        outbids(previous, run)


@given(st.lists(st.sampled_from([A, B, C]), max_size=30), st.integers(min_value=0, max_value=5))
def test_outbids_property(users: list[uuid.UUID], split: int) -> None:
    """Any run, split anywhere into an already-read part (its last bid the previous) and a new one."""
    bids = _bids(1, *users)
    split = min(split, len(bids))
    previous = bids[split - 1] if split else None
    run = bids[split:]
    found = outbids(previous, run)
    told = [o.user_id for o in found]
    assert len(told) == len(set(told)) and [o.seq for o in found] == sorted(o.seq for o in found)
    by_seq = {b.seq: b for b in bids}
    for o in found:
        outbidding = by_seq[o.seq]
        assert o.handle == outbidding.handle and outbidding.user_id != o.user_id
        assert by_seq[o.seq - 1].user_id == o.user_id  # they led right before it
        assert o.seq in {b.seq for b in run}
        # never told when they bid again later in the run (answered), so never the leader after it
        assert not any(b.user_id == o.user_id and b.seq > o.seq for b in run)
    # everyone outbid in the run who didn't bid again after their last outbid is told
    for b in run:
        before = by_seq.get(b.seq - 1)
        if before is None or before.user_id == b.user_id:
            continue
        answered = any(x.user_id == before.user_id and x.seq > b.seq for x in run)
        later = any(x.seq > b.seq and by_seq[x.seq - 1].user_id == before.user_id != x.user_id for x in run)
        if not answered and not later:
            assert Outbid(before.user_id, b.seq, b.handle) in found

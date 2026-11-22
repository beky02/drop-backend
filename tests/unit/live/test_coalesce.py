"""`live.coalesce` (B08 plan §3.4, D3, D4): at most one `bid` message per interval per drop, always the latest
bid's deadline and leader; `registered` at most once per interval. Pure: times are passed in (ms)."""

from __future__ import annotations

import itertools
from typing import Any

import pytest

from app.modules.live.coalesce import BidCoalescer, RegisteredCoalescer

DROP = "0190f0a0-0000-7000-8000-000000000001"


def due(c: BidCoalescer | RegisteredCoalescer) -> float | None:
    """`due_at` read through a call (mypy would keep a narrowed property value across statements)."""
    return c.due_at


def bid(seq: int, *, handle: str | None = None, deadline: str | None = None) -> dict[str, Any]:
    who = handle or f"Bidder_{seq}"
    at = f"2026-11-22T10:00:{seq % 60:02d}.000Z"
    return {
        "type": "bid",
        "dropId": DROP,
        "seq": seq,
        "bid": {"seq": seq, "handle": who, "phoneMask": None, "at": at},
        "deadlineAt": deadline or f"2026-11-22T10:05:{seq % 60:02d}.000Z",
        "leaderHandle": who,
        "bidCount": seq,
        "phaseIndex": 0,
        "resetS": 300,
    }


# ------------------------------------------------------------------ bids
def test_slow_bids_pass_unchanged() -> None:
    c = BidCoalescer(200)
    assert c.offer(bid(1), now=0) == [bid(1)]
    assert c.offer(bid(2), now=250) == [bid(2)]
    assert c.offer(bid(3), now=450) == [bid(3)]
    assert due(c) is None and c.last_sent_seq == 3


def test_a_burst_is_held_then_sent_as_one_message() -> None:
    c = BidCoalescer(200)
    assert c.offer(bid(1), now=0) == [bid(1)]
    for seq, t in [(2, 10), (3, 50), (4, 120)]:
        assert c.offer(bid(seq), now=t) == []
    assert due(c) == 200
    (msg,) = c.flush(now=200)
    assert msg == {
        **bid(4),
        "fromSeq": 2,
        "recentBids": [bid(2)["bid"], bid(3)["bid"], bid(4)["bid"]],
    }
    assert due(c) is None and c.last_sent_seq == 4
    # the next window starts at the flush
    assert c.offer(bid(5), now=300) == []
    assert due(c) == 400


def test_coalesced_message_keeps_the_last_five_rows() -> None:
    c = BidCoalescer(200)
    c.offer(bid(1), now=0)
    for seq in range(2, 12):
        assert c.offer(bid(seq), now=seq) == []
    (msg,) = c.flush(now=200)
    assert msg["fromSeq"] == 2 and msg["seq"] == 11 and msg["bid"] == bid(11)["bid"]
    assert [r["seq"] for r in msg["recentBids"]] == [7, 8, 9, 10, 11]


def test_one_held_bid_goes_out_plain() -> None:
    """A held window with a single bid is that bid: no `fromSeq`, no `recentBids` (the 0.5.0 shape)."""
    c = BidCoalescer(200)
    c.offer(bid(1), now=0)
    assert c.offer(bid(2), now=100) == []
    assert c.flush(now=200) == [bid(2)]


def test_latest_by_seq_even_out_of_order() -> None:
    """Around an engine handover two relays can deliver out of order: the latest is the highest seq."""
    c = BidCoalescer(200)
    c.offer(bid(1), now=0)
    assert c.offer(bid(3, deadline="2026-11-22T10:09:00.000Z"), now=10) == []
    assert c.offer(bid(2), now=20) == []
    (msg,) = c.flush(now=200)
    assert (msg["seq"], msg["fromSeq"], msg["deadlineAt"]) == (3, 2, "2026-11-22T10:09:00.000Z")
    assert [r["seq"] for r in msg["recentBids"]] == [2, 3]


def test_a_hole_inside_the_window_shows_as_a_gap() -> None:
    """Held 2, 4, 5 (3 is late: it will be dropped when it comes). The message covers only 4..5, so a client
    at 1 sees a gap and re-subscribes, instead of applying 2..5 and never getting bid 3's row (review)."""
    c = BidCoalescer(200)
    c.offer(bid(1), now=0)
    for seq, t in [(2, 10), (4, 20), (5, 30)]:
        assert c.offer(bid(seq), now=t) == []
    (msg,) = c.flush(now=200)
    assert (msg["fromSeq"], msg["seq"]) == (4, 5)
    assert [r["seq"] for r in msg["recentBids"]] == [4, 5]
    assert c.offer(bid(3), now=210) == []  # the late one: already passed
    c.offer(bid(6), now=220)
    c.offer(bid(8), now=230)
    assert c.flush(now=400) == [bid(8)]  # a hole right before the latest: the latest alone, plain


@pytest.mark.parametrize("seq", [1, 2])
def test_duplicates_and_older_seqs_are_dropped(seq: int) -> None:
    """At-least-once delivery: a seq at or below the last one sent, or already held, never goes out twice."""
    c = BidCoalescer(200)
    c.offer(bid(1), now=0)
    c.offer(bid(2), now=10)
    assert c.offer(bid(seq), now=20) == []
    (msg,) = c.flush(now=200)
    assert msg == bid(2)
    assert c.offer(bid(2), now=500) == [] and c.offer(bid(1), now=500) == []


def test_flush_with_nothing_held_sends_nothing() -> None:
    c = BidCoalescer(200)
    assert c.flush(now=0) == []
    c.offer(bid(1), now=0)
    assert c.flush(now=10) == []


def test_flush_before_a_lifecycle_message_ignores_the_window() -> None:
    """A `closed` must come after the last bid: the held bid goes out at once, even mid-window."""
    c = BidCoalescer(200)
    c.offer(bid(1), now=0)
    c.offer(bid(2), now=10)
    assert c.flush(now=20) == [bid(2)]
    assert due(c) is None


def test_a_late_timer_is_caught_up_by_the_next_offer() -> None:
    c = BidCoalescer(200)
    c.offer(bid(1), now=0)
    c.offer(bid(2), now=10)
    (msg,) = c.offer(bid(3), now=260)  # the window ended at 200; its timer didn't run yet
    assert (msg["fromSeq"], msg["seq"]) == (2, 3)


def test_at_most_one_message_per_interval_at_50_bids_per_s() -> None:
    c = BidCoalescer(200)
    sent: list[tuple[float, dict[str, Any]]] = []

    def timer() -> None:  # what the hub's timer does when the window ends
        at = due(c)
        if at is not None:
            sent.extend((at, m) for m in c.flush(now=at))

    for i in range(1, 251):  # 5 s at 50 bids/s
        now = i * 20.0
        at = due(c)
        if at is not None and at <= now:
            timer()
        sent += [(now, m) for m in c.offer(bid(i), now=now)]
    timer()
    times = [t for t, _ in sent]
    assert all(b - a >= 200 for a, b in itertools.pairwise(times))
    assert len(sent) <= 26  # 5 s / 200 ms, plus the first
    expected_from = 1
    for _, m in sent:  # consecutive messages continue each other: no gap, nothing lost
        assert m.get("fromSeq", m["seq"]) == expected_from
        expected_from = m["seq"] + 1
    assert sent[-1][1]["seq"] == 250


def test_interval_must_be_positive() -> None:
    with pytest.raises(ValueError, match="interval"):
        BidCoalescer(0)
    with pytest.raises(ValueError, match="interval"):
        RegisteredCoalescer(-1)


# ------------------------------------------------------------------ registered
def registered(count: int, seq: int = 0) -> dict[str, Any]:
    return {"type": "registered", "dropId": DROP, "seq": seq, "registeredCount": count}


def test_registered_first_goes_out_then_one_per_interval() -> None:
    c = RegisteredCoalescer(1000)
    assert c.offer(registered(1), now=0) == registered(1)
    assert c.offer(registered(2), now=100) is None
    assert c.offer(registered(3), now=200) is None
    assert due(c) == 1000
    assert c.flush(now=1000) == registered(3)  # the latest received; the hub recounts before sending
    assert due(c) is None
    assert c.offer(registered(4), now=2500) == registered(4)


def test_registered_counts_can_go_down() -> None:
    """Leaves send `registered` too: the latest wins, never the highest (plan D4)."""
    c = RegisteredCoalescer(1000)
    c.offer(registered(5), now=0)
    c.offer(registered(7), now=10)
    c.offer(registered(6), now=20)
    assert c.flush(now=1000) == registered(6)


def test_registered_flush_with_nothing_held() -> None:
    c = RegisteredCoalescer(1000)
    assert c.flush(now=0) is None

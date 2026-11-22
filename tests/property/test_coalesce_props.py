"""Properties of `live.coalesce.BidCoalescer` (B08 plan D3): any arrival pattern → at most one message per
interval, consecutive messages continue each other, nothing is lost, the last message is the highest seq."""

from __future__ import annotations

import itertools
from typing import Any

from hypothesis import given
from hypothesis import strategies as st

from app.modules.live.coalesce import RECENT_IN_BID, BidCoalescer
from tests.property._settings import PROPERTY
from tests.unit.live.test_coalesce import bid

INTERVAL = 200.0


def _run(arrivals: list[tuple[float, int]]) -> list[tuple[float, dict[str, Any]]]:
    """Feed (time, seq) arrivals in order, firing the window timer exactly when it is due, as the hub does."""
    c = BidCoalescer(INTERVAL)
    sent: list[tuple[float, dict[str, Any]]] = []

    def timer_until(now: float) -> None:
        due = c.due_at
        if due is not None and due <= now:
            sent.extend((due, m) for m in c.flush(now=due))

    for now, seq in arrivals:
        timer_until(now)
        sent.extend((now, m) for m in c.offer(bid(seq), now=now))
    timer_until(float("inf"))
    return sent


gaps = st.lists(st.floats(min_value=0, max_value=500, allow_nan=False), min_size=1, max_size=120)


def _times(steps: list[float]) -> list[float]:
    out, t = [], 0.0
    for step in steps:
        t += step
        out.append(t)
    return out


@PROPERTY
@given(steps=gaps, dupes=st.lists(st.integers(0, 119), max_size=20))
def test_in_order_arrivals_are_all_delivered_without_gaps(steps: list[float], dupes: list[int]) -> None:
    """Seqs arrive in order, some twice (at-least-once relay): every seq is covered once, in order."""
    times = _times(steps)
    arrivals = [(t, i + 1) for i, t in enumerate(times)]
    for d in dupes:  # a duplicate delivery right after the original
        if d < len(arrivals):
            t, seq = arrivals[d]
            arrivals.append((t, seq))
    arrivals.sort(key=lambda a: a[0])
    sent = _run(arrivals)
    expected_from = 1
    for _, m in sent:
        assert m.get("fromSeq", m["seq"]) == expected_from
        expected_from = m["seq"] + 1
    assert expected_from == len(times) + 1  # the last message is the highest seq: nothing lost


@PROPERTY
@given(steps=gaps, swaps=st.lists(st.integers(0, 118), max_size=30))
def test_any_order_rate_and_shape(steps: list[float], swaps: list[int]) -> None:
    """Out-of-order arrivals (two relays around a handover): still one message per interval at most, seqs only
    go up, the shape is the schema's, and the highest seq always goes out last."""
    times = _times(steps)
    seqs = list(range(1, len(times) + 1))
    for i in swaps:  # swap neighbours: local disorder
        if i + 1 < len(seqs):
            seqs[i], seqs[i + 1] = seqs[i + 1], seqs[i]
    sent = _run(list(zip(times, seqs, strict=True)))
    emitted = [t for t, _ in sent]
    assert all(b - a >= INTERVAL - 1e-6 for a, b in itertools.pairwise(emitted))  # float ms
    last = 0
    for _, m in sent:
        assert m["seq"] > last
        last = m["seq"]
        if "fromSeq" in m:
            rows = m["recentBids"]
            assert 2 <= len(rows) <= RECENT_IN_BID
            assert [r["seq"] for r in rows] == sorted(r["seq"] for r in rows)
            assert rows[-1] == m["bid"] and all(m["fromSeq"] <= r["seq"] <= m["seq"] for r in rows)
        else:
            assert "recentBids" not in m
        assert m["bid"]["seq"] == m["seq"] == m["bidCount"]
    assert last == len(times)

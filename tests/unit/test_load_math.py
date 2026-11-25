"""B12: the load harness's maths (`tests/load/_measure.py`)."""

from __future__ import annotations

import random

import pytest

from tests.load._measure import (
    TARGETS,
    ClockSample,
    db_offset_ms,
    fanout_latencies,
    knee,
    per_second,
    percentiles,
    poisson_offsets,
    table,
    verdicts,
)


def test_percentiles_nearest_rank() -> None:
    values = [float(v) for v in range(1, 101)]  # 1..100
    assert percentiles(values) == {"n": 100, "p50": 50.0, "p95": 95.0, "p99": 99.0, "max": 100.0}
    assert percentiles([]) == {"n": 0}
    assert percentiles([7.0])["p99"] == 7.0


def test_poisson_offsets_have_the_rate_and_stay_in_the_window() -> None:
    offsets = poisson_offsets(200, 60, random.Random(1))  # noqa: S311 - pacing, not secrets
    assert all(0 < t < 60 for t in offsets)
    assert offsets == sorted(offsets)
    assert 11_000 < len(offsets) < 13_000  # 12,000 expected
    assert poisson_offsets(0, 60, random.Random(1)) == []  # noqa: S311


def test_db_offset_uses_the_shortest_round_trip() -> None:
    samples = [
        ClockSample(sent=1000.0, db=900.0, received=1010.0),  # rtt 10
        ClockSample(sent=2000.0, db=1902.0, received=2004.0),  # rtt 4: host 2002 when DB read 1902
    ]
    assert db_offset_ms(samples) == (100.0, 4.0)


def test_fanout_counts_every_bid_a_coalesced_message_covers() -> None:
    accepted = {1: 100.0, 2: 150.0, 3: 180.0}
    # one message at host 300 covering seqs 1..3, DB = host - 20
    got = fanout_latencies([(300.0, 1, 3)], accepted, offset_ms=20.0)
    assert got == [180.0, 130.0, 100.0]
    assert fanout_latencies([(300.0, 1, 3)], accepted, offset_ms=20.0, every=2) == [130.0]
    assert fanout_latencies([(300.0, 4, 4)], accepted, offset_ms=0.0) == []  # unknown seq: skipped


def test_per_second() -> None:
    assert per_second([0.0, 0.5, 1.0]) == 2.0
    assert per_second([1.0]) == 0.0


def test_knee_is_the_highest_rate_held() -> None:
    rows = [
        {"offered": 100, "achieved": 100.0, "p95_ms": 40.0},
        {"offered": 150, "achieved": 149.0, "p95_ms": 90.0},
        {"offered": 200, "achieved": 181.0, "p95_ms": 1400.0},  # saturated
    ]
    assert knee(rows, p95_limit_ms=150) == 150.0
    assert knee(rows[2:], p95_limit_ms=150) is None


@pytest.mark.parametrize(
    ("figures", "met"),
    [
        ({"bids": {"http_ms": {"p95": 120.0}}}, True),
        ({"bids": {"http_ms": {"p95": 151.0}}}, False),
        ({}, None),
    ],
)
def test_a_target_verdict(figures: dict[str, object], met: bool | None) -> None:
    (row,) = [r for r in verdicts(figures) if r["target"].startswith("Bid API p95")]
    assert row["met"] is met


def test_targets_are_tdd_10_1() -> None:
    assert [t.limit for t in TARGETS] == [20_000, 200, 150, 1000, 1000]
    assert "MISSED" in table(verdicts({"sockets": {"held": 5000}}))

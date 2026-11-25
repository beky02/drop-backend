"""B12 load maths, pure: percentiles, Poisson pacing, the database clock offset, fan-out latencies, the knee,
and the TDD §10.1 targets with their verdicts. Unit-tested in `tests/unit/test_load_math.py`."""

from __future__ import annotations

import math
import random
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final


def percentiles(values: Sequence[float]) -> dict[str, float]:
    """Nearest-rank p50/p95/p99 and the max, in the values' unit, to 0.1. Empty: `{"n": 0}`."""
    if not values:
        return {"n": 0}
    ordered = sorted(values)

    def rank(p: float) -> float:
        return ordered[min(len(ordered) - 1, max(0, math.ceil(p * len(ordered)) - 1))]

    return {
        "n": len(ordered),
        "p50": round(rank(0.50), 1),
        "p95": round(rank(0.95), 1),
        "p99": round(rank(0.99), 1),
        "max": round(ordered[-1], 1),
    }


def poisson_offsets(rate: float, seconds: float, rng: random.Random) -> list[float]:
    """The arrival times (seconds from the start) of a Poisson process at `rate` per second."""
    if rate <= 0 or seconds <= 0:
        return []
    out: list[float] = []
    at = rng.expovariate(rate)
    while at < seconds:
        out.append(at)
        at += rng.expovariate(rate)
    return out


@dataclass(frozen=True)
class ClockSample:
    """One `SELECT clock_timestamp()`: host ms when sent, the DB clock (ms), host ms when answered."""

    sent: float
    db: float
    received: float


def db_offset_ms(samples: Iterable[ClockSample]) -> tuple[float, float]:
    """(host − DB clock in ms, the round trip it was read with): from the sample with the shortest round trip,
    the DB read taken at its midpoint (B08's method)."""
    best = min(samples, key=lambda s: s.received - s.sent)
    rtt = best.received - best.sent
    return best.sent + rtt / 2 - best.db, rtt


def fanout_latencies(
    deliveries: Iterable[Sequence[float]],
    accepted_ms: Mapping[int, float],
    offset_ms: float,
    *,
    every: int = 1,
) -> list[float]:
    """Commit → client, in ms. Each delivery is (receive host ms, fromSeq, seq): a coalesced message delivers
    every bid from fromSeq to seq at once (TDD §6.2), so its wait counts. A bid's commit time is its
    `accepted_at` (DB ms) moved to the host clock by `offset_ms`. `every`: only seqs divisible by it."""
    out: list[float] = []
    for received, first, last in deliveries:
        for seq in range(int(first), int(last) + 1):
            if seq % every == 0 and seq in accepted_ms:
                out.append(received - (accepted_ms[seq] + offset_ms))
    return out


def per_second(times: Sequence[float]) -> float:
    """Events per second between the first and the last of `times` (seconds)."""
    if len(times) < 2:
        return 0.0
    span = max(times) - min(times)
    return round((len(times) - 1) / span, 1) if span > 0 else 0.0


def knee(rows: Sequence[Mapping[str, Any]], *, p95_limit_ms: float, min_share: float = 0.95) -> float | None:
    """The highest offered rate whose bids were accepted at ≥ `min_share` of it with p95 ≤ the limit."""
    good = [
        float(r["offered"])
        for r in rows
        if r["achieved"] >= min_share * r["offered"]
        and r["p95_ms"] is not None
        and r["p95_ms"] <= p95_limit_ms
    ]
    return max(good) if good else None


@dataclass(frozen=True)
class Target:
    key: str  # where the measured value sits in a run's figures, dotted
    limit: float
    text: str
    higher_is_better: bool = False

    def verdict(self, figures: Mapping[str, Any]) -> dict[str, Any]:
        value: Any = figures
        for part in self.key.split("."):
            value = value.get(part) if isinstance(value, Mapping) else None
        met = (
            None if value is None else (value >= self.limit if self.higher_is_better else value <= self.limit)
        )
        return {"target": self.text, "limit": self.limit, "measured": value, "met": met}


# TDD §10.1. The client-side 4G acknowledgement and the availability can't be measured here (gap plan).
TARGETS: Final = (
    Target("sockets.held", 20_000, "Concurrent viewers per drop: 20,000", higher_is_better=True),
    Target("bids.achieved_per_s", 200, "Burst bid rate per drop: 200 bids/s", higher_is_better=True),
    Target("bids.http_ms.p95", 150, "Bid API p95 (server) ≤ 150 ms"),
    Target("fanout_ms.p95", 1000, "Event fan-out p95 (commit → client) ≤ 1 s"),
    Target("close_ms.max", 1000, "Close latency (deadline → closed event) ≤ 1 s"),
)


def verdicts(figures: Mapping[str, Any], targets: Sequence[Target] = TARGETS) -> list[dict[str, Any]]:
    return [target.verdict(figures) for target in targets]


def table(rows: Sequence[Mapping[str, Any]]) -> str:
    """The verdicts as text, for the run's output (`make load` runs with `-s`)."""
    lines = []
    for row in rows:
        mark = {True: "met", False: "MISSED", None: "n/a"}[row["met"]]
        lines.append(f"  {mark:>6}  {row['target']}: measured {row['measured']}")
    return "\n".join(lines)

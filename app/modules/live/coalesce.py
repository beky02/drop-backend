"""Per-drop coalescing of the live stream (TDD §6.2 "fan-out control"; B08 plan §3.4, D3, D4).

Pure state machines: the caller passes its clock (ms) and arms a timer at `due_at`. One per drop per gateway
process: every socket of that drop on the process shares the stream, so this is per-socket coalescing at the
cost of one decision per message.

**Bids** (`BidCoalescer`): a bid goes out at once if the drop sent none in the last `interval_ms`; otherwise
it is held with the other bids of the window, and at the window's end they go out as **one** message: the
highest-seq bid as it was (its `deadlineAt`, `leaderHandle`, `bidCount`, `phaseIndex`, `resetS`: deadlines
never go down, so the latest is the furthest), plus `fromSeq` and `recentBids` (the last 5, oldest first,
ending with `bid`) of the run of consecutive seqs that ends at the latest: a hole in the window shows to the
client as a gap. A window holding one bid sends it unchanged. A seq at or below the last one sent, or already
held, is dropped: the relay delivers at least once. Before a lifecycle message the caller flushes, so a
`closed` always follows the last bid.

**Registered** (`RegisteredCoalescer`): at most one per interval; the latest payload received is kept (joins
and leaves both send it, so a count can go down). The hub reads a fresh count before it sends one.
"""

from __future__ import annotations

from typing import Any, Final

RECENT_IN_BID: Final = 5  # ws-events.schema.json: bid.recentBids maxItems


def _positive(interval_ms: float) -> float:
    if not interval_ms > 0:
        raise ValueError("interval_ms must be positive")
    return interval_ms


class BidCoalescer:
    def __init__(self, interval_ms: float) -> None:
        self._interval = _positive(interval_ms)
        self._held: dict[int, dict[str, Any]] = {}
        self._last_emit: float | None = None
        self._last_sent_seq = 0

    @property
    def last_sent_seq(self) -> int:
        return self._last_sent_seq

    @property
    def due_at(self) -> float | None:
        """When the held bids must go out (the caller's clock), or None if nothing is held."""
        if not self._held or self._last_emit is None:
            return None
        return self._last_emit + self._interval

    def offer(self, payload: dict[str, Any], now: float) -> list[dict[str, Any]]:
        """A `bid` payload arrived. Returns what to send now (0 or 1 message)."""
        seq = int(payload["seq"])
        if seq <= self._last_sent_seq or seq in self._held:
            return []
        due = self.due_at
        if due is None and (self._last_emit is None or now - self._last_emit >= self._interval):
            self._last_emit = now
            self._last_sent_seq = seq
            return [payload]
        self._held[seq] = payload
        if due is not None and now >= due:  # the window's timer is late: send it with this bid
            return self.flush(now)
        return []

    def flush(self, now: float) -> list[dict[str, Any]]:
        """Send what is held, now (the window's timer, or before a lifecycle message)."""
        if not self._held:
            return []
        held = [self._held[s] for s in sorted(self._held)]
        self._held.clear()
        self._last_emit = now
        latest = held[-1]
        self._last_sent_seq = int(latest["seq"])
        # The message covers only the run of consecutive seqs that ends at the latest. A hole inside the
        # window (an out-of-order delivery whose missing bid comes later or never: it is dropped then) must
        # show to the client as a gap, so it re-subscribes, instead of skipping that bid's row for good.
        run = [latest]
        for h in reversed(held[:-1]):
            if int(h["seq"]) != int(run[0]["seq"]) - 1:
                break
            run.insert(0, h)
        if len(run) == 1:
            return [latest]
        rows = [h["bid"] for h in run[-RECENT_IN_BID:]]
        return [{**latest, "fromSeq": int(run[0]["seq"]), "recentBids": rows}]


class RegisteredCoalescer:
    def __init__(self, interval_ms: float) -> None:
        self._interval = _positive(interval_ms)
        self._held: dict[str, Any] | None = None
        self._last_emit: float | None = None

    @property
    def due_at(self) -> float | None:
        if self._held is None or self._last_emit is None:
            return None
        return self._last_emit + self._interval

    def offer(self, payload: dict[str, Any], now: float) -> dict[str, Any] | None:
        """A `registered` payload arrived. Returns the one to send now, or None (held for the window)."""
        if self._held is None and (self._last_emit is None or now - self._last_emit >= self._interval):
            self._last_emit = now
            return payload
        self._held = payload
        return None

    def flush(self, now: float) -> dict[str, Any] | None:
        held, self._held = self._held, None
        if held is not None:
            self._last_emit = now
        return held

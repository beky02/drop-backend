"""The notifications inbox's pure rules (B22a plan D7, D6; contract `Notification`).

- `outbids(previous, run)`: who a run of a drop's committed bids outbids. A bid outbids the bidder of the bid
  right before it (the leader it replaced), never its own bidder. Each user gets their newest outbid only (the
  inbox keeps one OUTBID per drop), and none when they bid again later in the run (they answered it: they lead
  again or were outbid again). In the order of the outbidding bids (the writer sorts by user for its locks).
  Generic over the user id (any hashable: the module passes UUIDs; `app.core` imports no `uuid`).
- `RETENTION_MS`: notices are kept 90 days from their `createdAt` (0019's guard: `interval '2160 hours'`).
- `PAGE_SIZE`: the inbox's page.
"""

from __future__ import annotations

from collections.abc import Hashable, Sequence
from dataclasses import dataclass
from typing import Final

RETENTION_MS: Final = 90 * 24 * 3600 * 1000
PAGE_SIZE: Final = 50


@dataclass(frozen=True, slots=True)
class SeqBid[U: Hashable]:
    """A committed bid of one drop: its seq, its bidder and the handle hashed with it."""

    seq: int
    user_id: U
    handle: str


@dataclass(frozen=True, slots=True)
class Outbid[U: Hashable]:
    """`user_id` was outbid by the bid `seq`, whose handle is `handle`."""

    user_id: U
    seq: int
    handle: str


def outbids[U: Hashable](previous: SeqBid[U] | None, run: Sequence[SeqBid[U]]) -> list[Outbid[U]]:
    """The outbids of `run` (a drop's bids in seq order, consecutive), `previous` being the bid right before
    it (None when the run starts at the drop's first bid)."""
    expected = 1 if previous is None else previous.seq + 1
    for bid in run:
        if bid.seq != expected:
            raise ValueError("a run of bids must be consecutive seqs after the previous bid")
        expected += 1
    newest: dict[U, Outbid[U]] = {}
    last_bid: dict[U, int] = {}
    before = previous
    for bid in run:
        if before is not None and before.user_id != bid.user_id:
            newest[before.user_id] = Outbid(before.user_id, bid.seq, bid.handle)
        last_bid[bid.user_id] = bid.seq
        before = bid
    return sorted((o for o in newest.values() if last_bid.get(o.user_id, 0) < o.seq), key=lambda o: o.seq)

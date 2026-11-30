"""Live snapshots (WS `snapshot`; TDD §6.2 + v1.1; B08 plan §3.3, D9, D10).

`read_public_snapshot` reads, inside the caller's REPEATABLE READ snapshot (one consistent view), through the
owning modules' interfaces: the drop with the DB clock (`drops.live_view`), its ACTIVE registration count, its
last 20 bids, and their bidders' handles and **current** masks (`users.public_identities`). `build_snapshot`
shapes it (pure). The result is the public part, the same for every socket of the drop; the hub adds
`serverTime` and the socket's `isRegistered` when it sends it to a player (or to anyone once the drop has
ended), and builds a non-player's `lobby` from the same read (`lobby.py`, B21a).

- `seq` and `bidCount` = `drops.last_seq`; the clock fields come from `core.live.snapshot_clock` (D9).
- `phases[i].kind` (B26b): the drop's kinds as `drops.live_view` read them (`core.schedule.phase_kinds`);
  null on every phase of a drop of 6–8 phases.
- `leaderHandle` / `leaderPhoneMask`: the leader (the last bidder), null before the first bid and on a
  CANCELLED drop (nobody won it).
- `recentBids`: oldest first; each row's `handle` is the one the bid was hashed with, its `phoneMask` the
  bidder's current choice (D10).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.clock import from_ms, to_ms
from app.core.hashchain import iso_ms
from app.core.live import public_status, snapshot_clock
from app.core.money import Santim
from app.core.schedule import kind_at
from app.modules.bids.interface import RecentBid, recent_bids
from app.modules.drops.interface import LiveDrop, live_view
from app.modules.registrations.interface import counts
from app.modules.users.interface import BidIdentity, public_identities

# The public statuses of a drop that is over (`core.live.SNAPSHOT_STATUSES`; the old POSTPONED status ended
# the drop until B25): anyone may see its snapshot.
ENDED_STATUSES: Final = frozenset({"POSTPONED", "CLOSED", "AWARDED", "NO_WINNER", "CANCELLED"})


@dataclass(frozen=True, slots=True)
class PublicSnapshot:
    """A drop's public snapshot and what the hub needs to go with it."""

    drop_id: uuid.UUID
    seq: int
    payload: dict[str, Any]  # the `snapshot` message without `serverTime` and `isRegistered`
    read_at_ms: int  # the DB clock of the read
    ladder: tuple[Santim, ...]
    leader_user_id: uuid.UUID | None
    view: LiveDrop  # the drop as read: the lobby's clock inputs (B21a)
    registered: int  # its ACTIVE registrations, as read

    @property
    def ended(self) -> bool:
        """Over (or cancelled): its snapshot goes to anyone, its log being public (ADR-019 §3)."""
        return self.payload["status"] in ENDED_STATUSES


def _iso(value: datetime | None) -> str | None:
    return None if value is None else iso_ms(value)


def _iso_ms(value: int | None) -> str | None:
    return None if value is None else iso_ms(from_ms(value))


def _ms(value: datetime | None) -> int | None:
    return None if value is None else to_ms(value)


def build_snapshot(
    view: LiveDrop,
    *,
    registered: int,
    bids: list[RecentBid],
    identities: Mapping[uuid.UUID, BidIdentity],
) -> dict[str, Any]:
    status = public_status(view.status)
    clock = snapshot_clock(
        view.status,
        started_at=_ms(view.started_at),
        deadline_at=_ms(view.deadline_at),
        paused_at=_ms(view.paused_at),
        paused_total_ms=view.paused_total_ms,
        closed_at=_ms(view.closed_at),
        now=to_ms(view.now),
        phases=view.phases,
    )
    leader = None if status == "CANCELLED" or view.leader_user_id is None else view.leader_user_id
    leader_identity = None if leader is None else identities.get(leader)
    if leader is not None and leader_identity is None and bids:  # the user row is gone: the hashed handle
        leader_identity = BidIdentity(bids[-1].handle, None)
    return {
        "type": "snapshot",
        "dropId": str(view.id),
        "seq": view.last_seq,
        "status": status,
        "startAt": iso_ms(view.start_at),
        "startedAt": _iso(view.started_at),
        "pausedTotalMs": view.paused_total_ms,
        "pausedAt": _iso_ms(clock.paused_at),
        "deadlineAt": _iso_ms(clock.deadline_at),
        "phaseIndex": clock.phase_index,
        "resetS": clock.reset_s,
        "nextPhaseAt": _iso_ms(clock.next_phase_at),
        "phases": [
            {"fromS": p.from_s, "resetS": p.reset_s, "kind": kind_at(view.phase_kinds, i)}
            for i, p in enumerate(view.phases)
        ],
        "ladderSantim": [int(f) for f in view.ladder],
        "entryFeeSantim": int(view.entry_fee_santim),
        "maxSpendSantim": int(view.max_spend_santim),
        "maxBids": len(view.ladder),  # B20a: bids each player may make
        "bidCount": view.last_seq,
        "registeredCount": registered,
        "leaderHandle": None if leader_identity is None else leader_identity.handle,
        "leaderPhoneMask": None if leader_identity is None else leader_identity.phone_mask,
        "recentBids": [
            {
                "seq": b.seq,
                "handle": b.handle,
                "phoneMask": None if b.user_id not in identities else identities[b.user_id].phone_mask,
                "at": iso_ms(b.accepted_at),
            }
            for b in bids
        ],
    }


async def read_public_snapshot(conn: AsyncConnection, drop_id: uuid.UUID) -> PublicSnapshot | None:
    """The drop's public snapshot, or None when REST would answer 404 (missing, DRAFT, no product image).
    Run it in a REPEATABLE READ, READ ONLY transaction (`app.shared.db.snapshot`)."""
    view = await live_view(conn, drop_id)
    if view is None:
        return None
    registered = (await counts(conn, [drop_id]))[drop_id]
    bids = await recent_bids(conn, drop_id)
    wanted = {b.user_id for b in bids}
    if view.leader_user_id is not None:
        wanted.add(view.leader_user_id)
    identities = await public_identities(conn, wanted)
    payload = build_snapshot(view, registered=registered, bids=bids, identities=identities)
    return PublicSnapshot(
        drop_id, view.last_seq, payload, to_ms(view.now), view.ladder, view.leader_user_id, view, registered
    )

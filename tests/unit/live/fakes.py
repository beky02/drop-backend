"""In-memory stand-ins for the gateway's feed, database source and sockets (B08 unit tests).

- `FakeFeed`: subscriptions are confirmed at once (unless down); `publish` delivers to the hub like Redis
  would, only on subscribed channels; `go_down` / `come_back` drive the hub's feed-loss path.
- `FakeSource`: the "database". Each drop's state (`seq`, status) is read when the hub *starts* a snapshot
  read (like a statement start); `hold()` makes reads wait until `release()`, to interleave messages with a
  read.
- `FakeTransport`: what a socket sent (parsed) and how it was closed; `stall()` makes it stop reading.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.clock import DEFAULT_PHASES
from app.core.fees import DEFAULT_LADDER_SANTIM
from app.core.money import Santim
from app.modules.bids.interface import RecentBid
from app.modules.drops.interface import LiveDrop
from app.modules.live.clock_sync import DbClock
from app.modules.live.connection import Conn
from app.modules.live.feed import FeedDownError, FeedHandler
from app.modules.live.hub import Hub, drop_channel, user_channel
from app.modules.live.snapshot import PublicSnapshot, build_snapshot
from app.modules.live.tickets import TicketClaims
from app.shared.config import Settings

START = datetime(2026, 11, 22, 17, 0, tzinfo=UTC)
DROP = uuid.UUID("0190f0a0-0000-7000-8000-000000000001")
OTHER_DROP = uuid.UUID("0190f0a0-0000-7000-8000-000000000002")
ALICE, BOB = (
    uuid.UUID("0190f0a0-0000-7000-8000-0000000000a1"),
    uuid.UUID("0190f0a0-0000-7000-8000-0000000000b2"),
)
SESSION_A, SESSION_B = uuid.uuid4(), uuid.uuid4()


def settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "drop_env": "test",
        "gateway_bid_interval_ms": 30,
        "gateway_registered_interval_ms": 60,
        "gateway_feed_grace_ms": 150,
        "gateway_send_queue_max": 64,
    }
    return Settings(_env_file=None, **{**values, **overrides})


def bid(seq: int, *, drop: uuid.UUID = DROP, mask: str | None = None) -> dict[str, Any]:
    at = (START + timedelta(seconds=seq)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return {
        "type": "bid",
        "dropId": str(drop),
        "seq": seq,
        "bid": {"seq": seq, "handle": f"Bidder_{seq}", "phoneMask": mask, "at": at},
        "deadlineAt": (START + timedelta(minutes=5, seconds=seq)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "leaderHandle": f"Bidder_{seq}",
        "bidCount": seq,
        "phaseIndex": 0,
        "resetS": 300,
    }


def lifecycle(kind: str, seq: int, *, drop: uuid.UUID = DROP) -> dict[str, Any]:
    fields: dict[str, dict[str, Any]] = {
        "paused": {"reason": "Network trouble"},
        "resumed": {"deadlineAt": "2026-11-22T17:30:00.000Z", "pausedTotalMs": 60_000},
        "cancelled": {"reason": "Supplier problem"},
        "closed": {
            "closedAt": "2026-11-22T17:40:00.000Z",
            "winnerHandle": "Bidder_1",
            "totalBids": seq,
            "finalHash": "ab" * 32,
        },
        "started": {
            "startedAt": "2026-11-22T17:00:00.000Z",
            "deadlineAt": "2026-11-22T17:05:00.000Z",
            "resetS": 300,
        },
        "phase.soon": {"nextPhaseIndex": 1, "at": "2026-11-22T17:20:00.000Z", "newResetS": 180},
        "postponed": {},
    }
    return {"type": kind, "dropId": str(drop), "seq": seq, **fields[kind]}


def registered(count: int, *, drop: uuid.UUID = DROP) -> dict[str, Any]:
    return {"type": "registered", "dropId": str(drop), "seq": 0, "registeredCount": count}


def you(
    seq: int, *, drop: uuid.UUID = DROP, balance: int = 10_000, registered: bool = True
) -> dict[str, Any]:
    return {
        "type": "you",
        "dropId": str(drop),
        "seq": seq,
        "isRegistered": registered,
        "entryPaidSantim": 1000,
        "bidsUsed": 1,
        "spentSantim": 1200,
        "nextBidNumber": 2,
        "nextFeeSantim": 300,
        "balanceSantim": balance,
        "freeTokens": 0,
        "maxBids": 10,
        "isLeader": False,
        "todaySpentSantim": 1200,
        "dailyLimitSantim": 30_000,
        "monthSpentSantim": 1200,
        "monthlyLimitSantim": 200_000,
        "breakUntil": None,
    }


class FakeFeed:
    def __init__(self) -> None:
        self.up = True
        self.subscribed: set[str] = set()
        self.handler: FeedHandler | None = None
        self.subscribe_calls = 0

    def start(self, handler: FeedHandler) -> None:
        self.handler = handler

    async def stop(self) -> None:
        return None

    async def subscribe(self, channel: str) -> None:
        self.subscribe_calls += 1
        await asyncio.sleep(0)
        if not self.up:
            raise FeedDownError("down")
        self.subscribed.add(channel)

    async def unsubscribe(self, channel: str) -> None:
        self.subscribed.discard(channel)

    def publish(self, channel: str, payload: dict[str, Any] | bytes) -> None:
        if not self.up or channel not in self.subscribed or self.handler is None:
            return
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.handler.on_message(channel, data)

    def go_down(self) -> None:
        self.up = False
        assert self.handler is not None
        self.handler.on_down()

    def come_back(self) -> None:
        self.up = True
        assert self.handler is not None
        self.handler.on_up()


class FakeSource:
    def __init__(self) -> None:
        self.seq: dict[uuid.UUID, int] = {DROP: 0, OTHER_DROP: 0}
        self.status: dict[uuid.UUID, str] = {DROP: "LIVE", OTHER_DROP: "LIVE"}
        self.registered_users: set[uuid.UUID] = set()
        self.count = 7
        self.counted_at = 0
        self.live: set[uuid.UUID] | None = None  # None: every session is live
        self.fail_snapshots = False
        self.snapshot_reads = 0
        self._gate: asyncio.Event | None = None

    def hold(self) -> None:
        """Reads started from now on wait for `release()` (holding twice keeps the same gate)."""
        if self._gate is None:
            self._gate = asyncio.Event()

    def release(self) -> None:
        if self._gate is not None:
            self._gate.set()
            self._gate = None

    def view(self, drop_id: uuid.UUID, seq: int) -> LiveDrop:
        return LiveDrop(
            id=drop_id,
            status=self.status[drop_id],
            start_at=START,
            ladder=DEFAULT_LADDER_SANTIM,
            phases=DEFAULT_PHASES,
            max_duration_s=10_800,
            entry_fee_santim=Santim(1000),
            started_at=START,
            deadline_at=START + timedelta(minutes=5),
            paused_at=START + timedelta(minutes=2) if self.status[drop_id] == "PAUSED" else None,
            paused_total_ms=0,
            last_seq=seq,
            leader_user_id=ALICE if seq else None,
            closed_at=None,
            now=START + timedelta(minutes=1),
        )

    async def snapshot(self, drop_id: uuid.UUID) -> PublicSnapshot | None:
        self.snapshot_reads += 1
        if self.fail_snapshots:
            raise ConnectionError("db down")
        if drop_id not in self.seq:
            return None
        seq = self.seq[drop_id]  # read when the read starts, like a statement
        read_at = self.counted_at
        if self._gate is not None:
            await self._gate.wait()
        bids = [
            RecentBid(s, ALICE, f"Bidder_{s}", START + timedelta(seconds=s))
            for s in range(max(1, seq - 19), seq + 1)
        ]
        payload = build_snapshot(self.view(drop_id, seq), registered=self.count, bids=bids, identities={})
        return PublicSnapshot(drop_id, seq, payload, read_at, DEFAULT_LADDER_SANTIM, ALICE if seq else None)

    async def you(self, drop_id: uuid.UUID, user_id: uuid.UUID, snap: PublicSnapshot) -> dict[str, Any]:
        return you(snap.seq, drop=drop_id, registered=user_id in self.registered_users)

    async def registered_count(self, drop_id: uuid.UUID) -> tuple[int, int]:
        return self.count, self.counted_at

    async def live_sessions(self, pairs: Any) -> set[uuid.UUID]:
        wanted = {s for s, _ in pairs}
        return wanted if self.live is None else wanted & self.live

    async def sample_clock(self, clock: DbClock) -> None:
        return None


class FakeTransport:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.raw: list[str] = []
        self.closed: int | None = None
        self._stall: asyncio.Event | None = None

    def stall(self) -> None:
        self._stall = asyncio.Event()

    async def send_text(self, data: str) -> None:
        if self._stall is not None:
            await self._stall.wait()
        self.raw.append(data)
        self.sent.append(json.loads(data))

    async def close(self, code: int) -> None:
        self.closed = code

    def types(self) -> list[str]:
        return [m["type"] for m in self.sent]

    def of(self, kind: str) -> list[dict[str, Any]]:
        return [m for m in self.sent if m["type"] == kind]


class Client:
    """A socket admitted to the hub, with its sender running."""

    def __init__(self, hub: Hub, claims: TicketClaims, queue_max: int = 64) -> None:
        self.transport = FakeTransport()
        self.conn = Conn(self.transport, claims, queue_max=queue_max)
        self.hub = hub
        self.task: asyncio.Task[None] | None = None

    async def admit(self) -> int | None:
        refused = await self.hub.admit(self.conn)
        if refused is None:
            self.task = asyncio.create_task(self.conn.run_sender())
        return refused

    async def sub(self, drop_id: uuid.UUID = DROP) -> None:
        await self.hub.sub(self.conn, drop_id)
        await settle()

    def leave(self) -> None:
        self.hub.release(self.conn)
        if self.task is not None:
            self.task.cancel()


async def settle(rounds: int = 20) -> None:
    for _ in range(rounds):
        await asyncio.sleep(0)


def spectator() -> TicketClaims:
    return TicketClaims(None, None)


def signed_in(user: uuid.UUID = ALICE, session: uuid.UUID | None = None) -> TicketClaims:
    return TicketClaims(user, session or (SESSION_A if user == ALICE else SESSION_B))


__all__ = ["drop_channel", "user_channel"]

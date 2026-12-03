"""In-memory stand-ins for the gateway's feed, database source and sockets (B08 unit tests).

- `FakeFeed`: subscriptions are confirmed at once (unless down); `publish` delivers to the hub like Redis
  would, only on subscribed channels; `go_down` / `come_back` drive the hub's feed-loss path.
- `FakeSource`: the "database". Each drop's state (`seq`, status, deadline) is read when the hub *starts* a
  snapshot read (like a statement start); `hold()` makes reads wait until `release()`, to interleave messages
  with a read. `registered_users` are the players (ALICE and BOB by default, plus every `Rig.client()` without
  claims); anyone else is an outsider (B21a: the lobby, or nothing before the start). `you_reads` counts the
  member reads, `count_reads` the `registered` recounts. Session checks (B21g): `live` is read when a read
  starts (with one of the `SESSION_READS` permits, as `DbLiveSource`), `session_reads` keeps each read's
  pairs, `hold_sessions()` / `release_sessions()` gate them apart from the snapshots, `fail_sessions` fails
  them, and `session_users` gives a session its owner (another user's pair is not live, but its session id
  still comes back for the owner's pair, as with `auth.live_sessions`). `fail_you` fails the member reads;
  `probe()` is B30's snapshot-path read (`fail_probe`, `hold_probe()` / `release_probe()`).
- `FakeTransport`: what a socket sent (parsed) and how it was closed; `stall()` makes it stop reading.
- `FakeTime`: a monotonic clock, the DB clock riding on it, and timers that fire only when `advance` passes
  them: the lobby's ticks are tested without sleeping (B13a).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.clock import DEFAULT_PHASES, from_ms, to_ms
from app.core.fees import DEFAULT_LADDER_SANTIM
from app.core.money import Santim
from app.core.schedule import PHASE_KINDS
from app.modules.bids.interface import RecentBid
from app.modules.drops.interface import LiveDrop
from app.modules.live.clock_sync import DbClock
from app.modules.live.connection import Conn
from app.modules.live.feed import FeedDownError, FeedHandler
from app.modules.live.hub import Hub, drop_channel, user_channel
from app.modules.live.snapshot import PublicSnapshot, build_snapshot
from app.modules.live.source import SESSION_READS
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
        "paused": {
            "reason": "Network trouble",
            "pausedAt": "2026-11-22T17:10:00.000Z",
            "remainingMs": 120_000,
        },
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
        "postponed": {  # B25 (0.13.32): an admin's postpone; both times required since 0.13.34 (B25a)
            "startAt": "2026-11-23T17:00:00.000Z",
            "postponedFromStartAt": "2026-11-22T17:00:00.000Z",
        },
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
    def __init__(self, now_ms: Callable[[], int] | None = None) -> None:
        self.seq: dict[uuid.UUID, int] = {DROP: 0, OTHER_DROP: 0}
        self.status: dict[uuid.UUID, str] = {DROP: "LIVE", OTHER_DROP: "LIVE"}
        self.deadline: dict[uuid.UUID, datetime] = {}  # default START + 5 min
        self.registered_users: set[uuid.UUID] = {ALICE, BOB}  # registered in every drop
        self.registered_in: set[tuple[uuid.UUID, uuid.UUID]] = set()  # (drop, user): in that drop only
        self.count = 7
        self.counted_at = 0
        self.live: set[uuid.UUID] | None = None  # None: every session is live
        self.session_users: dict[uuid.UUID, uuid.UUID] = {}  # a session's owner (unlisted: whoever asks)
        self.session_reads: list[set[tuple[uuid.UUID, uuid.UUID]]] = []  # the pairs of each read
        self.fail_sessions = False
        self.fail_snapshots = False
        self.fail_you = False
        self.fail_probe = False
        self.probe_reads = 0
        self._probe_gate: asyncio.Event | None = None
        self.snapshot_reads = 0
        self.you_reads = 0
        self.count_reads = 0
        self._now_ms = now_ms  # the DB clock (FakeTime); None: START + 1 min, read at `counted_at`
        self._gate: asyncio.Event | None = None
        self._session_gate: asyncio.Event | None = None
        self._session_permits = asyncio.Semaphore(SESSION_READS)  # as `DbLiveSource`: a read starts with one

    def hold_sessions(self) -> None:
        """Session reads started from now on wait for `release_sessions()`."""
        if self._session_gate is None:
            self._session_gate = asyncio.Event()

    def release_sessions(self) -> None:
        if self._session_gate is not None:
            self._session_gate.set()
            self._session_gate = None

    def hold(self) -> None:
        """Reads started from now on wait for `release()` (holding twice keeps the same gate)."""
        if self._gate is None:
            self._gate = asyncio.Event()

    def release(self) -> None:
        if self._gate is not None:
            self._gate.set()
            self._gate = None

    def view(
        self, drop_id: uuid.UUID, seq: int, status: str | None = None, now: datetime | None = None
    ) -> LiveDrop:
        status = self.status[drop_id] if status is None else status
        started = status not in ("SCHEDULED", "POSTPONED")
        return LiveDrop(
            id=drop_id,
            status=status,
            start_at=START,
            ladder=DEFAULT_LADDER_SANTIM,
            phases=DEFAULT_PHASES,
            phase_kinds=PHASE_KINDS,
            max_duration_s=10_800,
            entry_fee_santim=Santim(1000),
            started_at=START if started else None,
            deadline_at=self.deadline.get(drop_id, START + timedelta(minutes=5)) if started else None,
            paused_at=START + timedelta(minutes=2) if status == "PAUSED" else None,
            paused_total_ms=0,
            last_seq=seq,
            leader_user_id=ALICE if seq else None,
            closed_at=START + timedelta(minutes=5) if status in ("AWARDED", "NO_WINNER") else None,
            now=START + timedelta(minutes=1) if now is None else now,
        )

    async def snapshot(self, drop_id: uuid.UUID) -> PublicSnapshot | None:
        self.snapshot_reads += 1
        if self.fail_snapshots:
            raise ConnectionError("db down")
        if drop_id not in self.seq:
            return None
        seq, status = self.seq[drop_id], self.status[drop_id]  # read when the read starts, like a statement
        now = None if self._now_ms is None else from_ms(self._now_ms())
        read_at = self.counted_at if now is None else to_ms(now)
        count = self.count
        if self._gate is not None:
            await self._gate.wait()
            if self.fail_snapshots:  # failed while held (B30: the bound passing on a hung read)
                raise ConnectionError("db down")
        bids = [
            RecentBid(s, ALICE, f"Bidder_{s}", START + timedelta(seconds=s))
            for s in range(max(1, seq - 19), seq + 1)
        ]
        view = self.view(drop_id, seq, status, now)
        payload = build_snapshot(view, registered=count, bids=bids, identities={})
        leader = ALICE if seq else None
        return PublicSnapshot(drop_id, seq, payload, read_at, DEFAULT_LADDER_SANTIM, leader, view, count)

    async def you(
        self, drop_id: uuid.UUID, user_id: uuid.UUID, snap: PublicSnapshot
    ) -> dict[str, Any] | None:
        self.you_reads += 1
        if self.fail_you:
            raise ConnectionError("db down")
        player = user_id in self.registered_users or (drop_id, user_id) in self.registered_in
        return you(snap.seq, drop=drop_id) if player else None

    async def registered_count(self, drop_id: uuid.UUID) -> tuple[int, int]:
        self.count_reads += 1
        return self.count, self.counted_at

    async def live_sessions(self, pairs: Any) -> set[uuid.UUID]:
        wanted = set(pairs)
        async with self._session_permits:
            self.session_reads.append(wanted)
            live = self.live  # read when the read starts, like a statement
            gate = self._session_gate
            if gate is not None:
                await gate.wait()
            if self.fail_sessions:
                raise ConnectionError("db down")
        owned = {(s, u) for s, u in wanted if self.session_users.get(s, u) == u}
        return {s for s, _ in owned if live is None or s in live}

    async def sample_clock(self, clock: DbClock) -> None:
        return None

    async def probe(self) -> None:
        """B30's snapshot-path read: fails with `fail_probe`, waits while `hold_probe()` is on."""
        self.probe_reads += 1
        if self._probe_gate is not None:
            await self._probe_gate.wait()
        if self.fail_probe:
            raise ConnectionError("db down")

    def hold_probe(self) -> None:
        if self._probe_gate is None:
            self._probe_gate = asyncio.Event()

    def release_probe(self) -> None:
        if self._probe_gate is not None:
            self._probe_gate.set()
            self._probe_gate = None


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


def signed_in(user: uuid.UUID = ALICE, session: uuid.UUID | None = None) -> TicketClaims:
    return TicketClaims(user, session or (SESSION_A if user == ALICE else SESSION_B))


def new_user() -> TicketClaims:
    """A signed-in user of their own (a session each): registered nowhere unless the test says so."""
    return TicketClaims(uuid.uuid4(), uuid.uuid4())


class FakeHandle:
    def __init__(self, due_ms: float, callback: Callable[[], None]) -> None:
        self.due_ms = due_ms
        self.callback = callback
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


class FakeTime:
    """The hub's monotonic clock and timers, and the DB clock (`db0_ms` + the monotonic ms) the gateway's
    estimate and the fake source read. Nothing fires until `advance`."""

    def __init__(self, db0_ms: int = to_ms(START + timedelta(minutes=1))) -> None:
        self.mono = 0.0
        self.db0_ms = db0_ms
        self.timers: list[FakeHandle] = []

    def monotonic_ms(self) -> float:
        return self.mono

    def db_ms(self) -> int:
        return int(self.db0_ms + self.mono)

    def call_later(self, delay_s: float, callback: Callable[[], None]) -> FakeHandle:
        handle = FakeHandle(self.mono + delay_s * 1000, callback)
        self.timers.append(handle)
        return handle

    def pending(self) -> list[FakeHandle]:
        return [h for h in self.timers if not h.cancelled]

    async def advance(self, ms: float) -> None:
        """Move the clocks forward by `ms`, firing every timer due on the way, in order, each at its time."""
        target = self.mono + ms
        while True:
            due = [h for h in self.pending() if h.due_ms <= target]
            if not due:
                break
            first = min(due, key=lambda h: h.due_ms)
            self.timers.remove(first)
            self.mono = max(self.mono, first.due_ms)
            first.callback()
            await settle()
        self.mono = target
        await settle()

    def db_clock(self) -> DbClock:
        return DbClock(wall=lambda: float(self.db_ms()), mono=self.monotonic_ms)


__all__ = ["drop_channel", "user_channel"]

"""The players-only room (B21a, ADR-019 §3) with fakes: a `sub` gives a player the room, someone not in a LIVE
or PAUSED drop the lobby (`lobby`, then `lobby.tick` and lifecycle messages), someone not in a SCHEDULED drop
its lifecycle messages only (and a lobby once it starts), and anyone an ended drop's snapshot.

The hub runs on `FakeTime`: its monotonic clock, its timers and the DB clock (the gateway's estimate and the
fake source's reads) move only when a test advances them, so "at most one tick a second" and "a tick at the
next phase" are checked exactly, without sleeping (B13a). Every message a socket receives is validated against
the WS schema (the hub's validator), and each test checks none was invalid."""

from __future__ import annotations

import asyncio
import itertools
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import pytest

from app.modules.live.hub import Hub, Mode, drop_channel, user_channel
from app.modules.live.tickets import TicketClaims
from app.modules.live.validate import OutgoingValidator
from tests.unit.live.fakes import (
    DROP,
    START,
    Client,
    FakeFeed,
    FakeSource,
    FakeTime,
    bid,
    lifecycle,
    new_user,
    registered,
    settings,
    settle,
    you,
)

DROP_CH = drop_channel(DROP)
TICK_MS = 1000
HANDLE = "Bidder_"  # every fake bid's handle starts with it


class Rig:
    def __init__(self, **overrides: Any) -> None:
        self.time = FakeTime()
        self.feed = FakeFeed()
        self.source = FakeSource(now_ms=self.time.db_ms)
        self.validator = OutgoingValidator()
        self.hub = Hub(
            self.feed,
            self.source,
            settings(**overrides),
            clock=self.time.db_clock(),
            validator=self.validator,
            monotonic_ms=self.time.monotonic_ms,
            call_later=self.time.call_later,
            lobby_tick_ms=TICK_MS,
        )
        self.feed.start(self.hub)
        self.clients: list[Client] = []

    async def client(self, claims: TicketClaims | None = None, *, player: bool = False) -> Client:
        claims = claims or new_user()
        if player:
            self.source.registered_users.add(claims.user_id)
        c = Client(self.hub, claims, queue_max=10_000)
        assert await c.admit() is None
        self.clients.append(c)
        return c

    def commit_and_publish(self, payload: dict[str, Any]) -> None:
        if payload["type"] == "bid":
            self.source.seq[DROP] = max(self.source.seq[DROP], payload["seq"])
        self.feed.publish(DROP_CH, payload)


@pytest.fixture
async def rig() -> AsyncIterator[Rig]:
    r = Rig()
    yield r
    for c in r.clients:
        c.leave()
    await r.hub.aclose()
    assert r.validator.invalid == 0


def _no_room(c: Client) -> None:
    """What a lobby or waiting socket never gets: the room's messages, a bidder's handle or a mask (a `closed`
    names the winner: the drop is over, and its result is public)."""
    assert not {"snapshot", "bid", "registered", "you"} & set(c.transport.types()), c.transport.types()
    pairs = zip(c.transport.raw, c.transport.sent, strict=True)
    raw = "".join(text for text, m in pairs if m["type"] != "closed")
    assert HANDLE not in raw and "phoneMask" not in raw and "leader" not in raw


# ------------------------------------------------------------------ the room, for players
@pytest.mark.parametrize("status", ["SCHEDULED", "LIVE", "PAUSED", "AWARDED", "NO_WINNER", "CANCELLED"])
async def test_a_player_gets_the_room_at_every_status(rig: Rig, status: str) -> None:
    rig.source.status[DROP] = status
    c = await rig.client(player=True)
    await c.sub()
    assert c.transport.types() == ["snapshot", "you"]
    assert c.transport.sent[0]["isRegistered"] is True and c.transport.sent[0]["status"] == status
    assert rig.hub.modes(DROP) == {c.conn.id: Mode.ROOM}


# ------------------------------------------------------------------ an ended drop, for anyone
@pytest.mark.parametrize("status", ["AWARDED", "NO_WINNER", "CANCELLED", "POSTPONED"])
async def test_an_ended_drops_snapshot_goes_to_anyone(rig: Rig, status: str) -> None:
    rig.source.status[DROP] = status
    c = await rig.client()
    await c.sub()
    (snap,) = c.transport.sent
    assert (snap["type"], snap["status"], snap["isRegistered"]) == ("snapshot", status, False)


# ------------------------------------------------------------------ the lobby
async def test_lobby_is_the_cards_clock_only(rig: Rig) -> None:
    rig.source.seq[DROP] = 4
    c = await rig.client()
    await c.sub()
    (lobby,) = c.transport.sent
    assert {k: v for k, v in lobby.items() if k != "serverTime"} == {
        "type": "lobby",
        "dropId": str(DROP),
        "seq": 4,
        "status": "LIVE",
        "deadlineAt": "2026-11-22T17:05:00.000Z",
        "pausedAt": None,
        "phase": {"index": 0, "kind": "WARMUP", "resetS": 300},
        "nextPhaseAt": "2026-11-22T17:20:00.000Z",
        "registeredCount": 7,
        "bidCount": 4,
        "joinOpen": True,
    }
    assert rig.hub.modes(DROP) == {c.conn.id: Mode.LOBBY}
    _no_room(c)


async def test_lobby_gets_no_bids_no_you_no_registered(rig: Rig) -> None:
    outsider = await rig.client()
    await outsider.sub()
    for seq in (1, 2, 3):
        rig.commit_and_publish(bid(seq))
    rig.feed.publish(DROP_CH, registered(8))
    rig.feed.publish(user_channel(outsider.conn.user_id), you(3, drop=DROP))  # a producer bug: not theirs
    await rig.time.advance(TICK_MS)
    assert outsider.transport.types() == ["lobby", "lobby.tick"]
    assert outsider.transport.sent[-1]["bidCount"] == 3
    _no_room(outsider)


@pytest.mark.parametrize(
    ("kind", "status"),
    [("phase.soon", "LIVE"), ("paused", "PAUSED"), ("closed", "AWARDED"), ("cancelled", "CANCELLED")],
)
async def test_lobby_gets_lifecycle_messages(rig: Rig, kind: str, status: str) -> None:
    c = await rig.client()
    await c.sub()
    rig.source.status[DROP] = status
    rig.commit_and_publish(lifecycle(kind, 0))
    await settle()
    assert c.transport.types() == ["lobby", kind]
    _no_room(c)


async def test_a_pause_ticks_with_paused_at_and_join_closed(rig: Rig) -> None:
    c = await rig.client()
    await c.sub()
    rig.source.status[DROP] = "PAUSED"
    rig.commit_and_publish(lifecycle("paused", 0))
    await rig.time.advance(0)
    assert c.transport.types() == ["lobby", "paused", "lobby.tick"]
    tick = c.transport.sent[-1]
    assert (tick["status"], tick["pausedAt"]) == ("PAUSED", "2026-11-22T17:02:00.000Z")
    assert tick["joinOpen"] is False
    assert not rig.time.pending()  # PAUSED stands still: no clock timer


async def test_lobby_tick_at_most_once_per_interval(rig: Rig) -> None:
    c = await rig.client()
    await c.sub()
    for seq in range(1, 31):  # 30 bids over 3 s
        rig.commit_and_publish(bid(seq))
        await rig.time.advance(100)
    await rig.time.advance(TICK_MS)
    ticks = c.transport.of("lobby.tick")
    assert len(ticks) == 4  # at 0 (the first at once), 1 s, 2 s, 3 s
    assert ticks[-1]["bidCount"] == 30 and ticks[-1]["seq"] == 30
    at = [_ms(m["serverTime"]) for m in ticks]
    assert all(later - earlier >= TICK_MS for earlier, later in itertools.pairwise(at)), at


def _ms(iso: str) -> int:
    return int(datetime.fromisoformat(iso).timestamp() * 1000)


async def test_no_tick_without_a_change(rig: Rig) -> None:
    c = await rig.client()
    await c.sub()
    rig.commit_and_publish(lifecycle("phase.soon", 0))  # announces; changes nothing yet
    rig.feed.publish(DROP_CH, registered(7))  # the same count
    await rig.time.advance(2 * TICK_MS)
    assert c.transport.types() == ["lobby", "phase.soon"]


async def test_a_count_that_goes_back_still_reaches_a_newer_socket(rig: Rig) -> None:
    """'Only when changed' is per socket: one that synced at a higher count is sent the lower one again."""
    a = await rig.client()
    await a.sub()  # count 7
    rig.source.count = 8
    rig.feed.publish(DROP_CH, registered(8))
    await rig.time.advance(0)  # a tick: 8
    b = await rig.client()
    rig.source.count = 9
    rig.feed.publish(DROP_CH, registered(9))
    await b.sub()  # its lobby reads 9
    rig.source.count = 8
    rig.feed.publish(DROP_CH, registered(8))  # a leave
    await rig.time.advance(TICK_MS)
    assert [m["registeredCount"] for m in a.transport.sent] == [7, 8]  # 8 again would be no change
    assert [m["registeredCount"] for m in b.transport.sent] == [9, 8]


async def test_ticks_share_one_read_per_drop(rig: Rig) -> None:
    clients = [await rig.client() for _ in range(50)]
    for c in clients:
        await c.sub()
    reads = rig.source.snapshot_reads
    rig.commit_and_publish(bid(1))
    await rig.time.advance(TICK_MS)
    assert rig.source.snapshot_reads == reads + 1
    assert all(c.transport.types() == ["lobby", "lobby.tick"] for c in clients)
    assert len({c.transport.raw[-1] for c in clients}) == 1  # serialized once


async def test_a_phase_boundary_ticks_with_no_bid(rig: Rig) -> None:
    rig.source.deadline[DROP] = START + timedelta(minutes=25)
    c = await rig.client()
    await c.sub()  # 17:01, phase 0 until 17:20
    await rig.time.advance(19 * 60_000 - 1)
    assert c.transport.types() == ["lobby"]
    await rig.time.advance(2)
    assert c.transport.types() == ["lobby", "lobby.tick"]
    tick = c.transport.sent[-1]
    assert (tick["phase"], tick["nextPhaseAt"]) == (
        {"index": 1, "kind": "HEATING", "resetS": 180},  # B26b: the kind changes with the phase
        "2026-11-22T17:35:00.000Z",
    )


async def test_0_00_ticks_join_closed(rig: Rig) -> None:
    c = await rig.client()
    await c.sub()  # 17:01, 0:00 at 17:05
    await rig.time.advance(4 * 60_000 + 1)
    tick = c.transport.sent[-1]
    assert (tick["type"], tick["joinOpen"]) == ("lobby.tick", False)
    assert not rig.time.pending()  # nothing more on its own: `closed` follows
    rig.source.status[DROP] = "AWARDED"
    rig.commit_and_publish(lifecycle("closed", 0))
    await rig.time.advance(5 * TICK_MS)
    assert c.transport.types() == ["lobby", "lobby.tick", "closed"]  # no tick of an ended drop


async def test_the_last_lobby_socket_leaving_stops_its_reads(rig: Rig) -> None:
    c = await rig.client()
    await c.sub()
    assert rig.time.pending()  # the 0:00 timer
    rig.hub.unsub(c.conn, DROP)
    assert not rig.time.pending()
    reads = rig.source.snapshot_reads
    await rig.time.advance(10 * 60_000)
    assert rig.source.snapshot_reads == reads


async def test_a_tick_from_an_older_read_never_follows_a_newer_lobby(rig: Rig) -> None:
    """A tick's read began before a new socket's own (a bid arrived in between): whichever finishes first, the
    new socket gets only its lobby, and the old one the tick, then the next."""
    a = await rig.client()
    await a.sub()  # bidCount 0
    rig.source.hold()
    rig.commit_and_publish(bid(1))
    await rig.time.advance(0)  # a build: its read began (held) at seq 1
    await rig.time.advance(5)
    rig.commit_and_publish(bid(2))  # during the build's read
    late = await rig.client()
    task = asyncio.create_task(rig.hub.sub(late.conn, DROP))
    await settle()  # its own read began (held) at seq 2: the build's can't serve it
    rig.source.release()
    await task
    await settle()
    assert [m["bidCount"] for m in late.transport.sent] == [2]
    assert [m["bidCount"] for m in a.transport.sent] == [0, 1]
    await rig.time.advance(TICK_MS)  # the build was marked again during its read
    assert [m["bidCount"] for m in a.transport.sent] == [0, 1, 2]
    assert [m["bidCount"] for m in late.transport.sent] == [2]


# ------------------------------------------------------------------ before the start
async def test_waiting_gets_lifecycle_only(rig: Rig) -> None:
    rig.source.status[DROP] = "SCHEDULED"
    c = await rig.client()
    await c.sub()
    rig.feed.publish(DROP_CH, registered(9))
    rig.commit_and_publish(lifecycle("phase.soon", 0))
    await rig.time.advance(2 * TICK_MS)
    assert c.transport.types() == []  # nothing in answer, no count
    assert rig.hub.modes(DROP) == {c.conn.id: Mode.WAITING}
    rig.source.status[DROP] = "CANCELLED"
    rig.commit_and_publish(lifecycle("cancelled", 0))
    await settle()
    assert c.transport.types() == ["cancelled"]


async def test_postponed_reaches_a_waiting_socket(rig: Rig) -> None:
    rig.source.status[DROP] = "SCHEDULED"
    c = await rig.client()
    await c.sub()
    rig.commit_and_publish(lifecycle("postponed", 0))
    await settle()
    assert c.transport.types() == ["postponed"]


async def test_started_turns_waiting_into_lobby_with_one_read(rig: Rig) -> None:
    rig.source.status[DROP] = "SCHEDULED"
    clients = [await rig.client() for _ in range(20)]
    for c in clients:
        await c.sub()
    reads, member_reads = rig.source.snapshot_reads, rig.source.you_reads
    rig.source.status[DROP] = "LIVE"
    rig.commit_and_publish(lifecycle("started", 0))
    await settle()
    assert all(c.transport.types() == ["started", "lobby"] for c in clients)
    assert rig.source.snapshot_reads == reads + 1  # one read for the drop
    assert rig.source.you_reads == member_reads  # no member read per socket
    assert set(rig.hub.modes(DROP).values()) == {Mode.LOBBY}
    rig.commit_and_publish(bid(1))
    await rig.time.advance(TICK_MS)
    assert all(c.transport.types() == ["started", "lobby", "lobby.tick"] for c in clients)


async def test_started_in_the_buffer_turns_into_lobby(rig: Rig) -> None:
    """The start commits while a waiting socket's read (begun SCHEDULED) is in flight."""
    rig.source.status[DROP] = "SCHEDULED"
    c = await rig.client()
    rig.source.hold()
    task = asyncio.create_task(rig.hub.sub(c.conn, DROP))
    await settle()  # attached, its read began while SCHEDULED
    rig.source.status[DROP] = "LIVE"
    rig.commit_and_publish(lifecycle("started", 0))
    rig.source.release()
    await task
    await settle()
    assert c.transport.types() == ["started", "lobby"]
    assert c.transport.sent[-1]["status"] == "LIVE"


async def test_a_player_before_the_start_gets_the_room(rig: Rig) -> None:
    rig.source.status[DROP] = "SCHEDULED"
    c = await rig.client(player=True)
    await c.sub()
    rig.feed.publish(DROP_CH, registered(9))
    await settle()
    assert c.transport.types() == ["snapshot", "you", "registered"]


# ------------------------------------------------------------------ joining, resyncs
async def test_sub_again_after_joining_gives_the_room(rig: Rig) -> None:
    c = await rig.client()
    await c.sub()
    rig.source.registered_users.add(c.conn.user_id)  # the join committed
    rig.feed.publish(DROP_CH, registered(8))
    await settle()
    assert c.transport.types() == ["lobby"]  # a join doesn't move the socket by itself
    await c.sub()
    rig.commit_and_publish(bid(1))
    await rig.time.advance(TICK_MS)
    assert c.transport.types() == ["lobby", "snapshot", "you", "bid"]
    assert c.transport.of("snapshot")[0]["isRegistered"] is True
    assert rig.hub.modes(DROP) == {c.conn.id: Mode.ROOM}
    assert not rig.time.pending()  # no lobby socket left: no lobby timer


async def test_resync_keeps_each_answer_without_a_member_read(rig: Rig) -> None:
    """The feed comes back: the room reads its `you` again, a lobby and a waiting socket don't read who they
    are (a join `sub`s again). The drop started during the outage: the waiting socket gets its lobby."""
    rig.source.status[DROP] = "SCHEDULED"
    waiting = await rig.client()
    await waiting.sub()
    rig.source.status[DROP] = "LIVE"  # it starts; the outage below loses `started`
    await rig.time.advance(1_001)  # past the snapshot cache's age (no message moved the epoch)
    lobby, room = await rig.client(), await rig.client(player=True)
    await lobby.sub()
    await room.sub()
    member_reads = rig.source.you_reads
    rig.feed.go_down()
    rig.feed.come_back()
    await settle()
    assert rig.source.you_reads == member_reads + 1  # the room's `you` only
    assert lobby.transport.types() == ["lobby", "lobby"]
    assert room.transport.types() == ["snapshot", "you", "snapshot", "you"]
    assert waiting.transport.types() == ["lobby"]
    assert rig.hub.modes(DROP) == {
        waiting.conn.id: Mode.LOBBY,
        lobby.conn.id: Mode.LOBBY,
        room.conn.id: Mode.ROOM,
    }


async def test_a_lobby_socket_on_two_drops(rig: Rig) -> None:
    """Registered in one drop only: the hub asks about the drop it serves (one socket: a lobby and a room)."""
    other = uuid.UUID("0190f0a0-0000-7000-8000-000000000002")
    c = await rig.client()
    rig.source.registered_in.add((other, c.conn.user_id))
    await c.sub(DROP)
    await c.sub(other)
    assert c.transport.types() == ["lobby", "snapshot", "you"]
    assert c.transport.sent[0]["dropId"] == str(DROP) and c.transport.sent[1]["dropId"] == str(other)
    rig.commit_and_publish(bid(1))  # DROP's bid: not for this socket
    rig.feed.publish(drop_channel(other), bid(1, drop=other))
    await settle()
    assert [m["dropId"] for m in c.transport.of("bid")] == [str(other)]


# ------------------------------------------------------------------ review regressions (B21a)
async def test_a_non_players_buffer_never_reaches_the_room(rig: Rig) -> None:
    """Security review: bids, a count and the user's own `you` arrive while a non-player's read is held;
    the flush sends only what a lobby takes."""
    c = await rig.client()
    rig.source.hold()
    task = asyncio.create_task(rig.hub.sub(c.conn, DROP))
    await settle()
    for seq in (1, 2):
        rig.commit_and_publish(bid(seq))
    rig.feed.publish(DROP_CH, registered(9))
    rig.feed.publish(user_channel(c.conn.user_id), you(2, drop=DROP))
    rig.source.release()
    await task
    await rig.time.advance(TICK_MS)
    assert set(c.transport.types()) <= {"lobby", "lobby.tick"}
    _no_room(c)


async def test_no_recount_for_a_drop_of_outsiders(rig: Rig) -> None:
    """B21g (B21a concurrency m5): a `registered` costs no recount while every socket here on the drop is an
    outsider (none takes it); one still syncing (it may turn out a ROOM) or a ROOM one does."""
    outsider = await rig.client()
    await outsider.sub()
    rig.source.count = 8  # a join committed
    rig.feed.publish(DROP_CH, registered(8))
    await rig.time.advance(TICK_MS)
    assert rig.source.count_reads == 0
    late = await rig.client(player=True)
    rig.commit_and_publish(bid(1))  # the cached snapshot is older than this now: the next sub reads
    rig.source.hold()
    task = asyncio.create_task(rig.hub.sub(late.conn, DROP))
    await settle()
    assert rig.hub.modes(DROP)[late.conn.id] is None  # syncing, its read held
    rig.feed.publish(DROP_CH, registered(9))
    await settle()
    assert rig.source.count_reads == 1  # buffered for the syncing socket, which may turn out a ROOM
    rig.source.release()
    await task
    await rig.time.advance(TICK_MS)
    assert rig.hub.modes(DROP) == {outsider.conn.id: Mode.LOBBY, late.conn.id: Mode.ROOM}
    assert late.transport.of("snapshot")[0]["registeredCount"] == 8  # the skipped recount's count (NIT 2)
    rig.feed.publish(DROP_CH, registered(10))
    await settle()
    assert rig.source.count_reads == 2
    assert late.transport.of("registered")[-1]["registeredCount"] == rig.source.count
    _no_room(outsider)


async def test_a_bid_during_the_first_lobby_sync_ticks(rig: Rig) -> None:
    """The drop's first lobby socket on this process: a bid committed after its read began (nobody counted
    as a lobby yet to mark it) still reaches it within the interval."""
    c = await rig.client()
    rig.source.hold()
    task = asyncio.create_task(rig.hub.sub(c.conn, DROP))
    await settle()
    rig.commit_and_publish(bid(1))
    rig.source.release()
    await task
    await rig.time.advance(TICK_MS)
    assert [m["bidCount"] for m in c.transport.sent] == [0, 1]


async def test_a_bid_during_the_started_resync_ticks(rig: Rig) -> None:
    rig.source.status[DROP] = "SCHEDULED"
    c = await rig.client()
    await c.sub()
    rig.source.status[DROP] = "LIVE"
    rig.source.hold()
    rig.commit_and_publish(lifecycle("started", 0))
    await settle()  # the resync's read began (held) at seq 0
    rig.commit_and_publish(bid(1))
    rig.source.release()
    await settle()
    await rig.time.advance(TICK_MS)
    assert c.transport.types() == ["started", "lobby", "lobby.tick"]
    assert c.transport.sent[-1]["bidCount"] == 1


async def test_no_live_tick_after_closed(rig: Rig) -> None:
    """Concurrency review M1: a build whose read began before the close finishes after `closed` went out;
    it is dropped, and the next build sees the drop ended (no tick)."""
    c = await rig.client()
    await c.sub()
    rig.commit_and_publish(bid(1))
    rig.source.hold()
    await rig.time.advance(0)  # a build: its read held, begun LIVE
    rig.source.status[DROP] = "AWARDED"
    rig.commit_and_publish(lifecycle("closed", 1))
    await settle()
    rig.source.release()
    await rig.time.advance(5 * TICK_MS)
    assert c.transport.types() == ["lobby", "closed"]


async def test_a_pause_during_a_build_isnt_undone_by_it(rig: Rig) -> None:
    c = await rig.client()
    await c.sub()
    rig.commit_and_publish(bid(1))
    rig.source.hold()
    await rig.time.advance(0)  # a build, its read begun LIVE
    rig.source.status[DROP] = "PAUSED"
    rig.commit_and_publish(lifecycle("paused", 1))
    await settle()
    rig.source.release()
    await settle()  # the build ends, dropped: a pause arrived during its read
    await rig.time.advance(2 * TICK_MS)
    statuses = [m.get("status") for m in c.transport.sent if m["type"] in ("lobby", "lobby.tick")]
    assert statuses == ["LIVE", "PAUSED"]  # never a LIVE tick after `paused`


async def test_sub_again_during_a_feed_outage_after_joining_gives_the_room(rig: Rig) -> None:
    """Concurrency review m2: the resync after the outage reads who the user is, since they asked."""
    c = await rig.client()
    await c.sub()
    rig.feed.go_down()
    rig.source.registered_users.add(c.conn.user_id)  # the join committed
    await rig.hub.sub(c.conn, DROP)  # dropped while down, but remembered
    rig.feed.come_back()
    await settle()
    assert rig.hub.modes(DROP)[c.conn.id] is Mode.ROOM
    assert c.transport.types()[-2:] == ["snapshot", "you"]


async def test_sub_again_queued_before_started_gives_the_room(rig: Rig) -> None:
    rig.source.status[DROP] = "SCHEDULED"
    c = await rig.client()
    await c.sub()
    rig.source.registered_users.add(c.conn.user_id)  # joined before the start
    task = asyncio.ensure_future(rig.hub.sub(c.conn, DROP))  # queued, not run yet
    rig.source.status[DROP] = "LIVE"
    rig.commit_and_publish(lifecycle("started", 0))  # the resync is spawned after it
    await task
    await settle()
    assert rig.hub.modes(DROP)[c.conn.id] is Mode.ROOM


async def test_ticks_are_a_full_interval_apart_after_a_slow_read(rig: Rig) -> None:
    """Concurrency review m3: the interval runs from when a tick goes out, not from when its read began."""
    c = await rig.client()
    await c.sub()
    rig.source.hold()
    rig.commit_and_publish(bid(1))
    await rig.time.advance(0)  # a build begins, its read held
    await rig.time.advance(900)
    rig.commit_and_publish(bid(2))  # marked again during the read
    rig.source.release()
    await settle()  # the first tick, at 900
    await rig.time.advance(TICK_MS - 1)
    assert len(c.transport.of("lobby.tick")) == 1
    await rig.time.advance(1)
    assert [m["bidCount"] for m in c.transport.of("lobby.tick")] == [1, 2]


async def test_paused_right_after_started_reaches_the_new_lobby(rig: Rig) -> None:
    rig.source.status[DROP] = "SCHEDULED"
    c = await rig.client()
    await c.sub()
    rig.source.status[DROP] = "LIVE"
    rig.commit_and_publish(lifecycle("started", 0))
    rig.source.status[DROP] = "PAUSED"
    rig.commit_and_publish(lifecycle("paused", 0))  # before the resync ran
    await settle()
    assert c.transport.types() == ["started", "lobby", "paused"]
    assert c.transport.sent[1]["status"] == "PAUSED"


async def test_a_flushed_tick_is_stamped_when_it_goes_out(rig: Rig) -> None:
    """Contract review 7: a tick buffered during a socket's sync goes out with a `serverTime` no earlier
    than its `lobby`'s (a client drops lobby frames older than the one it holds)."""
    a = await rig.client()
    await a.sub()
    rig.source.hold()
    rig.commit_and_publish(bid(1))
    await rig.time.advance(0)  # a build, held: its read began at seq 1
    late = await rig.client()
    sub = asyncio.create_task(rig.hub.sub(late.conn, DROP))
    await settle()  # shares the held read
    await rig.time.advance(50)
    rig.commit_and_publish(bid(2))
    rig.source.release()
    await sub
    await rig.time.advance(TICK_MS)
    stamps = [_ms(m["serverTime"]) for m in late.transport.sent]
    assert stamps == sorted(stamps)
    assert late.transport.sent[-1]["bidCount"] == 2


async def test_an_ended_drops_outsider_takes_lifecycle_messages_only(rig: Rig) -> None:
    """Security review NIT 7: by design, not by lifecycle: an outsider of an ended drop takes no bid."""
    rig.source.status[DROP] = "AWARDED"
    c = await rig.client()
    await c.sub()
    assert rig.hub.modes(DROP) == {c.conn.id: Mode.ENDED}
    rig.commit_and_publish(bid(9))  # never happens after an end; a producer bug must not reach it
    rig.feed.publish(DROP_CH, registered(3))
    await settle()
    assert c.transport.types() == ["snapshot"]

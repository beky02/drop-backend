"""The live hub with fakes (B08 plan §3.2–§3.6): snapshots and the no-gap flush, fan-out and `you` routing,
coalescing timers, feed loss, caps and close codes. Every message a test socket receives is validated against
the WS schema by the hub's validator, and each test checks none was invalid."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest

from app.modules.live.hub import Hub, drop_channel, user_channel
from app.modules.live.messages import CLOSE_REPLACED, CLOSE_TICKET, CLOSE_TRY_AGAIN
from app.modules.live.validate import OutgoingValidator
from tests.unit.live.fakes import (
    ALICE,
    BOB,
    DROP,
    OTHER_DROP,
    SESSION_A,
    Client,
    FakeFeed,
    FakeSource,
    bid,
    lifecycle,
    registered,
    settings,
    settle,
    signed_in,
    spectator,
    you,
)

DROP_CH = drop_channel(DROP)


class Rig:
    def __init__(self, **overrides: Any) -> None:
        self.feed = FakeFeed()
        self.source = FakeSource()
        self.validator = OutgoingValidator()
        self.hub = Hub(self.feed, self.source, settings(**overrides), validator=self.validator)
        self.feed.start(self.hub)
        self.clients: list[Client] = []

    async def client(self, claims: Any = None, *, queue_max: int = 64) -> Client:
        c = Client(self.hub, claims or spectator(), queue_max=queue_max)
        assert await c.admit() is None
        self.clients.append(c)
        return c

    def commit_and_publish(self, payload: dict[str, Any], channel: str = DROP_CH) -> None:
        """A commit moves the drop's state, then the relay publishes it."""
        if payload["type"] == "bid":
            self.source.seq[DROP] = max(self.source.seq[DROP], payload["seq"])
        self.feed.publish(channel, payload)


@pytest.fixture
async def rig() -> AsyncIterator[Rig]:
    r = Rig()
    yield r
    for c in r.clients:
        c.leave()
    await r.hub.aclose()
    assert r.validator.invalid == 0


async def wait(seconds: float) -> None:
    await asyncio.sleep(seconds)
    await settle()


# ------------------------------------------------------------------ snapshot, then the stream
async def test_sub_sends_a_snapshot_then_the_stream(rig: Rig) -> None:
    c = await rig.client()
    await c.sub()
    (snap,) = c.transport.sent
    assert (snap["type"], snap["seq"], snap["isRegistered"], snap["status"]) == ("snapshot", 0, False, "LIVE")
    rig.commit_and_publish(bid(1))
    rig.commit_and_publish(lifecycle("paused", 1))
    await settle()
    assert c.transport.types() == ["snapshot", "bid", "paused"]
    assert all("serverTime" in m for m in c.transport.sent)


async def test_spectators_never_get_you(rig: Rig) -> None:
    rig.source.registered_users = {ALICE}
    anon = await rig.client()
    bob = await rig.client(signed_in(BOB))  # signed in, not registered: a spectator too (D2)
    alice = await rig.client(signed_in(ALICE))
    for c in (anon, bob, alice):
        await c.sub()
    rig.commit_and_publish(bid(1))
    rig.feed.publish(user_channel(ALICE), you(1))
    await settle()
    assert alice.transport.types() == ["snapshot", "you", "bid", "you"]
    assert anon.transport.types() == bob.transport.types() == ["snapshot", "bid"]
    assert anon.transport.of("snapshot")[0]["isRegistered"] is False
    assert bob.transport.of("snapshot")[0]["isRegistered"] is False
    assert alice.transport.of("snapshot")[0]["isRegistered"] is True
    assert user_channel(ALICE) in rig.feed.subscribed and user_channel(BOB) in rig.feed.subscribed
    assert not [ch for ch in rig.feed.subscribed if ch.startswith("user:") and ch.endswith("None")]


async def test_you_routing_and_order(rig: Rig) -> None:
    rig.source.registered_users = {ALICE, BOB}
    alice = await rig.client(signed_in(ALICE))
    bob = await rig.client(signed_in(BOB))
    await alice.sub()
    await bob.sub()
    rig.feed.publish(user_channel(ALICE), you(5, balance=5))
    rig.feed.publish(user_channel(ALICE), you(4, balance=4))  # older: two bids committed close together
    rig.feed.publish(user_channel(ALICE), you(5, drop=OTHER_DROP))  # a drop this socket doesn't follow
    await settle()
    assert [(m["seq"], m["balanceSantim"]) for m in alice.transport.of("you")] == [(0, 10_000), (5, 5)]
    assert [m["seq"] for m in bob.transport.of("you")] == [0]  # never Alice's


async def test_buffered_messages_the_snapshot_covers_are_dropped(rig: Rig) -> None:
    """§3.3 step 7, with the snapshot read held while messages arrive."""
    rig.source.registered_users = {ALICE}
    alice = await rig.client(signed_in(ALICE))
    rig.source.seq[DROP] = 3
    rig.source.counted_at = 1_000
    rig.source.hold()
    sub = asyncio.create_task(rig.hub.sub(alice.conn, DROP))
    await settle()  # attached (syncing), the read started at seq 3
    rig.feed.publish(DROP_CH, bid(3))  # in the snapshot
    rig.feed.publish(DROP_CH, lifecycle("paused", 2))  # before bid 3: the snapshot shows it
    rig.feed.publish(DROP_CH, lifecycle("resumed", 3))  # same seq: forwarded, applying it again is harmless
    rig.feed.publish(user_channel(ALICE), you(3, balance=3))  # the post-snapshot you is as new
    rig.feed.publish(user_channel(ALICE), you(4, balance=4))
    rig.source.count, rig.source.counted_at = 9, 500
    rig.feed.publish(DROP_CH, registered(8))  # counted before the read (500 < 1000): dropped
    await settle()
    rig.source.release()
    await sub
    await settle()
    assert alice.transport.types() == ["snapshot", "you", "resumed", "you"]
    assert [m["seq"] for m in alice.transport.of("you")] == [3, 4]
    rig.source.counted_at = 2_000
    await wait(0.08)  # the registered window ends: a fresh count goes out live
    rig.feed.publish(DROP_CH, registered(9))
    await wait(0.08)
    assert alice.transport.of("registered")[-1]["registeredCount"] == 9


async def test_snapshot_cache_is_never_older_than_the_socket(rig: Rig) -> None:
    a, b, c = await rig.client(), await rig.client(), await rig.client()
    await a.sub()
    assert rig.source.snapshot_reads == 1
    await b.sub()  # nothing arrived since: the cached snapshot
    assert rig.source.snapshot_reads == 1
    rig.commit_and_publish(bid(1))
    await settle()
    await c.sub()  # a message arrived after the cached read began: a new read
    assert rig.source.snapshot_reads == 2
    assert c.transport.of("snapshot")[0]["seq"] == 1


async def test_a_cached_snapshot_expires() -> None:
    """An opt-out of the phone mask sends no event: the cache's age bounds how long new sockets can still be
    served a snapshot read before it (plan D10)."""
    r = Rig(gateway_snapshot_cache_ms=50)
    a, b = await r.client(), await r.client()
    await a.sub()
    await b.sub()
    assert r.source.snapshot_reads == 1  # fresh: shared
    await asyncio.sleep(0.08)
    c = await r.client()
    await c.sub()
    assert r.source.snapshot_reads == 2  # too old: read again
    for x in r.clients:
        x.leave()
    await r.hub.aclose()


async def test_a_connect_storm_costs_one_read(rig: Rig) -> None:
    clients = [await rig.client() for _ in range(30)]
    rig.source.hold()
    subs = [asyncio.create_task(rig.hub.sub(c.conn, DROP)) for c in clients]
    await settle()
    rig.source.release()
    await asyncio.gather(*subs)
    await settle()
    assert rig.source.snapshot_reads == 1
    assert all(c.transport.types() == ["snapshot"] for c in clients)


async def test_resub_sends_a_fresh_snapshot(rig: Rig) -> None:
    c = await rig.client()
    await c.sub()
    rig.commit_and_publish(bid(1))
    await settle()
    await c.sub()
    assert c.transport.types() == ["snapshot", "bid", "snapshot"]
    assert c.transport.sent[-1]["seq"] == 1


async def test_unsub_stops_the_drop_and_channels_follow_sockets(rig: Rig) -> None:
    a = await rig.client(signed_in(ALICE))
    b = await rig.client()
    await a.sub()
    await b.sub()
    assert DROP_CH in rig.feed.subscribed and rig.hub.drop_watchers(DROP) == 2
    rig.hub.unsub(a.conn, DROP)
    await settle()
    rig.commit_and_publish(bid(1))
    await settle()
    assert a.transport.types() == ["snapshot"] and b.transport.types() == ["snapshot", "bid"]
    assert DROP_CH in rig.feed.subscribed
    b.leave()
    await settle()
    assert DROP_CH not in rig.feed.subscribed and rig.hub.drop_watchers(DROP) == 0
    assert user_channel(ALICE) in rig.feed.subscribed
    a.leave()
    await settle()
    assert user_channel(ALICE) not in rig.feed.subscribed
    rig.clients.clear()


async def test_sub_to_an_unknown_drop_gets_error_not_found(rig: Rig) -> None:
    import uuid

    c = await rig.client()
    missing = uuid.uuid4()
    await c.sub(missing)
    (err,) = c.transport.sent
    assert err == {
        "type": "error",
        "code": "NOT_FOUND",
        "dropId": str(missing),
        "serverTime": err["serverTime"],
    }
    assert drop_channel(missing) not in rig.feed.subscribed and missing not in c.conn.subs


async def test_too_many_subscriptions_error() -> None:
    r = Rig(gateway_max_subscriptions=1)
    c = await r.client()
    await c.sub(DROP)
    await c.sub(OTHER_DROP)
    assert c.transport.types() == ["snapshot", "error"]
    assert c.transport.sent[1]["code"] == "TOO_MANY_SUBSCRIPTIONS"
    await c.sub(DROP)  # a re-sub of a followed drop is not a new subscription
    assert c.transport.types() == ["snapshot", "error", "snapshot"]
    c.leave()
    await r.hub.aclose()


async def test_a_failed_snapshot_read_closes_1013(rig: Rig) -> None:
    rig.source.fail_snapshots = True
    c = await rig.client()
    await c.sub()
    await settle()
    assert c.transport.closed == CLOSE_TRY_AGAIN


# ------------------------------------------------------------------ fan-out and coalescing
async def test_lifecycle_flushes_a_held_bid_first(rig: Rig) -> None:
    c = await rig.client()
    await c.sub()
    rig.commit_and_publish(bid(1))
    rig.commit_and_publish(bid(2))  # held: within 30 ms of bid 1
    rig.commit_and_publish(lifecycle("closed", 2))
    await settle()
    assert c.transport.types() == ["snapshot", "bid", "bid", "closed"]
    assert [m["seq"] for m in c.transport.of("bid")] == [1, 2]


async def test_a_burst_is_coalesced(rig: Rig) -> None:
    c = await rig.client()
    await c.sub()
    for seq in range(1, 11):
        rig.commit_and_publish(bid(seq))
    await wait(0.06)
    bids = c.transport.of("bid")
    assert [m["seq"] for m in bids] == [1, 10]
    assert bids[1]["fromSeq"] == 2 and [r["seq"] for r in bids[1]["recentBids"]] == [6, 7, 8, 9, 10]


async def test_unknown_message_types_are_not_forwarded(rig: Rig) -> None:
    c = await rig.client()
    await c.sub()
    rig.feed.publish(DROP_CH, {"type": "drop.published", "dropId": str(DROP), "seq": 0})
    rig.feed.publish(DROP_CH, b"not json")
    rig.feed.publish(DROP_CH, {"type": "bid", "dropId": str(OTHER_DROP), "seq": 1})  # another drop's payload
    rig.feed.publish(DROP_CH, {"type": "paused", "dropId": str(DROP), "seq": "1"})  # seq not an integer
    rig.feed.publish(user_channel(ALICE), {"type": "bid", "dropId": str(DROP), "seq": 1})
    await settle()
    assert c.transport.types() == ["snapshot"]


async def test_registered_coalesced_with_a_fresh_count(rig: Rig) -> None:
    c = await rig.client()
    await c.sub()
    rig.source.count = 11
    rig.feed.publish(DROP_CH, registered(1))  # goes out at once, with the count read now
    rig.feed.publish(DROP_CH, registered(2))
    rig.feed.publish(DROP_CH, registered(3))  # held for the window
    await settle()
    assert [m["registeredCount"] for m in c.transport.of("registered")] == [11]
    rig.source.count = 12
    await wait(0.1)
    assert [m["registeredCount"] for m in c.transport.of("registered")] == [11, 12]


async def test_phone_mask_guard_in_the_fan_out(rig: Rig, caplog: pytest.LogCaptureFixture) -> None:
    c = await rig.client()
    await c.sub()
    rig.commit_and_publish(bid(1, mask="+251912345642"))  # a full number: a bug elsewhere must not leak it
    await settle()
    assert c.transport.of("bid")[0]["bid"]["phoneMask"] is None
    assert "912345642" not in "".join(c.transport.raw)


async def test_pong(rig: Rig) -> None:
    c = await rig.client()
    rig.hub.pong(c.conn, 1764608400123)
    await settle()
    (msg,) = c.transport.sent
    assert msg["type"] == "pong" and msg["t0"] == 1764608400123 and msg["serverTime"].endswith("Z")


# ------------------------------------------------------------------ feed loss (D12)
async def test_feed_loss_resyncs_within_the_grace(rig: Rig) -> None:
    rig.source.registered_users = {ALICE}
    c = await rig.client(signed_in(ALICE))
    await c.sub()
    rig.feed.go_down()
    rig.source.seq[DROP] = 4  # bids committed while the feed was down: lost by pub/sub
    rig.feed.publish(DROP_CH, bid(4))  # not delivered: down
    await wait(0.05)
    rig.feed.come_back()
    await settle()
    assert c.transport.types() == ["snapshot", "you", "snapshot", "you"]
    assert c.transport.sent[2]["seq"] == 4 and c.transport.closed is None
    rig.commit_and_publish(bid(5))
    await settle()
    assert c.transport.sent[-1]["seq"] == 5


async def test_feed_loss_past_the_grace_closes_1013(rig: Rig) -> None:
    c = await rig.client()
    await c.sub()
    rig.feed.go_down()
    newcomer = Client(rig.hub, spectator())
    assert await newcomer.admit() == CLOSE_TRY_AGAIN
    await wait(0.25)
    assert c.transport.closed == CLOSE_TRY_AGAIN
    assert not rig.hub.ready


# ------------------------------------------------------------------ admission, caps, sessions
async def test_admit_refuses_an_ended_session_and_a_full_process() -> None:
    r = Rig(gateway_max_sockets=1)
    r.source.live = set()
    dead = Client(r.hub, signed_in(ALICE))
    assert await dead.admit() == CLOSE_TICKET
    assert user_channel(ALICE) not in r.feed.subscribed
    first = await r.client()
    full = Client(r.hub, spectator())
    assert await full.admit() == CLOSE_TRY_AGAIN
    first.leave()
    await r.hub.aclose()


async def test_a_users_newest_socket_evicts_the_oldest() -> None:
    r = Rig(gateway_max_sockets_per_user=2)
    first, second = await r.client(signed_in(ALICE)), await r.client(signed_in(ALICE))
    third = await r.client(signed_in(ALICE))
    await settle()
    assert first.transport.closed == CLOSE_REPLACED
    assert second.transport.closed is None and third.transport.closed is None
    for c in r.clients:
        c.leave()
    await settle()
    assert user_channel(ALICE) not in r.feed.subscribed
    await r.hub.aclose()


async def test_recheck_closes_sockets_of_ended_sessions(rig: Rig) -> None:
    alice = await rig.client(signed_in(ALICE))
    anon = await rig.client()
    rig.source.live = {SESSION_A}
    assert await rig.hub.recheck_sessions() == 0
    rig.source.live = set()
    assert await rig.hub.recheck_sessions() == 1
    await settle()
    assert alice.transport.closed == CLOSE_TICKET and anon.transport.closed is None


async def test_a_slow_reader_is_closed_1013() -> None:
    r = Rig()
    c = await r.client(queue_max=8)
    await c.sub()
    c.transport.stall()
    for seq in range(1, 12):  # lifecycle messages are never coalesced
        r.feed.publish(DROP_CH, lifecycle("phase.soon", seq))
    await settle()
    assert c.conn.closing and c.conn.close_code == CLOSE_TRY_AGAIN
    c.leave()
    await r.hub.aclose()


# ------------------------------------------------------------------ B08 security review
async def test_unknown_drops_are_remembered_and_budgeted(rig: Rig) -> None:
    """A probe of unknown ids costs one read per id, then nothing; the 6th NOT_FOUND closes the socket."""
    import uuid

    c = await rig.client()
    missing = uuid.uuid4()
    await c.sub(missing)
    reads, subscribes = rig.source.snapshot_reads, rig.feed.subscribe_calls
    for _ in range(3):  # the same unknown id again: answered from memory, no SUBSCRIBE, no read
        await c.sub(missing)
    assert (rig.source.snapshot_reads, rig.feed.subscribe_calls) == (reads, subscribes)
    assert [m["code"] for m in c.transport.of("error")] == ["NOT_FOUND"] * 4
    await c.sub(uuid.uuid4())  # a 6th NOT_FOUND
    await c.sub(uuid.uuid4())
    await settle()
    assert c.conn.close_code == 1008 and len(c.transport.of("error")) == 5


async def test_a_burst_of_subs_cant_pass_the_cap() -> None:
    """The slot is taken before the first await, so concurrent `sub`s can't all pass the check."""
    import uuid

    r = Rig(gateway_max_subscriptions=2)
    extra = [uuid.uuid4() for _ in range(4)]
    for d in extra:
        r.source.seq[d], r.source.status[d] = 0, "LIVE"
    c = await r.client()
    await asyncio.gather(*(r.hub.sub(c.conn, d) for d in extra))
    await settle()
    assert len(c.conn.subs) == 2 and len(c.transport.of("snapshot")) == 2
    assert [m["code"] for m in c.transport.of("error")] == ["TOO_MANY_SUBSCRIPTIONS"] * 2
    c.leave()
    await r.hub.aclose()


async def test_a_duplicate_sub_in_flight_is_answered_once(rig: Rig) -> None:
    """Two `sub`s for one drop at once: the second sees the first still attaching and leaves it to answer."""
    c = await rig.client()
    await asyncio.gather(rig.hub.sub(c.conn, DROP), rig.hub.sub(c.conn, DROP))
    await settle()
    assert c.transport.types() == ["snapshot"] and rig.source.snapshot_reads == 1
    assert not c.conn.pending


def _accepting(hub: Hub) -> bool:
    return hub.accepting  # through a call: mypy would keep an asserted property value across awaits


async def test_readyz_says_no_near_the_socket_cap() -> None:
    r = Rig(gateway_max_sockets=20)
    for _ in range(18):
        await r.client()
    assert _accepting(r.hub)
    await r.client()  # 19 of 20 is 95 %
    assert not _accepting(r.hub) and r.hub.ready
    for c in r.clients:
        c.leave()
    await r.hub.aclose()

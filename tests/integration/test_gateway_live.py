"""The live gateway end to end (B08 criteria 2 and 4, and the spec scope): the real API in-process, the engine
with its outbox relay in-process, and the gateway on a real port, with `websockets` clients that validate
every frame against the WS schema (`tests/_gateway.py`). Bids go through `POST /drops/{id}/bids`, joins
through `POST /drops/{id}/registrations`, pauses and cancels through the two-admin commands, and starts,
gates, `phase.soon` and closes come from the engine, as in production. Every socket has a session (B21a): a
player (registered in the drop) gets the room, an outsider the lobby, or nothing before the start."""

from __future__ import annotations

import asyncio
import json
import random
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import to_ms
from app.core.hashchain import iso_ms
from app.modules.wallet.interface import get_balance
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import Bidder, live_drop, make_bidders, post_bid
from tests._db import DbUrls, set_test_flags
from tests._drops import insert_drop, insert_product, legacy_gate_postpone
from tests._engine import EngineRig, running_engine, wait_until
from tests._gateway import GatewayRig, LiveClient, running_gateway, user_claims, viewers
from tests._keys import KeySet
from tests.unit.live.fakes import you as you_payload

pytestmark = pytest.mark.slow
MASK = re.compile(r"^\+251 [79]•• ••• •[0-9]{2}$")
LIFECYCLE = {"started", "phase.soon", "paused", "resumed", "closed", "cancelled", "postponed"}


@dataclass
class Stack:
    api: ApiRig
    gw: GatewayRig
    engine: EngineRig
    urls: DbUrls
    redis_url: str

    @property
    def db(self) -> AsyncEngine:
        return self.api.engine

    async def bidders(self, drop: uuid.UUID | None, n: int, **kwargs: Any) -> list[Bidder]:
        return await make_bidders(self.db, self.api.jwt_keys, self.api.settings, drop, n, **kwargs)

    async def client_for(self, bidder: Bidder) -> LiveClient:
        return await self.gw.client(await user_claims(self.db, bidder.user_id))

    async def bid(self, bidder: Bidder, drop: uuid.UUID, number: int) -> dict[str, Any]:
        resp = await post_bid(self.api.client, bidder, drop, number)
        assert resp.status_code == 201, resp.text
        body: dict[str, Any] = resp.json()
        return body

    async def one(self, sql: str, **params: Any) -> Any:
        async with self.db.connect() as conn:
            return (await conn.execute(text(sql), params)).one()

    async def status(self, drop: uuid.UUID) -> str:
        return str((await self.one("SELECT status FROM drops WHERE id = :d", d=drop)).status)

    async def outbox(self, drop: uuid.UUID, kind: str) -> list[dict[str, Any]]:
        async with self.db.connect() as conn:
            rows = await conn.execute(
                text("SELECT payload FROM outbox WHERE topic = :t ORDER BY id"), {"t": f"drop.{drop}"}
            )
            payloads = [r.payload if isinstance(r.payload, dict) else json.loads(r.payload) for r in rows]
        return [p for p in payloads if p["type"] == kind]


@pytest.fixture
async def stack(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> AsyncIterator[Stack]:
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    api, lifespan = await start_api(
        app_engine,
        telebirr_keys,
        clean_db,
        redis_url,
        rate_limit_bid_interval_ms=1,
        rate_limit_bid_user_count=10_000,
        rate_limit_registrations_count=1_000,
    )
    try:
        async with running_engine(clean_db, redis_url) as engine, running_gateway(clean_db, redis_url) as gw:
            yield Stack(api, gw, engine, clean_db, redis_url)
    finally:
        await stop_api(api, lifespan)


def _public(client: LiveClient) -> list[dict[str, Any]]:
    """The public messages after the snapshot, without `serverTime` (it differs per send)."""
    return [
        {k: v for k, v in m.items() if k != "serverTime"}
        for m in client.messages
        if m["type"] not in ("snapshot", "you")
    ]


async def _settle(seconds: float = 0.4) -> None:
    await asyncio.sleep(seconds)  # past a coalescing window (200 ms) and the relay's idle poll


# ------------------------------------------------------------- B21a: the room for players, or the lobby
async def test_outsider_gets_the_lobby(stack: Stack) -> None:
    """A signed-in user not in a LIVE drop: `lobby`, then `lobby.tick` and lifecycle messages, never a bid,
    `registered`, `you`, a snapshot, a handle or a mask, while the players' room goes on as before."""
    drop = await live_drop(stack.db)
    a, b = await stack.bidders(drop, 2, show_masked_phone=True)
    (out,) = await stack.bidders(None, 1, prefix="Outsider")
    outsider = await stack.client_for(out)
    alice, bob = await stack.client_for(a), await stack.client_for(b)
    lobby = await outsider.sub(drop)
    assert (lobby["type"], lobby["status"], lobby["joinOpen"], lobby["bidCount"]) == (
        "lobby",
        "LIVE",
        True,
        0,
    )
    for c in (alice, bob):
        await c.sub(drop)
    for bidder, number in [(a, 1), (b, 1), (a, 2)]:  # Bob outbids Alice, then Alice outbids Bob
        await stack.bid(bidder, drop, number)
        await _settle(0.25)
    await outsider.wait_for(lambda m: m["type"] == "lobby.tick" and m["bidCount"] == 3, within=10)
    await stack.api.two_admins(drop, "pause", reason="Network trouble")
    await outsider.wait_for(lambda m: m["type"] == "lobby.tick" and m["status"] == "PAUSED", within=10)
    await stack.api.two_admins(drop, "resume")
    for c in (outsider, alice, bob):
        await c.wait_for(lambda m: m["type"] == "resumed")
    await _settle(1.2)
    types = outsider.types()
    assert types[0] == "lobby" and {"paused", "resumed", "lobby.tick"} <= set(types)
    assert not {"snapshot", "bid", "registered", "you"} & set(types), types
    ticks = outsider.of("lobby.tick")
    paused = next(m for m in ticks if m["status"] == "PAUSED")
    assert paused["pausedAt"] is not None and paused["joinOpen"] is False
    assert (ticks[-1]["status"], ticks[-1]["joinOpen"], ticks[-1]["bidCount"]) == ("LIVE", True, 3)
    raw = "".join(outsider.raw)
    assert a.handle not in raw and b.handle not in raw and "•" not in raw  # no handle, no mask
    assert [m["type"] for m in _public(alice)] == ["bid", "bid", "bid", "paused", "resumed"]
    assert _public(alice) == _public(bob)
    assert alice.of("snapshot")[0]["isRegistered"] is bob.of("snapshot")[0]["isRegistered"] is True
    assert [m["seq"] for m in alice.of("you")][:2] == [0, 1] and alice.of("you")[-1]["seq"] == 3
    assert {m["seq"] for m in bob.of("you")} >= {0, 2, 3}  # its bid, and the outbid notice after Alice's
    channels = {c.decode() for c in await stack.gw.redis.pubsub_channels("user:*")}
    assert channels == {f"user:{u.user_id}" for u in (a, b, out)}  # every socket is signed in
    assert f"drop:{drop}" in {c.decode() for c in await stack.gw.redis.pubsub_channels("drop:*")}


async def test_outsider_before_the_start(stack: Stack) -> None:
    """A SCHEDULED drop the user isn't in: nothing on `sub`, no `registered` as people join, then `started`
    and a `lobby` once the engine starts it."""
    drop = await _scheduled(stack, start_in=timedelta(seconds=3))
    (joiner,) = await stack.bidders(None, 1, prefix="Joiner")
    outsider = await stack.gw.outsider()
    await outsider.send_sub(drop)
    resp = await stack.api.client.post(f"/v1/drops/{drop}/registrations", headers=joiner.headers())
    assert resp.status_code == 201, resp.text
    lobby = await outsider.wait_for(lambda m: m["type"] == "lobby", within=15)
    assert outsider.types() == ["started", "lobby"]
    assert (lobby["status"], lobby["registeredCount"], lobby["joinOpen"]) == ("LIVE", 1, True)


async def test_join_then_sub_again_gives_the_room(stack: Stack) -> None:
    drop = await live_drop(stack.db)
    (a,) = await stack.bidders(drop, 1)
    (late,) = await stack.bidders(None, 1, prefix="Late")
    c = await stack.client_for(late)
    assert (await c.sub(drop))["type"] == "lobby"
    resp = await stack.api.client.post(f"/v1/drops/{drop}/registrations", headers=late.headers())
    assert resp.status_code == 201, resp.text
    snap = await c.sub(drop)
    assert (snap["type"], snap["isRegistered"]) == ("snapshot", True)
    mine = await c.wait_for(lambda m: m["type"] == "you")
    assert (mine["isRegistered"], mine["bidsUsed"], mine["nextBidNumber"]) == (True, 0, 1)
    await stack.bid(a, drop, 1)
    await c.wait_for(lambda m: m["type"] == "bid" and m["seq"] == 1)


async def test_you_goes_only_to_its_owner(stack: Stack) -> None:
    drop = await live_drop(stack.db)
    (a,) = await stack.bidders(drop, 1, balance_santim=50_000)
    (b,) = await stack.bidders(drop, 1, balance_santim=40_000, prefix="Other")
    alice, bob = await stack.client_for(a), await stack.client_for(b)
    await alice.sub(drop)
    await bob.sub(drop)
    await stack.bid(a, drop, 1)
    await alice.wait_for(lambda m: m["type"] == "you" and m["seq"] == 1)
    await stack.bid(b, drop, 1)
    await bob.wait_for(lambda m: m["type"] == "you" and m["seq"] == 2)
    await alice.wait_for(lambda m: m["type"] == "you" and m["seq"] == 2)  # outbid
    for client, bidder in ((alice, a), (bob, b)):
        async with stack.db.connect() as conn:
            balance = int(await get_balance(conn, bidder.user_id))
        mine = await stack.api.client.get(
            f"/v1/drops/{drop}/me", headers={"Authorization": f"Bearer {bidder.token}"}
        )
        last = client.of("you")[-1]
        state = mine.json()
        assert (last["bidsUsed"], last["spentSantim"], last["nextFeeSantim"], last["isLeader"]) == (
            state["bidsUsed"],
            state["spentSantim"],
            state["nextFeeSantim"],
            state["isLeader"],
        )
        assert last["balanceSantim"] == balance
    assert {m["balanceSantim"] for m in alice.of("you")} <= {50_000, 50_000 - 200}  # never Bob's
    assert {m["balanceSantim"] for m in bob.of("you")} <= {40_000, 40_000 - 200}
    assert alice.of("you")[-1]["isLeader"] is False and bob.of("you")[-1]["isLeader"] is True


async def test_older_you_is_not_forwarded(stack: Stack) -> None:
    drop = await live_drop(stack.db)
    (a,) = await stack.bidders(drop, 1)
    alice = await stack.client_for(a)
    await alice.sub(drop)
    channel = f"user:{a.user_id}"
    await stack.gw.redis.publish(channel, json.dumps(you_payload(5, drop=drop, balance=5)))
    await stack.gw.redis.publish(channel, json.dumps(you_payload(4, drop=drop, balance=4)))  # out of order
    await stack.gw.redis.publish(
        channel, json.dumps(you_payload(6, drop=uuid.uuid4(), balance=6))
    )  # not followed
    await alice.wait_for(lambda m: m["type"] == "you" and m["seq"] == 5)
    await _settle()
    assert [(m["seq"], m["balanceSantim"]) for m in alice.of("you")][1:] == [(5, 5)]


# ------------------------------------------------------------------ criterion 4: masks
async def _msisdn(stack: Stack, user: uuid.UUID) -> str:
    return str((await stack.one("SELECT msisdn FROM users WHERE id = :u", u=user)).msisdn)


async def _opt(stack: Stack, bidder: Bidder, show: bool) -> None:
    resp = await stack.api.client.patch(
        "/v1/me/preferences", json={"showMaskedPhone": show}, headers=bidder.headers()
    )
    assert resp.status_code == 200, resp.text


async def test_opted_out_bidder_has_phone_mask_null(stack: Stack) -> None:
    drop = await live_drop(stack.db)
    a, b = await stack.bidders(drop, 2)  # both opted out (the default)
    await _opt(stack, b, True)
    b_mask = f"+251 9•• ••• •{(await _msisdn(stack, b.user_id))[-2:]}"
    watcher = await stack.gw.player(drop)
    await watcher.sub(drop)
    for bidder, number in [(a, 1), (b, 1), (a, 2)]:
        await stack.bid(bidder, drop, number)
        await _settle(0.25)
    extra = await stack.bidders(drop, 4, prefix="Burst")  # a burst: coalesced, rows in recentBids
    for bidder in extra:
        await stack.bid(bidder, drop, 1)
    await stack.bid(a, drop, 3)
    await watcher.wait_for(lambda m: m["type"] == "bid" and m["seq"] == 8)
    rows = [m["bid"] for m in watcher.of("bid")] + [
        r for m in watcher.of("bid") for r in m.get("recentBids", [])
    ]
    assert any("fromSeq" in m for m in watcher.of("bid")), "the burst should have been coalesced"
    for row in rows:
        if row["handle"] == b.handle:
            assert row["phoneMask"] == b_mask and MASK.match(row["phoneMask"])
        else:
            assert row["phoneMask"] is None, row
    late = await stack.gw.player(drop)
    snap = await late.sub(drop)
    assert {r["handle"]: r["phoneMask"] for r in snap["recentBids"]}[b.handle] == b_mask
    assert all(r["phoneMask"] is None for r in snap["recentBids"] if r["handle"] != b.handle)
    assert (snap["leaderHandle"], snap["leaderPhoneMask"]) == (a.handle, None)  # Alice leads, opted out
    # opting out hides Bob's earlier bids from new snapshots too (D10), within the snapshot cache's age
    await _opt(stack, b, False)
    await asyncio.sleep(stack.gw.settings.gateway_snapshot_cache_ms / 1000 + 0.1)
    again = await (await stack.gw.player(drop)).sub(drop)
    assert all(r["phoneMask"] is None for r in again["recentBids"])
    for msisdn in [await _msisdn(stack, u.user_id) for u in (a, b, *extra)]:
        national = msisdn[-9:]  # 9XXXXXXXX
        for c in stack.gw.clients:
            raw = "".join(c.raw)
            assert national not in raw and msisdn not in raw  # no number, in any form, in any frame


# ------------------------------------------------------------------ snapshots by status
async def _scheduled(
    stack: Stack, *, start_in: timedelta, min_registrations: int = 0, fee: int = 0
) -> uuid.UUID:
    async with stack.db.begin() as conn:
        product = await insert_product(conn)
        drop, _ = await insert_drop(
            conn, product, start_in=start_in, min_registrations=min_registrations, entry_fee_santim=fee
        )
    return drop


@pytest.mark.parametrize(
    "status", ["SCHEDULED", "LIVE", "PAUSED", "AWARDED", "NO_WINNER", "CANCELLED", "POSTPONED"]
)
async def test_snapshot_by_status(stack: Stack, status: str) -> None:
    if status == "SCHEDULED":
        drop = await _scheduled(stack, start_in=timedelta(hours=2), fee=1000)
        await stack.bidders(drop, 3, entry_fee_santim=1000)
    elif status == "POSTPONED":  # B25a: an old row the funding gate left (D6); nothing produces it now
        drop = await _scheduled(stack, start_in=timedelta(hours=2), min_registrations=2, fee=1000)
        await stack.bidders(drop, 1, entry_fee_santim=1000)
        async with stack.db.begin() as conn:
            assert await legacy_gate_postpone(conn, drop, events=False) == 1000
    elif status in ("AWARDED", "NO_WINNER"):
        drop = await live_drop(stack.db, phases=((0, 2),), deadline_in=timedelta(seconds=2))
        if status == "AWARDED":
            (a,) = await stack.bidders(drop, 1)
            await stack.bid(a, drop, 1)
    else:
        drop = await live_drop(stack.db)
        a, b = await stack.bidders(drop, 2)
        await stack.bid(a, drop, 1)
        await stack.bid(b, drop, 1)
        if status == "PAUSED":
            await stack.api.two_admins(drop, "pause")
        elif status == "CANCELLED":
            await stack.api.two_admins(drop, "cancel")

    async def reached() -> bool:
        return await stack.status(drop) == status

    await wait_until(reached, within=15, what=f"{status}")
    ended = status in ("AWARDED", "NO_WINNER", "CANCELLED", "POSTPONED")
    viewer = await (stack.gw.outsider() if ended else stack.gw.player(drop))  # an ended drop: anyone
    snap = await viewer.sub(drop)
    assert (snap["type"], snap["isRegistered"]) == ("snapshot", not ended)
    row = await stack.one(
        "SELECT status, last_seq, started_at, deadline_at, paused_at, closed_at, paused_total_ms FROM drops "
        "WHERE id = :d",
        d=drop,
    )
    detail = (await stack.api.client.get(f"/v1/drops/{drop}")).json()
    assert (snap["status"], snap["seq"], snap["bidCount"]) == (status, row.last_seq, row.last_seq)
    assert snap["registeredCount"] == detail["registeredCount"]
    clock = [snap[k] for k in ("deadlineAt", "phaseIndex", "resetS", "nextPhaseAt")]
    if status in ("SCHEDULED", "POSTPONED", "CANCELLED"):
        assert clock == [None] * 4 and snap["pausedAt"] is None
    elif status == "LIVE":
        assert clock == [iso_ms(row.deadline_at), 0, 300, iso_ms(row.started_at + timedelta(minutes=20))]
    elif status == "PAUSED":
        assert snap["pausedAt"] == iso_ms(row.paused_at)
        assert clock == [iso_ms(row.deadline_at), 0, 300, iso_ms(row.started_at + timedelta(minutes=20))]
    else:
        assert clock == [iso_ms(row.closed_at), 0, 2, None]
    if status == "SCHEDULED":
        assert snap["registeredCount"] == 4 and snap["entryFeeSantim"] == 1000  # with the viewer
    if status == "POSTPONED":
        assert snap["registeredCount"] == 0  # refunded
    if status == "CANCELLED":
        assert snap["leaderHandle"] is None and [r["seq"] for r in snap["recentBids"]] == [1, 2]
    if status in ("LIVE", "PAUSED"):
        assert snap["leaderHandle"] == b.handle and [r["seq"] for r in snap["recentBids"]] == [1, 2]
    if status == "AWARDED":
        assert snap["leaderHandle"] == a.handle
    if status == "NO_WINNER":
        assert snap["leaderHandle"] is None and snap["recentBids"] == []
    if ended:
        return
    outsider = await stack.gw.outsider()  # B21a: someone not in the drop
    if status == "SCHEDULED":
        await outsider.send_sub(drop)
        await _settle()
        assert outsider.messages == []  # lifecycle messages only: nothing in answer
        return
    lobby = await outsider.sub(drop)
    assert {k: v for k, v in lobby.items() if k != "serverTime"} == {
        "type": "lobby",
        "dropId": str(drop),
        "seq": row.last_seq,
        "status": status,
        "deadlineAt": iso_ms(row.deadline_at),
        "pausedAt": None if row.paused_at is None else iso_ms(row.paused_at),
        "phase": {"index": 0, "kind": "WARMUP", "resetS": 300},  # B26b: 4 phases stored without kinds
        "nextPhaseAt": iso_ms(row.started_at + timedelta(minutes=20)),
        "registeredCount": detail["registeredCount"],
        "bidCount": row.last_seq,
        "joinOpen": status == "LIVE",
    }


async def test_sub_to_unknown_or_draft_drop_gets_error_not_found(stack: Stack) -> None:
    async with stack.db.begin() as conn:
        draft, _ = await insert_drop(conn, await insert_product(conn), status="DRAFT")
    c = await stack.gw.outsider()
    for drop in (uuid.uuid4(), draft):
        err = await c.sub(drop)
        assert (err["type"], err["code"], err["dropId"]) == ("error", "NOT_FOUND", str(drop))
    assert not await stack.gw.redis.pubsub_channels("drop:*")  # nothing left subscribed


async def test_resub_sends_a_fresh_snapshot_and_unsub_stops(stack: Stack) -> None:
    drop = await live_drop(stack.db)
    (a,) = await stack.bidders(drop, 1)
    c, other = await stack.gw.player(drop), await stack.gw.player(drop)
    await c.sub(drop)
    await other.sub(drop)
    await stack.bid(a, drop, 1)
    await c.wait_for(lambda m: m["type"] == "bid")
    again = await c.sub(drop)
    assert again["seq"] == 1 and len(c.of("snapshot")) == 2
    await c.send({"type": "unsub", "dropId": str(drop)})
    await _settle(0.1)
    (b,) = await stack.bidders(drop, 1, prefix="Late")
    await stack.bid(b, drop, 1)
    await other.wait_for(lambda m: m["type"] == "bid" and m["seq"] == 2)
    await _settle()
    assert [m["seq"] for m in c.of("bid")] == [1]


async def test_too_many_subscriptions_error(stack: Stack) -> None:
    drops = [await live_drop(stack.db) for _ in range(2)]
    async with running_gateway(stack.urls, stack.redis_url, gateway_max_subscriptions=1) as gw:
        c = await gw.player(drops[0])
        assert (await c.sub(drops[0]))["type"] == "snapshot"
        err = await c.sub(drops[1])
        assert (err["type"], err["code"]) == ("error", "TOO_MANY_SUBSCRIPTIONS")


async def test_ping_pong_server_time_tracks_the_db_clock(stack: Stack) -> None:
    c = await stack.gw.outsider()
    await asyncio.sleep(0.2)  # the first clock sample is taken at startup
    for _ in range(5):
        before = to_ms(await stack.api.db_now())
        await c.send({"type": "ping", "t0": 1})
        pong = await c.wait_for(lambda m: m["type"] == "pong", since=len(c.messages))
        after = to_ms(await stack.api.db_now())
        server = to_ms(datetime.fromisoformat(pong["serverTime"]))
        assert before - 50 <= server <= after + 50, (before, server, after)


# ------------------------------------------------------------------ the stream: lifecycle, channels, bursts
@pytest.mark.parametrize(
    "kind", ["started", "phase.soon", "paused_resumed", "closed", "cancelled", "postponed"]
)
async def test_lifecycle_messages_forwarded(stack: Stack, kind: str) -> None:
    """Each from the real engine or two-admin command: the outbox payload plus `serverTime`, never deduped."""
    if kind == "started":
        drop = await _scheduled(stack, start_in=timedelta(seconds=3))
    elif kind == "postponed":  # B25a: an admin's postpone (no funding gate)
        drop = await _scheduled(stack, start_in=timedelta(hours=2))
    elif kind == "phase.soon":  # live 18:57: heating at 20:00, announced 60 s ahead, 3 s from now
        drop = await live_drop(stack.db, started_ago=timedelta(seconds=1137))
    elif kind == "closed":
        drop = await live_drop(stack.db, phases=((0, 3),), deadline_in=timedelta(seconds=3))
    else:
        drop = await live_drop(stack.db)
    c = await stack.gw.player(drop)
    await c.sub(drop)
    if kind == "paused_resumed":
        await stack.api.two_admins(drop, "pause", reason="Network trouble")
        await stack.api.two_admins(drop, "resume")
        await stack.api.two_admins(drop, "pause", reason="Network trouble again")
        expected = ["paused", "resumed", "paused"]
    elif kind == "cancelled":
        await stack.api.two_admins(drop, "cancel", reason="Supplier problem")
        expected = ["cancelled"]
    elif kind == "postponed":
        start = (await stack.one("SELECT start_at FROM drops WHERE id = :d", d=drop)).start_at
        await stack.api.two_admin_postpone(drop, start + timedelta(days=1))
        expected = ["postponed"]
    else:
        expected = [kind]

    def lifecycle_seen(_: dict[str, Any]) -> bool:
        return sum(1 for m in c.messages if m["type"] in LIFECYCLE) >= len(expected)

    await c.wait_for(lifecycle_seen, within=15)
    await _settle()
    got = [m for m in c.messages if m["type"] in LIFECYCLE]
    assert [m["type"] for m in got] == expected
    stored = [p for t in dict.fromkeys(expected) for p in await stack.outbox(drop, t)]
    assert sorted(({k: v for k, v in m.items() if k != "serverTime"} for m in got), key=json.dumps) == sorted(
        stored, key=json.dumps
    )
    if kind == "paused_resumed":
        assert got[0]["seq"] == got[2]["seq"] == 0  # same seq, both forwarded (never deduped on seq)


async def test_channels_follow_sockets(stack: Stack) -> None:
    drop = await live_drop(stack.db)
    a, b = await stack.gw.player(drop), await stack.gw.player(drop)
    await a.sub(drop)
    await b.sub(drop)

    async def channels() -> set[str]:
        return {c.decode() for c in await stack.gw.redis.pubsub_channels("drop:*")}

    assert f"drop:{drop}" in await channels()
    await a.close()
    await _settle(0.1)
    assert f"drop:{drop}" in await channels()
    await b.send({"type": "unsub", "dropId": str(drop)})

    async def gone() -> bool:
        return f"drop:{drop}" not in await channels()

    await wait_until(gone, within=5, what="the drop channel to be dropped")


def _replay(messages: list[dict[str, Any]], drop: uuid.UUID) -> dict[str, Any]:
    """A client applying the contract's rules to one drop: dedupe bids on seq, a gap is fromSeq > last + 1."""
    state: dict[str, Any] = {}
    for m in messages:
        if m.get("dropId") != str(drop):
            continue
        if m["type"] == "snapshot":
            state = {"seq": m["seq"], "deadline": m["deadlineAt"], "leader": m["leaderHandle"]}
        elif m["type"] == "bid":
            assert state, "a bid before the snapshot"
            if m["seq"] <= state["seq"]:
                continue
            assert m.get("fromSeq", m["seq"]) <= state["seq"] + 1, (
                "gap",
                state["seq"],
                m.get("fromSeq"),
                m["seq"],
            )
            state = {"seq": m["seq"], "deadline": m["deadlineAt"], "leader": m["leaderHandle"]}
    return state


async def test_subscribing_during_a_burst_never_leaves_a_gap(stack: Stack) -> None:
    drop = await live_drop(stack.db)
    bidders = await stack.bidders(drop, 40)
    players = await viewers(stack.db, stack.gw.settings, drop, 20)  # B21a: the watchers are players
    clients: list[LiveClient] = []

    async def bids() -> None:
        for round_ in range(2):
            for bidder in bidders:
                await stack.bid(bidder, drop, round_ + 1)
                await asyncio.sleep(random.uniform(0, 0.03))  # noqa: S311 (test jitter, not security)

    async def watchers() -> None:
        for claims in players:
            await asyncio.sleep(random.uniform(0, 0.08))  # noqa: S311 (test jitter, not security)
            c = await stack.gw.client(claims)
            clients.append(c)
            await c.send({"type": "sub", "dropId": str(drop)})

    await asyncio.gather(bids(), watchers())
    row = await stack.one("SELECT last_seq, deadline_at, leader_user_id FROM drops WHERE id = :d", d=drop)
    leader = next(b.handle for b in bidders if b.user_id == row.leader_user_id)

    async def caught_up() -> bool:
        return all(_replay(c.messages, drop).get("seq") == row.last_seq for c in clients)

    await wait_until(caught_up, within=10, what="every client to reach the last bid")
    for c in clients:
        assert _replay(c.messages, drop) == {
            "seq": row.last_seq,
            "deadline": iso_ms(row.deadline_at),
            "leader": leader,
        }


async def test_burst_is_coalesced(stack: Stack) -> None:
    drop = await live_drop(stack.db)
    bidders = await stack.bidders(drop, 60)
    c = await stack.gw.player(drop)
    await c.sub(drop)
    started = asyncio.get_running_loop().time()
    for bidder in bidders:
        await stack.bid(bidder, drop, 1)
    elapsed = asyncio.get_running_loop().time() - started
    await c.wait_for(lambda m: m["type"] == "bid" and m["seq"] == 60)
    bids = c.of("bid")
    assert len(bids) <= 1 + int(elapsed / 0.2) + 2, (
        len(bids),
        elapsed,
    )  # at most one per 200 ms (+ the edges)
    assert len(bids) < 60 and bids[-1]["seq"] == 60 and bids[-1]["bidCount"] == 60
    assert _replay(c.messages, drop)["seq"] == 60


async def test_registered_coalesced_with_the_exact_count(stack: Stack) -> None:
    drop = await _scheduled(stack, start_in=timedelta(hours=2))
    people = await stack.bidders(None, 40, prefix="Joiner")
    c = await stack.gw.player(drop)  # B21a: a player (an outsider gets no count before the start)
    await c.sub(drop)
    started = asyncio.get_running_loop().time()

    async def join(p: Bidder) -> None:
        resp = await stack.api.client.post(f"/v1/drops/{drop}/registrations", headers=p.headers())
        assert resp.status_code == 201, resp.text

    await asyncio.gather(*(join(p) for p in people))
    for p in people[:5]:
        resp = await stack.api.client.delete(f"/v1/drops/{drop}/registrations", headers=p.headers())
        assert resp.status_code == 204, resp.text
    elapsed = asyncio.get_running_loop().time() - started
    detail = (await stack.api.client.get(f"/v1/drops/{drop}")).json()
    assert detail["registeredCount"] == 36  # with the player watching
    await c.wait_for(lambda m: m["type"] == "registered" and m["registeredCount"] == 36, within=5)
    await _settle(1.2)
    counts = [m["registeredCount"] for m in c.of("registered")]
    assert counts[-1] == 36
    assert len(counts) <= 2 + int(elapsed) + 1, (counts, elapsed)  # at most one per second (+ the edges)

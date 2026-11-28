"""Feed loss (B08 plan §3.5, D12): Redis pub/sub delivers at most once, so the gateway never trusts a broken
feed. Back within the grace → every socket gets a fresh snapshot (and its `you`), or its lobby (B21a); gone
for longer → every socket is closed with 1013 and new ones are refused until it is back. "Redis down" goes
through a TCP proxy the test cuts (`tests/_tcp_proxy.py`), so the session's Redis container is never
paused."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.live.tickets import issue
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import Bidder, live_drop, make_bidders, post_bid
from tests._db import DbUrls, set_test_flags
from tests._engine import EngineRig, running_engine, wait_until
from tests._gateway import LiveClient, running_gateway, user_claims, viewers
from tests._keys import KeySet
from tests._tcp_proxy import TcpProxy

pytestmark = pytest.mark.slow


@dataclass
class Rigs:
    api: ApiRig
    engine: EngineRig
    urls: DbUrls
    redis_url: str

    async def bidders(self, drop: uuid.UUID, n: int) -> list[Bidder]:
        return await make_bidders(self.api.engine, self.api.jwt_keys, self.api.settings, drop, n)


@pytest.fixture
async def rigs(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> AsyncIterator[Rigs]:
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    api, lifespan = await start_api(
        app_engine,
        telebirr_keys,
        clean_db,
        redis_url,
        rate_limit_bid_interval_ms=1,
        rate_limit_bid_user_count=1000,
    )
    try:
        async with running_engine(clean_db, redis_url) as engine:
            yield Rigs(api, engine, clean_db, redis_url)
    finally:
        await stop_api(api, lifespan)


def _last_bid_seq(client: LiveClient, drop: uuid.UUID) -> int:
    """The contract's client rules: a snapshot resets, bids continue (dedupe on seq, no gap allowed)."""
    last = -1
    for m in client.messages:
        if m.get("dropId") != str(drop):
            continue
        if m["type"] == "snapshot":
            last = m["seq"]
        elif m["type"] == "bid" and m["seq"] > last:
            assert m.get("fromSeq", m["seq"]) <= last + 1, ("gap", last, m)
            last = m["seq"]
    return last


async def test_killed_pubsub_connection_resyncs_every_socket(rigs: Rigs) -> None:
    drop = await live_drop(rigs.api.engine)
    a, b = await rigs.bidders(drop, 2)
    async with running_gateway(rigs.urls, rigs.redis_url) as gw:
        spectator = await gw.player(drop)
        alice = await gw.client(await user_claims(rigs.api.engine, a.user_id))
        outsider = await gw.outsider()  # B21a: the lobby resyncs too
        for c in (spectator, alice, outsider):
            await c.sub(drop)
        assert (await post_bid(rigs.api.client, a, drop, 1)).status_code == 201
        await spectator.wait_for(lambda m: m["type"] == "bid" and m["seq"] == 1)
        killed = await gw.redis.client_kill_filter(_type="pubsub")
        assert killed >= 1
        assert (await post_bid(rigs.api.client, b, drop, 1)).status_code == 201  # likely lost by pub/sub
        for c in (spectator, alice):
            await c.wait_for(lambda m: m["type"] == "snapshot" and m["seq"] >= 1, since=2, within=10)
        await alice.wait_for(lambda m: m["type"] == "you" and m["seq"] >= 1, since=3)
        assert (await post_bid(rigs.api.client, a, drop, 2)).status_code == 201
        for c in (spectator, alice):
            await c.wait_for(lambda m: m["type"] == "bid" and m["seq"] == 3)
            assert _last_bid_seq(c, drop) == 3
            assert len(c.of("snapshot")) >= 2 and not c.closed
        await outsider.wait_for(lambda m: m["type"] in ("lobby", "lobby.tick") and m["bidCount"] == 3)
        assert len(outsider.of("lobby")) >= 2 and not {"bid", "snapshot", "you"} & set(outsider.types())
        assert gw.hub.ready


async def test_redis_down_past_the_grace_closes_1013(rigs: Rigs) -> None:
    redis = urlsplit(rigs.redis_url)
    proxy = TcpProxy(redis.hostname or "127.0.0.1", redis.port or 6379)
    await proxy.start()
    through_proxy = f"redis://127.0.0.1:{proxy.port}{redis.path}"
    drop = await live_drop(rigs.api.engine)
    try:
        async with running_gateway(rigs.urls, through_proxy, gateway_feed_grace_ms=500) as gw:
            ready = f"http://127.0.0.1:{gw.port}/readyz"
            async with httpx.AsyncClient() as http:
                assert (await http.get(ready)).status_code == 200
                c = await gw.player(drop)
                await c.sub(drop)
                (late_claims,) = await viewers(gw.db, gw.settings, drop)
                await proxy.cut()
                assert await c.wait_closed(within=10) == 1013
                assert (await http.get(ready)).status_code == 503

                direct = Redis.from_url(
                    rigs.redis_url, socket_timeout=2.0
                )  # the API's view of Redis: still up
                try:
                    issued = await issue(direct, late_claims, ttl_s=60, timeout_s=2.0, now=datetime.now(UTC))
                finally:
                    await direct.aclose()
                late = await LiveClient.open(gw.url(issued.ticket))
                assert await late.wait_closed() == 1013  # the gateway can't reach Redis to redeem it

                await proxy.restore()

                async def back() -> bool:
                    return (await http.get(ready)).status_code == 200

                await wait_until(back, within=15, what="the feed to come back")
                again = await gw.player(drop)
                assert (await again.sub(drop))["type"] == "snapshot"
    finally:
        await proxy.aclose()


async def test_pubsub_shows_one_connection_per_gateway(rigs: Rigs) -> None:
    """One feed connection per process, whatever the number of sockets and drops."""
    drops = [await live_drop(rigs.api.engine) for _ in range(3)]
    async with running_gateway(rigs.urls, rigs.redis_url) as gw:
        for drop in drops:
            for _ in range(3):
                await (await gw.outsider()).sub(drop)
        clients = await gw.redis.client_list(_type="pubsub")
        assert len(clients) == 1
        assert int(clients[0]["sub"]) == 3 + 9  # one channel per drop, one per signed-in user (B21a: all)


async def test_feed_reconnects_without_reusing_a_broken_connection(rigs: Rigs) -> None:
    """After a kill the old connection's subscriptions are gone; the new one re-subscribes every channel."""
    drop = await live_drop(rigs.api.engine)
    async with running_gateway(rigs.urls, rigs.redis_url) as gw:
        await (await gw.outsider()).sub(drop)
        before = {c["id"] for c in await gw.redis.client_list(_type="pubsub")}
        await gw.redis.client_kill_filter(_type="pubsub")

        async def resubscribed() -> bool:
            now = await gw.redis.client_list(_type="pubsub")
            return len(now) == 1 and now[0]["id"] not in before and int(now[0]["sub"]) == 2

        # the drop's channel and the socket's user's (B21a: every socket is signed in)
        await wait_until(
            resubscribed, within=10, what="a new feed connection with the drop's and user's channels"
        )
        async with rigs.api.engine.connect() as conn:
            assert (await conn.execute(text("SELECT 1"))).scalar_one() == 1

"""B08 criterion 1: every message type the gateway produces validates against `ws-events.schema.json`.

One scenario through the real stack (API in-process, the engine with its relay, the gateway on a real port)
produces every `ServerMessage` branch: `snapshot`, `registered`, `started`, `bid` (single and coalesced),
`phase.soon`, `paused`, `resumed`, `closed`, `cancelled`, `postponed`, `you`, `pong` and `error` to a player
in every drop, and `lobby` and `lobby.tick` to an outsider (B21a). Every frame is validated as it arrives
(`tests/_gateway.LiveClient`), and the gateway validates what it sends (the fixture asserts it dropped
nothing). The list of types is read **from the schema**, so a type added there fails this
test until something produces it.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.shared.db import db_now_ms, tx
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import live_drop, make_bidders, post_bid, register
from tests._db import DbUrls, set_test_flags
from tests._drops import insert_drop, insert_product
from tests._engine import running_engine
from tests._gateway import GatewayRig, running_gateway, user_claims
from tests._keys import KeySet

pytestmark = pytest.mark.slow


def server_message_types(ws_schema: dict[str, Any]) -> set[str]:
    defs = ws_schema["$defs"]
    names = [ref["$ref"].rsplit("/", 1)[-1] for ref in defs["ServerMessage"]["oneOf"]]
    return {defs[name]["properties"]["type"]["const"] for name in names}


@pytest.fixture
async def rigs(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> AsyncIterator[tuple[ApiRig, GatewayRig]]:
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
        async with running_engine(clean_db, redis_url), running_gateway(clean_db, redis_url) as gw:
            yield api, gw
    finally:
        await stop_api(api, lifespan)


async def _scheduled(api: ApiRig, start_in: timedelta) -> uuid.UUID:
    async with api.engine.begin() as conn:
        drop, _ = await insert_drop(conn, await insert_product(conn), start_in=start_in, entry_fee_santim=0)
    return drop


async def test_every_server_message_type_is_produced_and_valid(
    rigs: tuple[ApiRig, GatewayRig], ws_schema: dict[str, Any]
) -> None:
    api, gw = rigs
    # B13a: the people and the watcher's socket first. The drops whose events come 4 s after they are made are
    # made only then, so those 4 s hold the subscriptions alone (they held nine bidders and a socket too).
    bidders = await make_bidders(api.engine, api.jwt_keys, api.settings, None, 8)
    (joiner,) = await make_bidders(api.engine, api.jwt_keys, api.settings, None, 1, prefix="Joiner")
    watcher = await gw.client(await user_claims(api.engine, bidders[0].user_id))  # a player in every drop
    outsider = await gw.outsider()  # in none: the lobby (B21a)
    starting = await _scheduled(api, timedelta(seconds=4))  # registered, then started
    postponing = await _scheduled(api, timedelta(hours=2))  # postponed by two admins (B25a: no funding gate)
    hot = await live_drop(api.engine, started_ago=timedelta(seconds=1136))  # phase.soon in ~4 s; bids; pause
    closing = await live_drop(api.engine, phases=((0, 4),), deadline_in=timedelta(seconds=4))  # closed
    cancelling = await live_drop(api.engine)  # cancelled
    async with tx(api.engine) as conn:
        now = await db_now_ms(conn)
        for bidder in bidders:
            await register(conn, hot, bidder.user_id, 0, now)
        for drop in (starting, postponing, closing, cancelling):  # B21a: only players get the room
            await register(conn, drop, bidders[0].user_id, 0, now)
    for drop in (starting, postponing, hot, closing, cancelling):
        assert (await watcher.sub(drop))["type"] == "snapshot"
    assert (await outsider.sub(hot))["type"] == "lobby"
    assert (await watcher.sub(uuid.uuid4()))["type"] == "error"
    await watcher.send({"type": "ping", "t0": 1764608400123})

    resp = await api.client.post(f"/v1/drops/{starting}/registrations", headers=joiner.headers())
    assert resp.status_code == 201, resp.text
    assert (await post_bid(api.client, bidders[0], hot, 1)).status_code == 201  # a single bid
    await asyncio.sleep(0.3)
    for bidder in bidders[1:]:  # a burst: coalesced
        assert (await post_bid(api.client, bidder, hot, 1)).status_code == 201
    await watcher.wait_for(lambda m: m["type"] == "bid" and m["seq"] == len(bidders))
    await outsider.wait_for(lambda m: m["type"] == "lobby.tick")
    await api.two_admins(cancelling, "cancel", reason="Supplier problem")
    async with api.engine.connect() as conn:
        start = (
            await conn.execute(text("SELECT start_at FROM drops WHERE id = :d"), {"d": postponing})
        ).scalar_one()
    await api.two_admin_postpone(postponing, start + timedelta(days=1))
    await watcher.wait_for(lambda m: m["type"] == "phase.soon", within=15)
    await api.two_admins(hot, "pause", reason="Network trouble")
    await api.two_admins(hot, "resume")
    for kind in ("started", "postponed", "closed", "cancelled", "resumed"):
        await watcher.wait_for(lambda m, k=kind: m["type"] == k, within=15)  # type: ignore[misc]

    seen = {m["type"] for m in watcher.messages} | {m["type"] for m in outsider.messages}
    assert seen == server_message_types(ws_schema), sorted(server_message_types(ws_schema) - seen)
    assert not {"snapshot", "bid", "you", "registered"} & {m["type"] for m in outsider.messages}
    assert any("fromSeq" in m for m in watcher.of("bid")), "a coalesced bid message"
    assert any("fromSeq" not in m for m in watcher.of("bid")), "a single bid message"
    assert not watcher.invalid  # also asserted for every client by the fixture, with the gateway's own count

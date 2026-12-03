"""Tickets, sessions, caps and close codes on real sockets (B08 plan §3.2, §3.6, D7, D14, D16): the gateway on
a real port, the API in-process for tickets, logins and refreshes."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import jwt
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine
from websockets.asyncio.client import connect

from app.modules.live.tickets import TicketClaims, ticket_key
from tests._api import ApiRig, age_refresh_tokens, start_api, stop_api
from tests._bidders import live_drop, make_bidders
from tests._db import DbUrls
from tests._gateway import GatewayRig, LiveClient, running_gateway, user_claims, viewers
from tests._keys import KeySet
from tests.unit.live.fakes import lifecycle

pytestmark = pytest.mark.slow


@dataclass
class Rigs:
    api: ApiRig
    urls: DbUrls
    redis_url: str


@pytest.fixture
async def rigs(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> AsyncIterator[Rigs]:
    api, lifespan = await start_api(app_engine, telebirr_keys, clean_db, redis_url)
    try:
        yield Rigs(api, clean_db, redis_url)
    finally:
        await stop_api(api, lifespan)


async def _api_ticket(rigs: Rigs, session: dict[str, Any]) -> str:
    resp = await rigs.api.client.post("/v1/live/ticket", headers=rigs.api.bearer(session))
    assert resp.status_code == 200, resp.text
    return str(resp.json()["ticket"])


async def _someone(gw: GatewayRig, drop: uuid.UUID | None = None) -> TicketClaims:
    """A signed-in user's claims (registered in `drop` when given): every ticket has a session (B21a)."""
    (claims,) = await viewers(gw.db, gw.settings, drop)
    return claims


async def _closed_with(gw: GatewayRig, ticket: str | None) -> int | None:
    client = await LiveClient.open(gw.url(ticket))
    return await client.wait_closed()


async def _getdel_calls(gw: GatewayRig) -> int:
    stats = await gw.redis.info("commandstats")
    entry = stats.get("cmdstat_getdel", {})
    return int(entry.get("calls", 0)) if isinstance(entry, dict) else 0


# ------------------------------------------------------------------ tickets
async def test_ticket_from_the_api_is_single_use(rigs: Rigs) -> None:
    async with running_gateway(rigs.urls, rigs.redis_url) as gw:
        ticket = await _api_ticket(rigs, await rigs.api.login())
        first = await gw.client(ticket=ticket)
        await first.send({"type": "ping", "t0": 1})
        await first.wait_for(lambda m: m["type"] == "pong")
        assert await _closed_with(gw, ticket) == 4401  # a second connect with the same ticket


async def test_expired_ticket_4401(rigs: Rigs) -> None:
    async with running_gateway(rigs.urls, rigs.redis_url) as gw:
        ticket = await gw.ticket(await _someone(gw))
        await gw.redis.pexpire(ticket_key(ticket), 1)
        await asyncio.sleep(0.05)
        assert await _closed_with(gw, ticket) == 4401


async def test_unknown_malformed_or_missing_ticket_4401(rigs: Rigs) -> None:
    async with running_gateway(rigs.urls, rigs.redis_url) as gw:
        assert await _closed_with(gw, secrets.token_urlsafe(32)) == 4401  # well-formed, never issued
        before = await _getdel_calls(gw)
        assert await _closed_with(gw, "not-a-ticket") == 4401
        assert await _closed_with(gw, "x" * 500) == 4401
        assert await _getdel_calls(gw) == before  # junk never reaches Redis
        assert await _closed_with(gw, None) == 4401


async def test_signed_in_ticket_gets_its_users_channel(rigs: Rigs) -> None:
    async with running_gateway(rigs.urls, rigs.redis_url) as gw:
        session = await rigs.api.login()
        user = await rigs.api.user_id(session)
        await gw.client(ticket=await _api_ticket(rigs, session))
        anonymous = await rigs.api.client.post("/v1/live/ticket")
        assert anonymous.status_code == 401  # B21a: no spectator tickets

        async def channels() -> set[str]:
            return {c.decode() for c in await gw.redis.pubsub_channels("user:*")}

        for _ in range(50):
            if f"user:{user}" in await channels():
                break
            await asyncio.sleep(0.02)
        assert await channels() == {f"user:{user}"}


# ------------------------------------------------------------------ sessions (D7)
async def test_revoked_session_closed_4401(rigs: Rigs) -> None:
    """Refresh-token reuse revokes the session (B04): its live sockets close at the next recheck."""
    async with running_gateway(rigs.urls, rigs.redis_url, gateway_session_recheck_s=0.5) as gw:
        session = await rigs.api.login()
        live = await gw.client(ticket=await _api_ticket(rigs, session))
        await live.send({"type": "ping", "t0": 1})
        await live.wait_for(lambda m: m["type"] == "pong")
        old = session["refreshToken"]
        assert (await rigs.api.client.post("/v1/auth/refresh", json={"refreshToken": old})).status_code == 200
        await age_refresh_tokens(rigs.api.engine)  # outside B16g's lost-answer window
        reused = await rigs.api.client.post("/v1/auth/refresh", json={"refreshToken": old})
        assert reused.status_code == 401  # reuse: the whole session is revoked
        assert await live.wait_closed(within=5) == 4401
        # and a ticket still bound to the revoked session is refused at connect
        revoked = await user_claims(rigs.api.engine, _sub(session))  # /me answers 401 now: read the token
        assert await _closed_with(gw, await gw.ticket(revoked)) == 4401


def _sub(session: dict[str, Any]) -> uuid.UUID:
    claims = jwt.decode(session["accessToken"], options={"verify_signature": False})
    return uuid.UUID(claims["sub"])


async def test_suspended_user_closed_4401(rigs: Rigs) -> None:
    async with running_gateway(rigs.urls, rigs.redis_url, gateway_session_recheck_s=0.5) as gw:
        (bidder,) = await make_bidders(rigs.api.engine, rigs.api.jwt_keys, rigs.api.settings, None, 1)
        live = await gw.client(await user_claims(rigs.api.engine, bidder.user_id))
        await live.send({"type": "ping", "t0": 1})
        await live.wait_for(lambda m: m["type"] == "pong")
        async with rigs.api.engine.begin() as conn:
            await conn.execute(
                text("UPDATE users SET status = 'SUSPENDED' WHERE id = :u"), {"u": bidder.user_id}
            )
        assert await live.wait_closed(within=5) == 4401


# ------------------------------------------------------------------ caps and close codes (D16)
async def test_sixth_socket_evicts_the_oldest_4409(rigs: Rigs) -> None:
    async with running_gateway(rigs.urls, rigs.redis_url) as gw:
        (bidder,) = await make_bidders(rigs.api.engine, rigs.api.jwt_keys, rigs.api.settings, None, 1)
        claims = await user_claims(rigs.api.engine, bidder.user_id)
        sockets = []
        for _ in range(6):
            c = await gw.client(claims)
            await c.send({"type": "ping", "t0": 1})
            await c.wait_for(lambda m: m["type"] == "pong")
            sockets.append(c)
        assert await sockets[0].wait_closed(within=5) == 4409
        assert not any(s.closed for s in sockets[1:])


async def test_message_flood_closed_1008(rigs: Rigs) -> None:
    async with running_gateway(rigs.urls, rigs.redis_url) as gw:
        c = await gw.outsider()
        for t0 in range(31):  # the limit is 30 per 10 s
            await c.send({"type": "ping", "t0": t0})
        assert await c.wait_closed() == 1008
        assert len(c.of("pong")) <= 30  # a close drops what is still queued: how many went out first varies


async def test_oversized_message_closed_1009(rigs: Rigs) -> None:
    async with running_gateway(rigs.urls, rigs.redis_url) as gw:
        c = await gw.outsider()
        await c.ws.send("x" * 5000)
        assert await c.wait_closed() == 1009


async def test_slow_reader_closed_1013(rigs: Rigs) -> None:
    """A client that stops reading: TCP backs up, its queue fills, and it is closed 1013 (it reconnects and
    resyncs); everyone else keeps their stream."""
    drop = await live_drop(rigs.api.engine)
    async with running_gateway(rigs.urls, rigs.redis_url, gateway_send_queue_max=16) as gw:
        ws = await connect(gw.url(await gw.ticket(await _someone(gw, drop))), compression=None, max_queue=1)
        await ws.send(json.dumps({"type": "sub", "dropId": str(drop)}))
        healthy = await gw.player(drop)
        await healthy.sub(drop)
        await asyncio.sleep(0.2)  # the slow one has its snapshot too; from now on it reads nothing
        # ~3 KB lifecycle messages (never coalesced): 3,000 of them (9 MB) fill the TCP buffers both ways, so
        # the slow socket's own queue fills too. Fewer, larger messages keep the gateway's per-message work
        # (runtime validation is on in tests) small enough for a busy machine.
        total = 3_000
        reason = "Network trouble. " * 180
        pipe = gw.redis.pipeline(transaction=False)
        for seq in range(1, total + 1):
            message = {**lifecycle("paused", seq, drop=drop), "reason": reason}
            pipe.publish(f"drop:{drop}", json.dumps(message))
            if seq % 500 == 0:
                await pipe.execute()
        await pipe.execute()
        await healthy.wait_for(lambda m: m["type"] == "paused" and m["seq"] == total, within=120)
        code = None
        try:
            async with asyncio.timeout(30):
                async for _ in ws:  # drain what TCP held; the close frame comes after it
                    pass
        except Exception:  # noqa: S110 (the close is what we are waiting for)
            pass
        code = ws.close_code
        assert code == 1013
        assert not healthy.closed


# ------------------------------------------------------------------ the read-only role (D14)
async def test_gateway_runs_as_the_readonly_role(rigs: Rigs) -> None:
    """Two layers: every transaction is read-only (`default_transaction_read_only`), and even one switched to
    read-write can't write, because the role has no write grant."""
    async with running_gateway(rigs.urls, rigs.redis_url) as gw:
        engine = gw.hub._source._engine  # type: ignore[attr-defined]
        assert engine.url.username == "drop_readonly"
        with pytest.raises(DBAPIError, match="read-only transaction"):
            async with engine.begin() as conn:
                await conn.execute(text("UPDATE drops SET version = version + 1"))
        with pytest.raises(DBAPIError, match="permission denied"):
            async with engine.begin() as conn:
                await conn.execute(text("SET TRANSACTION READ WRITE"))
                await conn.execute(text("UPDATE drops SET version = version + 1"))


# ------------------------------------------------------------------ B08 security review
class _Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


async def test_uvicorn_logs_no_ticket_and_no_client_ip(rigs: Rigs) -> None:
    """uvicorn logs `<ip> - "WebSocket /v1/live?ticket=…" [accepted]` at INFO on `uvicorn.error`, which
    `--no-access-log` doesn't cover: the gateway drops that line, and keeps uvicorn's others."""
    records = _Records()
    logger = logging.getLogger("uvicorn.error")
    async with running_gateway(rigs.urls, rigs.redis_url, uvicorn_log_level="info") as gw:
        logger.addHandler(records)  # after uvicorn's own logging setup, which replaces this logger's handlers
        try:
            ticket = await gw.ticket(await _someone(gw))
            live = await gw.client(ticket=ticket)
            await live.send({"type": "ping", "t0": 1})
            await live.wait_for(lambda m: m["type"] == "pong")
            assert await _closed_with(gw, "not-a-ticket") == 4401
        finally:
            logger.removeHandler(records)
    text_ = "\n".join(records.lines)
    assert records.lines, "uvicorn's own lines should still be logged"
    assert ticket not in text_ and "ticket=" not in text_ and "WebSocket /v1/live" not in text_
    assert "127.0.0.1" not in text_


async def test_gateway_refuses_a_role_that_can_write(rigs: Rigs) -> None:
    from app.entrypoints.gateway import build_resources
    from tests._gateway import gateway_settings

    with pytest.raises(RuntimeError, match="role can write"):
        await build_resources(gateway_settings(rigs.urls, rigs.redis_url, gateway_database_url=rigs.urls.app))
    res = await build_resources(gateway_settings(rigs.urls, rigs.redis_url))  # drop_readonly: accepted
    assert res.engine is not None and res.redis is not None
    async with res.engine.connect() as conn:  # every gateway connection is read-only, with timeouts
        assert (await conn.execute(text("SHOW default_transaction_read_only"))).scalar_one() == "on"
        assert (await conn.execute(text("SHOW statement_timeout"))).scalar_one() == "5s"
    await res.redis.aclose()
    await res.engine.dispose()

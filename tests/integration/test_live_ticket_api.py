"""`POST /live/ticket` through the real app (B08 plan §3.1, D5–D7): one-time WebSocket tickets in Redis.

Tickets are stored as `wst:<sha256>` with a 60 s TTL and the issuing session (B21a: a session is needed,
there are no spectator tickets); the gateway redeems them with `GETDEL`
(`tests/integration/test_gateway_sessions.py`).
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.live.tickets import RedisTickets, TicketClaims, ticket_key
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import make_bidders
from tests._db import DbUrls
from tests._keys import KeySet

pytestmark = pytest.mark.slow
TICKET = re.compile(r"^[A-Za-z0-9_-]{43}$")
WS_URL = "ws://gateway.test:8001/v1/live"


@pytest.fixture
async def rig(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> AsyncIterator[ApiRig]:
    api, lifespan = await start_api(app_engine, telebirr_keys, clean_db, redis_url, live_ws_url=WS_URL)
    try:
        yield api
    finally:
        await stop_api(api, lifespan)


def _redis(rig: ApiRig) -> Redis:
    assert rig.redis is not None
    return rig.redis


async def _stored(rig: ApiRig, ticket: str) -> tuple[dict[str, Any] | None, int]:
    key = ticket_key(ticket)
    raw = await _redis(rig).get(key)
    ttl = int(await _redis(rig).pttl(key))
    return (None if raw is None else json.loads(raw)), ttl


async def test_no_session_is_401(rig: ApiRig) -> None:
    """B21a (ADR-019 §3: no watching without paying): no spectator tickets."""
    resp = await rig.client.post("/v1/live/ticket")
    assert resp.status_code == 401, resp.text
    assert resp.headers["content-type"].startswith("application/problem+json")
    assert resp.json()["code"] == "UNAUTHENTICATED"
    assert await _redis(rig).keys("wst:*") == []


async def test_a_ticket_lives_60_s(rig: ApiRig) -> None:
    session = await rig.login()
    before = datetime.now(UTC)
    resp = await rig.client.post("/v1/live/ticket", headers=rig.bearer(session))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) == {"ticket", "url", "expiresAt"}
    assert TICKET.match(body["ticket"])
    assert body["url"] == f"{WS_URL}?ticket={body['ticket']}"
    expires = datetime.fromisoformat(body["expiresAt"])
    assert before + timedelta(seconds=59) <= expires <= datetime.now(UTC) + timedelta(seconds=61)
    assert resp.headers["cache-control"] == "no-store"
    claims, ttl = await _stored(rig, body["ticket"])
    assert claims is not None and claims["u"] is not None and claims["s"] is not None
    assert 0 < ttl <= 60_000


async def test_ticket_stored_hashed_with_a_ttl(rig: ApiRig) -> None:
    """Only sha256(ticket) is a key: a Redis dump or MONITOR line can't be replayed as a ticket."""
    session = await rig.login()
    ticket = (await rig.client.post("/v1/live/ticket", headers=rig.bearer(session))).json()["ticket"]
    assert ticket_key(ticket) == "wst:" + hashlib.sha256(ticket.encode()).hexdigest()
    keys = [k.decode() for k in await _redis(rig).keys("*")]
    assert ticket_key(ticket) in keys
    assert not [k for k in keys if ticket in k]


async def test_signed_in_ticket_is_bound_to_the_session(rig: ApiRig) -> None:
    """Before consent too: the contract exempts this route from the consent gate."""
    session = await rig.login()  # not consented
    resp = await rig.client.post("/v1/live/ticket", headers=rig.bearer(session))
    assert resp.status_code == 200, resp.text
    claims, _ = await _stored(rig, resp.json()["ticket"])
    token = jwt.decode(session["accessToken"], options={"verify_signature": False})
    assert claims == {"u": token["sub"], "s": token["sid"]}
    # the gateway's side redeems it once
    store = RedisTickets(_redis(rig), timeout_s=1.0)
    assert await store.redeem(resp.json()["ticket"]) == TicketClaims(
        uuid.UUID(token["sub"]), uuid.UUID(token["sid"])
    )
    assert await store.redeem(resp.json()["ticket"]) is None


@pytest.mark.parametrize("header", ["Basic dXNlcjpwYXNz", "Bearer not-a-token", "Bearer "])
async def test_bad_token_401(rig: ApiRig, header: str) -> None:
    """A header that doesn't verify is a 401, never a ticket (B05 security review L4)."""
    resp = await rig.client.post("/v1/live/ticket", headers={"Authorization": header})
    assert resp.status_code == 401, resp.text
    assert resp.json()["code"] == "UNAUTHENTICATED"
    assert await _redis(rig).keys("wst:*") == []


async def test_suspended_403(rig: ApiRig) -> None:
    session = await rig.login()
    user = await rig.user_id(session)
    async with rig.engine.begin() as conn:
        await conn.execute(text("UPDATE users SET status = 'SUSPENDED' WHERE id = :u"), {"u": user})
    resp = await rig.client.post("/v1/live/ticket", headers=rig.bearer(session))
    assert resp.status_code == 403, resp.text
    assert resp.json()["code"] == "FORBIDDEN"


async def test_no_store_and_no_idempotency_key_needed(rig: ApiRig) -> None:
    """Every call mints a new ticket; an Idempotency-Key, if sent, changes nothing (plan D5)."""
    key = str(uuid.uuid4())
    headers = {**rig.bearer(await rig.login()), "Idempotency-Key": key}
    first = await rig.client.post("/v1/live/ticket", headers=headers)
    second = await rig.client.post("/v1/live/ticket", headers=headers)
    assert first.status_code == second.status_code == 200
    assert first.json()["ticket"] != second.json()["ticket"]
    assert len(await _redis(rig).keys("wst:*")) == 2


@pytest.fixture
async def limited(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> AsyncIterator[ApiRig]:
    api, lifespan = await start_api(
        app_engine,
        telebirr_keys,
        clean_db,
        redis_url,
        rate_limit_ticket_user_count=2,
    )
    try:
        yield api
    finally:
        await stop_api(api, lifespan)


async def test_rate_limited_per_user(limited: ApiRig) -> None:
    rig = limited
    session = await rig.login()
    for _ in range(2):
        assert (await rig.client.post("/v1/live/ticket", headers=rig.bearer(session))).status_code == 200
    over = await rig.client.post("/v1/live/ticket", headers=rig.bearer(session))
    assert over.status_code == 429, over.text
    assert over.json()["code"] == "RATE_LIMITED" and int(over.headers["retry-after"]) >= 1
    assert len(await _redis(rig).keys("wst:*")) == 2  # nothing stored for the refused one
    other = await rig.login("251911000721")  # another user's bucket is their own
    assert (await rig.client.post("/v1/live/ticket", headers=rig.bearer(other))).status_code == 200
    assert (await rig.client.post("/v1/live/ticket")).status_code == 401  # no per-IP path any more (B21a)
    assert len(await _redis(rig).keys("wst:*")) == 3


async def test_redis_down_503(app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet) -> None:
    """Redis unreachable: the limiter falls back to its in-memory windows (B06); the ticket can't be
    stored, so 503 + `Retry-After`."""
    api, lifespan = await start_api(
        app_engine, telebirr_keys, clean_db, "redis://127.0.0.1:1/0", flush_redis=False
    )
    try:
        (user,) = await make_bidders(api.engine, api.jwt_keys, api.settings, None, 1, balance_santim=0)
        resp = await api.client.post("/v1/live/ticket", headers={"Authorization": f"Bearer {user.token}"})
        assert resp.status_code == 503, resp.text
        assert resp.json()["code"] == "INTERNAL" and resp.headers["retry-after"] == "1"
    finally:
        await stop_api(api, lifespan)

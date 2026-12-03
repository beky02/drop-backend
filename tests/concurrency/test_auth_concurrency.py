"""Concurrency on the auth path: racing refreshes of one token, and racing first logins of one person.

B16g: at the default window, a second refresh of one token is the one lost-answer retry, so the strict
races (one rotation wins, the other is reuse) run with `REFRESH_RETRY_WINDOW_S=0`; the retry's own races
run at 30 s.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.auth.tokens import refresh_token_hash
from tests._api import ApiRig, start_api, stop_api
from tests._db import DbUrls
from tests._keys import KeySet

pytestmark = pytest.mark.slow


@pytest.fixture
async def strict_api(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> AsyncIterator[ApiRig]:
    rig, lifespan = await start_api(app_engine, telebirr_keys, clean_db, redis_url, refresh_retry_window_s=0)
    try:
        yield rig
    finally:
        await stop_api(rig, lifespan)


async def _status(api: ApiRig, token: str) -> int:
    return (await api.client.post("/v1/auth/refresh", json={"refreshToken": token})).status_code


async def _both_wait_on_the_session(api: ApiRig, calls: list[Awaitable[Any]]) -> list[Any]:
    """Hold every session row, start `calls`, wait until both are blocked on a row lock, then let go."""
    async with api.engine.connect() as holder:
        await holder.execute(text("SELECT 1 FROM auth_sessions FOR UPDATE"))
        tasks = [asyncio.ensure_future(c) for c in calls]
        waiting = 0
        for _ in range(100):  # wait until both are blocked on the row lock
            async with api.engine.connect() as probe:
                waiting = (
                    await probe.execute(
                        text(
                            "SELECT count(*) FROM pg_locks "
                            "WHERE NOT granted AND locktype IN ('tuple', 'transactionid')"
                        )
                    )
                ).scalar_one()
            if waiting >= len(calls):
                break
            await asyncio.sleep(0.02)
        assert waiting >= len(calls)
        await holder.rollback()
        return list(await asyncio.gather(*tasks))


async def test_two_concurrent_refreshes_same_token(strict_api: ApiRig) -> None:
    """At window 0: exactly one rotation wins; the other is reuse and revokes the session (single-flight)."""
    api = strict_api
    session = await api.login()
    token = session["refreshToken"]

    async def go() -> int:
        resp = await api.client.post("/v1/auth/refresh", json={"refreshToken": token})
        return resp.status_code

    for _ in range(5):  # a few rounds, fresh session each time
        results = sorted(await asyncio.gather(go(), go()))
        assert results == [200, 401], results
        session = await api.login()
        token = session["refreshToken"]
    async with api.engine.connect() as conn:
        revoked = (
            await conn.execute(
                text("SELECT count(*) FROM auth_sessions WHERE revoke_reason = 'REUSE_DETECTED'")
            )
        ).scalar_one()
    assert revoked == 5


async def test_concurrent_first_logins_make_one_user(api: ApiRig) -> None:
    async def go() -> dict[str, Any]:
        return await api.login("251933333333")

    sessions = await asyncio.gather(*(go() for _ in range(8)))
    me = [await api.me(s) for s in sessions]
    assert len({m["userId"] for m in me}) == 1
    assert len({m["handle"] for m in me}) == 1
    async with api.engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM users"))).scalar_one() == 1
        assert (await conn.execute(text("SELECT count(*) FROM auth_sessions"))).scalar_one() == 8


async def test_refresh_race_forced_on_the_session_lock(strict_api: ApiRig) -> None:
    """Deterministic version (window 0): both refreshes are provably waiting on the session row first."""
    api = strict_api
    session = await api.login()
    token = session["refreshToken"]
    async with api.engine.connect() as holder:
        await holder.execute(text("SELECT 1 FROM auth_sessions FOR UPDATE"))

        async def go() -> int:
            resp = await api.client.post("/v1/auth/refresh", json={"refreshToken": token})
            return resp.status_code

        tasks = [asyncio.create_task(go()), asyncio.create_task(go())]
        for _ in range(100):  # wait until both are blocked on the row lock
            async with api.engine.connect() as probe:
                waiting = (
                    await probe.execute(
                        text(
                            "SELECT count(*) FROM pg_locks "
                            "WHERE NOT granted AND locktype IN ('tuple', 'transactionid')"
                        )
                    )
                ).scalar_one()
            if waiting >= 2:
                break
            await asyncio.sleep(0.02)
        assert waiting >= 2
        await holder.rollback()
        results = sorted(await asyncio.gather(*tasks))
    assert results == [200, 401]


async def test_two_concurrent_refreshes_at_the_default_window(api: ApiRig) -> None:
    """B16g: two refreshes of one token at once are a rotation and its one retry: both 200, the session lives,
    and exactly one of the two returned tokens is the session's live one (the other was replaced)."""
    session = await api.login()
    token = session["refreshToken"]

    async def go() -> tuple[int, Any]:
        resp = await api.client.post("/v1/auth/refresh", json={"refreshToken": token})
        return resp.status_code, resp.json()

    (s1, b1), (s2, b2) = await asyncio.gather(go(), go())
    assert (s1, s2) == (200, 200)
    async with api.engine.connect() as conn:
        live = {
            bytes(h)
            for h in (
                await conn.execute(text("SELECT token_hash FROM refresh_tokens WHERE used_at IS NULL"))
            ).scalars()
        }
        reasons = list((await conn.execute(text("SELECT revoke_reason FROM auth_sessions"))).scalars())
    returned = {refresh_token_hash(b1["refreshToken"]), refresh_token_hash(b2["refreshToken"])}
    assert len(live) == 1 and len(live & returned) == 1
    assert reasons == [None]


async def test_retry_races_the_successors_use(api: ApiRig) -> None:
    """B16g spec 3: the client's retry with A and someone's use of A's successor B, both waiting on the
    session lock. The lock order decides: B first → B rotates, then A is reuse (its successor was used);
    A first → B is replaced, then B is reuse. Either way one 200, one 401, and the session ends
    REUSE_DETECTED, the winner's new token with it."""
    for _ in range(3):  # a few rounds, a fresh session each
        a = await api.login()
        resp = await api.client.post("/v1/auth/refresh", json={"refreshToken": a["refreshToken"]})
        b = resp.json()

        async def go(token: str) -> tuple[int, Any]:
            r = await api.client.post("/v1/auth/refresh", json={"refreshToken": token})
            return r.status_code, r.json()

        results = await _both_wait_on_the_session(api, [go(a["refreshToken"]), go(b["refreshToken"])])
        assert sorted(status for status, _ in results) == [200, 401], results
        [winner] = [body for status, body in results if status == 200]
        assert await _status(api, winner["refreshToken"]) == 401  # died with the session
        async with api.engine.connect() as conn:
            reason = (
                await conn.execute(
                    text(
                        "SELECT s.revoke_reason FROM auth_sessions s JOIN refresh_tokens t "
                        "ON t.session_id = s.id WHERE t.token_hash = :h"
                    ),
                    {"h": refresh_token_hash(a["refreshToken"])},
                )
            ).scalar_one()
        assert reason == "REUSE_DETECTED"

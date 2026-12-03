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


async def _waiters(engine: AsyncEngine) -> int:
    async with engine.connect() as probe:
        return int(
            (
                await probe.execute(
                    text(
                        "SELECT count(*) FROM pg_locks WHERE NOT granted "
                        "AND locktype IN ('tuple', 'transactionid') "
                        "AND (database IS NULL "
                        "OR database = (SELECT oid FROM pg_database WHERE datname = current_database()))"
                    )
                )
            ).scalar_one()
        )


async def _until_waiting(engine: AsyncEngine, n: int) -> None:
    for _ in range(100):  # each wait is bounded on the server side (2 s lock_timeout)
        if await _waiters(engine) >= n:
            return
        await asyncio.sleep(0.01)
    pytest.fail(f"never saw {n} request(s) waiting on the session lock")


async def _in_order_on_the_session(api: ApiRig, calls: list[Awaitable[Any]]) -> list[Any]:
    """Hold every session row; start `calls` one by one, each only once the ones before it wait on the row
    lock (Postgres grants a row's waiters in arrival order: concurrency-clock MINOR 1), then let go."""
    async with api.engine.connect() as holder:
        await holder.execute(text("SELECT 1 FROM auth_sessions FOR UPDATE"))
        tasks = []
        for i, call in enumerate(calls, start=1):
            tasks.append(asyncio.ensure_future(call))
            await _until_waiting(api.engine, i)
        await holder.rollback()
        return list(await asyncio.gather(*tasks))


async def _post(api: ApiRig, token: str) -> tuple[int, Any]:
    resp = await api.client.post("/v1/auth/refresh", json={"refreshToken": token})
    return resp.status_code, resp.json()


async def _revoke_reason(api: ApiRig, token: str) -> str | None:
    async with api.engine.connect() as conn:
        value = (
            await conn.execute(
                text(
                    "SELECT s.revoke_reason FROM auth_sessions s JOIN refresh_tokens t "
                    "ON t.session_id = s.id WHERE t.token_hash = :h"
                ),
                {"h": refresh_token_hash(token)},
            )
        ).scalar_one()
    return None if value is None else str(value)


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


@pytest.mark.parametrize("first", ["retry", "successor"])
async def test_retry_races_the_successors_use(api: ApiRig, first: str) -> None:
    """B16g spec 3: the client's retry with A and someone's use of A's successor B, both waiting on the
    session lock, in a forced order. The lock order decides: the retry first → B is replaced, then B is reuse;
    B first → B rotates, then A is reuse (its successor was used). Either way one 200, one 401, and the
    session ends REUSE_DETECTED, the winner's new token with it."""
    a = await api.login()
    status, b = await _post(api, a["refreshToken"])
    assert status == 200
    tokens = [a["refreshToken"], b["refreshToken"]]
    if first == "successor":
        tokens.reverse()
    (s1, winner), (s2, _) = await _in_order_on_the_session(api, [_post(api, t) for t in tokens])
    assert (s1, s2) == (200, 401), (first, s1, s2)
    assert await _status(api, winner["refreshToken"]) == 401  # died with the session
    assert await _revoke_reason(api, a["refreshToken"]) == "REUSE_DETECTED"
    async with api.engine.connect() as conn:
        retried = (
            await conn.execute(text("SELECT count(*) FROM audit_log WHERE action = 'auth.refresh_retried'"))
        ).scalar_one()
    assert retried == (1 if first == "retry" else 0)


async def test_two_concurrent_retries_one_wins(api: ApiRig) -> None:
    """B16g Q1 under concurrency: the client's retry and a second copy of the same old token, both waiting on
    the session lock. The first replaces B; the second sees B (replaced) and the first's token as two
    candidates: reuse, and the session ends."""
    a = await api.login()
    status, _ = await _post(api, a["refreshToken"])  # the lost answer
    assert status == 200
    (s1, winner), (s2, _) = await _in_order_on_the_session(
        api, [_post(api, a["refreshToken"]), _post(api, a["refreshToken"])]
    )
    assert (s1, s2) == (200, 401)
    assert await _status(api, winner["refreshToken"]) == 401
    assert await _revoke_reason(api, a["refreshToken"]) == "REUSE_DETECTED"

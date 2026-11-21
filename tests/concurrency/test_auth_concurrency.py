"""Concurrency on the auth path: racing refreshes of one token, and racing first logins of one person."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy import text

from tests._api import ApiRig

pytestmark = pytest.mark.slow


async def test_two_concurrent_refreshes_same_token(api: ApiRig) -> None:
    """Exactly one rotation wins; the other is reuse and revokes the session (documented: single-flight)."""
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


async def test_refresh_race_forced_on_the_session_lock(api: ApiRig) -> None:
    """Deterministic version: both refreshes are provably waiting on the session row before either runs."""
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

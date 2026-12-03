"""B16g: the lost-answer retry of `POST /auth/refresh` (contract 0.13.37; plan §1–§3).

A rotated token A sent again within `REFRESH_RETRY_WINDOW_S` (30 s), while the token B its rotation issued is
unused, replaces B and gets a fresh pair from the same session, once per rotation; `auth.refresh_retried` is
audited (ids only). Everything else stays reuse: the session is revoked and 401. The window's edges are the
pure rule's (`tests/unit/core/test_refresh_retry.py`); "outside" here moves the tokens 31 s back in one
UPDATE.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.auth.tokens import refresh_token_hash
from tests._api import ApiRig, age_refresh_tokens, start_api, stop_api
from tests._db import DbUrls
from tests._keys import KeySet

pytestmark = pytest.mark.slow

RETRIED = "auth.refresh_retried"
REUSED = "auth.refresh_reuse_detected"


async def _refresh(api: ApiRig, token: str) -> tuple[int, dict[str, Any]]:
    resp = await api.client.post("/v1/auth/refresh", json={"refreshToken": token})
    return resp.status_code, resp.json()


async def _rotated(api: ApiRig, token: str) -> dict[str, Any]:
    status, body = await _refresh(api, token)
    assert status == 200, body
    return body


async def _sessions(api: ApiRig) -> list[tuple[Any, str | None]]:
    async with api.engine.connect() as conn:
        rows = await conn.execute(text("SELECT id, revoke_reason FROM auth_sessions ORDER BY id"))
        return [(r.id, r.revoke_reason) for r in rows]


async def _audits(api: ApiRig, action: str) -> list[Any]:
    async with api.engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT actor_id, entity, entity_id, data FROM audit_log WHERE action = :a ORDER BY id"),
            {"a": action},
        )
        return list(rows)


async def _window_open(api: ApiRig, token: str) -> bool:
    """The database clock is still inside the 30 s window of `token`'s rotation (concurrency-clock MINOR 2:
    the bound is server-side, so a test that means "inside the window" checks it, e.g. after a VM clock
    jump)."""
    async with api.engine.connect() as conn:
        return bool(
            (
                await conn.execute(
                    text(
                        "SELECT clock_timestamp() < used_at + interval '30 seconds' FROM refresh_tokens "
                        "WHERE token_hash = :h"
                    ),
                    {"h": refresh_token_hash(token)},
                )
            ).scalar_one()
        )


async def _token_row(api: ApiRig, token: str) -> Any:
    async with api.engine.connect() as conn:
        return (
            await conn.execute(
                text("SELECT id, session_id, issued_at, used_at FROM refresh_tokens WHERE token_hash = :h"),
                {"h": refresh_token_hash(token)},
            )
        ).one()


@pytest.fixture
async def strict_api(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> AsyncIterator[ApiRig]:
    rig, lifespan = await start_api(app_engine, telebirr_keys, clean_db, redis_url, refresh_retry_window_s=0)
    try:
        yield rig
    finally:
        await stop_api(rig, lifespan)


async def test_lost_answer_retry_issues_a_fresh_pair(api: ApiRig) -> None:
    a = await api.login()
    b = await _rotated(api, a["refreshToken"])  # the answer the client lost
    status, c = await _refresh(api, a["refreshToken"])  # the retry, with the same old token
    assert status == 200
    assert set(c) == {"accessToken", "refreshToken", "expiresIn", "consentRequired"}
    assert c["refreshToken"] not in (a["refreshToken"], b["refreshToken"])  # a new pair, never B handed back
    await api.me(c)  # the new access token works
    a_row, b_row, c_row = [await _token_row(api, s["refreshToken"]) for s in (a, b, c)]
    assert a_row.session_id == b_row.session_id == c_row.session_id  # the same session
    assert b_row.used_at == b_row.issued_at  # B is replaced (its mark)
    assert c_row.used_at is None and c_row.issued_at >= b_row.issued_at  # the same ms is legal
    assert [reason for _, reason in await _sessions(api)] == [None]
    [audit] = await _audits(api, RETRIED)
    assert (audit.entity, audit.entity_id) == ("auth_session", c_row.session_id)
    assert audit.actor_id == await api.user_id(c)
    assert audit.data == {"reason": "LOST_ANSWER_RETRY", "replaced": str(b_row.id), "issued": str(c_row.id)}
    for secret in (a, b, c):  # ids only: never a token or its hash
        assert secret["refreshToken"] not in str(audit.data)
        assert refresh_token_hash(secret["refreshToken"]).hex() not in str(audit.data)
    assert await _audits(api, REUSED) == []
    d = await _rotated(api, c["refreshToken"])  # C rotates as any token does
    await api.me(d)


async def test_replaced_successor_counts_as_reuse(api: ApiRig) -> None:
    """Plan Q3: B, replaced by the retry, sent later (even inside the window) revokes the session."""
    a = await api.login()
    b = await _rotated(api, a["refreshToken"])
    c = await _rotated(api, a["refreshToken"])  # the retry replaces B
    assert await _window_open(api, a["refreshToken"])  # B is sent inside A's window: still reuse
    status, problem = await _refresh(api, b["refreshToken"])
    assert (status, problem["code"]) == (401, "UNAUTHENTICATED")
    assert [reason for _, reason in await _sessions(api)] == ["REUSE_DETECTED"]
    assert (await _refresh(api, c["refreshToken"]))[0] == 401  # the retry's token died with the session
    assert (await api.client.get("/v1/me", headers=api.bearer(c))).status_code == 401
    assert len(await _audits(api, REUSED)) == 1 and len(await _audits(api, RETRIED)) == 1


async def test_retry_outside_the_window_is_reuse(api: ApiRig) -> None:
    a = await api.login()
    b = await _rotated(api, a["refreshToken"])
    await age_refresh_tokens(api.engine, 31)  # the rotation was 31 s ago
    assert (await _refresh(api, a["refreshToken"]))[0] == 401
    assert [reason for _, reason in await _sessions(api)] == ["REUSE_DETECTED"]
    assert (await _refresh(api, b["refreshToken"]))[0] == 401  # B died with the family
    assert len(await _audits(api, REUSED)) == 1 and await _audits(api, RETRIED) == []


async def test_used_successor_is_reuse(api: ApiRig) -> None:
    a = await api.login()
    b = await _rotated(api, a["refreshToken"])
    c = await _rotated(api, b["refreshToken"])  # B was used: A's answer wasn't lost after all
    assert (await _refresh(api, a["refreshToken"]))[0] == 401
    assert [reason for _, reason in await _sessions(api)] == ["REUSE_DETECTED"]
    assert (await _refresh(api, c["refreshToken"]))[0] == 401
    assert await _audits(api, RETRIED) == []


async def test_second_retry_is_reuse(api: ApiRig) -> None:
    """Plan Q1: one retry per rotation; A sent a third time revokes the session."""
    a = await api.login()
    await _rotated(api, a["refreshToken"])
    c = await _rotated(api, a["refreshToken"])  # the one retry
    assert (await _refresh(api, a["refreshToken"]))[0] == 401
    assert [reason for _, reason in await _sessions(api)] == ["REUSE_DETECTED"]
    assert (await _refresh(api, c["refreshToken"]))[0] == 401
    assert len(await _audits(api, RETRIED)) == 1 and len(await _audits(api, REUSED)) == 1


async def test_retried_token_has_its_own_window(api: ApiRig) -> None:
    """The retry's token C is a new token: its rotation gets its own window and its own single retry, from C
    only, though A's rotation is long past."""
    a = await api.login()
    await _rotated(api, a["refreshToken"])
    c = await _rotated(api, a["refreshToken"])  # A's one retry
    await age_refresh_tokens(api.engine, 31)  # A's rotation and its retry are 31 s old
    await _rotated(api, c["refreshToken"])  # C rotates; this answer is lost too
    e = await _rotated(api, c["refreshToken"])  # C's own retry
    await api.me(e)
    assert [reason for _, reason in await _sessions(api)] == [None]
    assert len(await _audits(api, RETRIED)) == 2
    assert (await _refresh(api, a["refreshToken"]))[0] == 401  # A is long done: reuse
    assert [reason for _, reason in await _sessions(api)] == ["REUSE_DETECTED"]


async def test_window_zero_keeps_the_strict_rule(strict_api: ApiRig) -> None:
    api = strict_api
    a = await api.login()
    b = await _rotated(api, a["refreshToken"])
    assert (await _refresh(api, a["refreshToken"]))[0] == 401  # at once, as before B16g
    assert [reason for _, reason in await _sessions(api)] == ["REUSE_DETECTED"]
    assert (await _refresh(api, b["refreshToken"]))[0] == 401
    assert await _audits(api, RETRIED) == [] and len(await _audits(api, REUSED)) == 1


async def test_retry_of_an_inactive_account_is_refused_without_revoking(api: ApiRig) -> None:
    a = await api.login()
    await _rotated(api, a["refreshToken"])
    async with api.engine.begin() as conn:
        await conn.execute(text("UPDATE users SET status = 'SUSPENDED'"))
    assert (await _refresh(api, a["refreshToken"]))[0] == 401
    assert [reason for _, reason in await _sessions(api)] == [None]  # USER_INACTIVE: no revocation
    assert await _audits(api, RETRIED) == [] and await _audits(api, REUSED) == []
    async with api.engine.begin() as conn:
        await conn.execute(text("UPDATE users SET status = 'ACTIVE'"))
    await api.me(await _rotated(api, a["refreshToken"]))  # B was left unused: the retry still stands


async def test_retry_past_the_session_max_age_is_refused(api: ApiRig) -> None:
    a = await api.login()
    await _rotated(api, a["refreshToken"])
    async with api.engine.begin() as conn:
        await conn.execute(
            text("UPDATE auth_sessions SET created_at = clock_timestamp() - interval '91 days'")
        )
    assert (await _refresh(api, a["refreshToken"]))[0] == 401
    assert [reason for _, reason in await _sessions(api)] == [None]  # SESSION_TOO_OLD: no revocation
    assert await _audits(api, RETRIED) == []


async def test_two_rotations_in_one_millisecond_fall_back_to_reuse(api: ApiRig) -> None:
    """The same-millisecond guard: A→B and B→C stamped with one `now` make A look linked to C; B, used at
    A's rotation time, is a second candidate, so A is reuse."""
    a = await api.login()
    b = await _rotated(api, a["refreshToken"])
    c = await _rotated(api, b["refreshToken"])
    a_row = await _token_row(api, a["refreshToken"])
    async with api.engine.begin() as conn:
        await conn.execute(
            text("UPDATE refresh_tokens SET used_at = :t WHERE token_hash = :h"),
            {"t": a_row.used_at, "h": refresh_token_hash(b["refreshToken"])},
        )
        await conn.execute(
            text("UPDATE refresh_tokens SET issued_at = :t WHERE token_hash = :h"),
            {"t": a_row.used_at, "h": refresh_token_hash(c["refreshToken"])},
        )
    assert await _window_open(api, a["refreshToken"])  # inside the window: only the guard makes it reuse
    assert (await _refresh(api, a["refreshToken"]))[0] == 401
    assert [reason for _, reason in await _sessions(api)] == ["REUSE_DETECTED"]
    assert (await _refresh(api, c["refreshToken"]))[0] == 401
    assert await _audits(api, RETRIED) == []


async def test_retry_keeps_other_sessions_apart(api: ApiRig) -> None:
    """A retry in one session never touches the user's other session (its tokens aren't candidates)."""
    a = await api.login()
    other = await api.login()
    await _rotated(api, a["refreshToken"])
    await _rotated(api, other["refreshToken"])
    c = await _rotated(api, a["refreshToken"])  # a's retry
    await api.me(c)
    assert [reason for _, reason in await _sessions(api)] == [None, None]
    assert len(await _audits(api, RETRIED)) == 1

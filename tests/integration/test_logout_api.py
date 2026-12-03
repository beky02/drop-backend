"""B16 (spec 5): `POST /auth/logout` ends one session; a used token ends its family; unknown is 204 too.
B16g: an old copy inside the lost-answer window ends the session as a plain logout."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text

from tests._api import ApiRig, age_refresh_tokens

pytestmark = pytest.mark.slow


async def _logout(api: ApiRig, token: str) -> int:
    return (await api.client.post("/v1/auth/logout", json={"refreshToken": token})).status_code


async def _refresh(api: ApiRig, token: str) -> tuple[int, Any]:
    resp = await api.client.post("/v1/auth/refresh", json={"refreshToken": token})
    return resp.status_code, resp.json()


async def _reasons(api: ApiRig) -> list[str | None]:
    async with api.engine.connect() as conn:
        return list(
            (await conn.execute(text("SELECT revoke_reason FROM auth_sessions ORDER BY id"))).scalars()
        )


async def _audit_count(api: ApiRig, action: str) -> int:
    async with api.engine.connect() as conn:
        return int(
            (
                await conn.execute(text("SELECT count(*) FROM audit_log WHERE action = :a"), {"a": action})
            ).scalar_one()
        )


async def test_logout_ends_the_family(api: ApiRig) -> None:
    session = await api.login()
    assert await _logout(api, session["refreshToken"]) == 204
    assert (await _refresh(api, session["refreshToken"]))[0] == 401
    assert (
        await api.client.get("/v1/me", headers=api.bearer(session))
    ).status_code == 401  # its access token too
    assert await _reasons(api) == ["LOGOUT"]
    assert await _logout(api, session["refreshToken"]) == 204  # again: nothing to end, still 204
    assert await _reasons(api) == ["LOGOUT"]


async def test_logout_with_used_token_ends_family(api: ApiRig) -> None:
    """Logging out with an old copy still ends a session someone else refreshed (as reuse detection does)."""
    first = await api.login()
    status, rotated = await _refresh(api, first["refreshToken"])
    assert status == 200
    await age_refresh_tokens(api.engine)  # outside B16g's lost-answer window
    assert await _logout(api, first["refreshToken"]) == 204
    assert (await _refresh(api, rotated["refreshToken"]))[0] == 401
    assert await _reasons(api) == ["REUSE_DETECTED"]
    assert await _audit_count(api, "auth.refresh_reuse_detected") == 1


async def test_logout_with_the_previous_token_inside_the_window_is_a_logout(api: ApiRig) -> None:
    """B16g plan Q2: the client lost a refresh answer and logs out with the token it still holds, where a
    refresh would accept the retry: the session ends as LOGOUT, with no reuse alarm."""
    first = await api.login()
    status, rotated = await _refresh(api, first["refreshToken"])  # the lost answer
    assert status == 200
    assert await _logout(api, first["refreshToken"]) == 204
    assert await _reasons(api) == ["LOGOUT"]
    assert (await _refresh(api, rotated["refreshToken"]))[0] == 401
    assert (await _refresh(api, first["refreshToken"]))[0] == 401
    assert await _reasons(api) == ["LOGOUT"]  # nothing after the logout re-labels it
    assert await _audit_count(api, "auth.refresh_reuse_detected") == 0
    assert await _audit_count(api, "auth.refresh_retried") == 0


async def test_logout_after_the_one_retry_is_reuse(api: ApiRig) -> None:
    """B16g: once the retry was taken, the old token is done: its logout ends the family as reuse."""
    first = await api.login()
    await _refresh(api, first["refreshToken"])
    status, retried = await _refresh(api, first["refreshToken"])  # the one retry
    assert status == 200
    assert await _logout(api, first["refreshToken"]) == 204
    assert await _reasons(api) == ["REUSE_DETECTED"]
    assert (await _refresh(api, retried["refreshToken"]))[0] == 401


@pytest.mark.parametrize("token", ["not-a-token", "x" * 512])
async def test_logout_unknown_token_is_204(api: ApiRig, token: str) -> None:
    other = await api.login()
    assert await _logout(api, token) == 204
    assert await _reasons(api) == [None]  # nobody else's session ended
    assert (await _refresh(api, other["refreshToken"]))[0] == 200


@pytest.mark.parametrize(
    "body", [{}, {"refreshToken": ""}, {"refresh_token": "x"}, {"refreshToken": "x", "y": 1}]
)
async def test_logout_body_is_exact(api: ApiRig, body: dict[str, object]) -> None:
    assert (await api.client.post("/v1/auth/logout", json=body)).status_code == 422


async def test_logout_per_ip_limit(api: ApiRig) -> None:
    for _ in range(api.settings.rate_limit_logout_ip_count):
        assert await _logout(api, "unknown") == 204
    resp = await api.client.post("/v1/auth/logout", json={"refreshToken": "unknown"})
    assert resp.status_code == 429 and resp.json()["code"] == "RATE_LIMITED"

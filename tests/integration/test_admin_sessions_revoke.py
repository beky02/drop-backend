"""B16d (plan §2 criterion 4, §3.2): `POST /admin/users/{userId}/sessions/revoke`, support's revoke of every
session of a user (a lost phone). SUPPORT and OPS only, one admin, audited with the reason and the count.

The accounts: telebirr logins of `tests/_api.py`'s number (each login is a session of one account) and a
phone login of the same account (`api.phone_session()`). The gateway's session check is called, never waited
for; the socket test's waits are the gateway helpers' hang guards (`tests/meta/timed_in_verify.py`, B13a).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import jwt
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.auth.interface import live_sessions
from tests._api import ApiRig, start_api, stop_api
from tests._db import DbUrls
from tests._gateway import running_gateway
from tests._keys import KeySet
from tools.admin_token import DEV_ADMIN_ID

pytestmark = pytest.mark.slow

WHY = "lost phone, reported by the owner"
OTHER = "251912000777"


def _path(user_id: uuid.UUID | str) -> str:
    return f"/v1/admin/users/{user_id}/sessions/revoke"


async def _revoke(
    api: ApiRig,
    user_id: uuid.UUID | str,
    *,
    role: str = "SUPPORT",
    key: uuid.UUID | None = None,
    reason: str = WHY,
    sub: uuid.UUID = DEV_ADMIN_ID,
) -> httpx.Response:
    return await api.client.post(
        _path(user_id), json={"reason": reason}, headers=api.admin_headers(role, key=key, sub=sub)
    )


async def _audit(api: ApiRig) -> list[Any]:
    async with api.engine.connect() as conn:
        sql = text(
            "SELECT actor_type, actor_id, entity, entity_id, data FROM audit_log "
            "WHERE action = 'user.sessions_revoked' ORDER BY id"
        )
        return list((await conn.execute(sql)).all())


async def _sessions(api: ApiRig, user_id: uuid.UUID) -> list[Any]:
    async with api.engine.connect() as conn:
        sql = text(
            "SELECT id, revoked_at, revoke_reason FROM auth_sessions "
            "WHERE user_id = :u ORDER BY created_at, id"
        )
        return list((await conn.execute(sql, {"u": user_id})).all())


def _session_id(session: dict[str, Any]) -> uuid.UUID:
    return uuid.UUID(jwt.decode(session["accessToken"], options={"verify_signature": False})["sid"])


async def _three_sessions(api: ApiRig) -> tuple[uuid.UUID, list[dict[str, Any]]]:
    """One account with three live sessions: two telebirr logins and a phone login."""
    first = await api.consented_session()
    second = await api.login()
    third = await api.phone_session()
    user_id = await api.user_id(first)
    return user_id, [first, second, third]


async def _refresh(api: ApiRig, session: dict[str, Any]) -> httpx.Response:
    return await api.client.post("/v1/auth/refresh", json={"refreshToken": session["refreshToken"]})


# ---------------------------------------------------------------- the revoke
@pytest.mark.parametrize("role", ["SUPPORT", "OPS"])
async def test_revoke_ends_every_session_and_audits(api: ApiRig, role: str) -> None:
    user_id, _ = await _three_sessions(api)
    other = await api.login(OTHER)  # another user's session: untouched
    resp = await _revoke(api, user_id, role=role)
    assert resp.status_code == 204, resp.text
    assert resp.content == b""
    rows = await _sessions(api, user_id)
    assert len(rows) == 3
    assert all(r.revoked_at is not None and r.revoke_reason == "ADMIN" for r in rows)
    [audit] = await _audit(api)
    assert (audit.actor_type, audit.actor_id, audit.entity, audit.entity_id) == (
        "ADMIN",
        DEV_ADMIN_ID,
        "user",
        user_id,
    )
    assert audit.data == {"reason": WHY, "sessions": 3}
    assert (await api.client.get("/v1/me", headers=api.bearer(other))).status_code == 200


async def test_every_token_of_the_user_fails_afterwards(api: ApiRig) -> None:
    user_id, sessions = await _three_sessions(api)
    assert (await _revoke(api, user_id)).status_code == 204
    for session in sessions:
        me = await api.client.get("/v1/me", headers=api.bearer(session))
        assert me.status_code == 401 and me.json()["code"] == "UNAUTHENTICATED"
        refreshed = await _refresh(api, session)
        assert refreshed.status_code == 401, refreshed.text
        ticket = await api.client.post("/v1/live/ticket", headers=api.bearer(session))
        assert ticket.status_code == 401
    rows = await _sessions(api, user_id)
    assert [r.revoke_reason for r in rows] == ["ADMIN"] * 3  # the refreshes changed no reason


async def test_a_rotated_token_dies_with_its_session(api: ApiRig) -> None:
    """A refresh before the revoke rotates the token inside the same session: the new one fails too."""
    session = await api.consented_session()
    user_id = await api.user_id(session)
    rotated = await _refresh(api, session)
    assert rotated.status_code == 200
    assert (await _revoke(api, user_id)).status_code == 204
    assert (await _refresh(api, rotated.json())).status_code == 401
    assert (await api.client.get("/v1/me", headers=api.bearer(rotated.json()))).status_code == 401


async def test_the_gateways_session_check_drops_them(api: ApiRig) -> None:
    """What the gateway's connect and recheck read (`live_sessions`): none of the user's sessions after."""
    user_id, sessions = await _three_sessions(api)
    pairs = {(_session_id(s), user_id) for s in sessions}
    async with api.engine.connect() as conn:
        before = await live_sessions(conn, pairs, max_age_s=api.settings.session_max_age_s)
    assert before == {sid for sid, _ in pairs}
    assert (await _revoke(api, user_id)).status_code == 204
    async with api.engine.connect() as conn:
        assert await live_sessions(conn, pairs, max_age_s=api.settings.session_max_age_s) == set()


async def test_nothing_to_revoke_is_204_and_audited(api: ApiRig) -> None:
    session = await api.consented_session()
    user_id = await api.user_id(session)
    assert (await _revoke(api, user_id)).status_code == 204
    again = await _revoke(api, user_id)  # another key: nothing live now
    assert again.status_code == 204
    assert [a.data["sessions"] for a in await _audit(api)] == [1, 0]


async def test_a_user_with_no_session_at_all_is_204(api: ApiRig) -> None:
    async with api.engine.begin() as conn:
        user_id = uuid.uuid4()
        await conn.execute(
            text(
                "INSERT INTO users (id, msisdn, handle, kyc_level) "
                "VALUES (:id, '+251912000888', 'Nobody_1', 0)"
            ),
            {"id": user_id},
        )
    assert (await _revoke(api, user_id)).status_code == 204
    assert [a.data["sessions"] for a in await _audit(api)] == [0]


async def test_a_suspended_users_sessions_are_revoked_too(api: ApiRig) -> None:
    session = await api.consented_session()
    user_id = await api.user_id(session)
    async with api.engine.begin() as conn:
        await conn.execute(text("UPDATE users SET status = 'SUSPENDED' WHERE id = :u"), {"u": user_id})
    assert (await _revoke(api, user_id)).status_code == 204
    assert [r.revoke_reason for r in await _sessions(api, user_id)] == ["ADMIN"]


async def test_a_login_after_the_revoke_keeps_its_session(api: ApiRig) -> None:
    """The contract's "a sign-in that completes after the revoke keeps its new session (revoke again)"."""
    session = await api.consented_session()
    user_id = await api.user_id(session)
    assert (await _revoke(api, user_id)).status_code == 204
    fresh = await api.login()
    assert (await api.client.get("/v1/me", headers=api.bearer(fresh))).status_code == 200


# ---------------------------------------------------------------- the key
async def test_replay_returns_the_stored_204_and_changes_nothing(api: ApiRig) -> None:
    session = await api.consented_session()
    user_id = await api.user_id(session)
    key = uuid.uuid4()
    assert (await _revoke(api, user_id, key=key)).status_code == 204
    fresh = await api.login()  # made after the first call: a replay doesn't end it
    replayed = await _revoke(api, user_id, key=key)
    assert replayed.status_code == 204 and replayed.content == b""
    assert (await api.client.get("/v1/me", headers=api.bearer(fresh))).status_code == 200
    assert len(await _audit(api)) == 1


async def test_same_key_other_reason_is_422(api: ApiRig) -> None:
    user_id = await api.user_id(await api.consented_session())
    key = uuid.uuid4()
    assert (await _revoke(api, user_id, key=key)).status_code == 204
    reused = await _revoke(api, user_id, key=key, reason="another reason entirely")
    assert reused.status_code == 422 and reused.json()["code"] == "VALIDATION"


async def test_same_key_other_user_is_422(api: ApiRig) -> None:
    user_id = await api.user_id(await api.consented_session())
    other_id = await api.user_id(await api.login(OTHER))
    key = uuid.uuid4()
    assert (await _revoke(api, user_id, key=key)).status_code == 204
    reused = await _revoke(api, other_id, key=key)
    assert reused.status_code == 422
    assert [r.revoked_at for r in await _sessions(api, other_id)] == [None]


async def test_the_key_is_per_admin(api: ApiRig) -> None:
    """Admin keys are scoped to the admin (`sub`): another admin's same key is a request of its own."""
    user_id = await api.user_id(await api.consented_session())
    key = uuid.uuid4()
    assert (await _revoke(api, user_id, key=key)).status_code == 204
    assert (await _revoke(api, user_id, key=key, sub=uuid.uuid4(), role="OPS")).status_code == 204
    assert len(await _audit(api)) == 2


async def test_without_a_key_is_422(api: ApiRig) -> None:
    user_id = await api.user_id(await api.consented_session())
    headers = api.admin_headers("SUPPORT")
    del headers["Idempotency-Key"]
    resp = await api.client.post(_path(user_id), json={"reason": WHY}, headers=headers)
    assert resp.status_code == 422
    assert [r.revoked_at for r in await _sessions(api, user_id)] == [None]


# ---------------------------------------------------------------- refusals
async def test_roles(api: ApiRig) -> None:
    session = await api.consented_session()
    user_id = await api.user_id(session)
    for role in ("ADMIN", "FINANCE", "COMPLIANCE"):
        refused = await _revoke(api, user_id, role=role)
        assert refused.status_code == 403 and refused.json()["code"] == "FORBIDDEN", role
    as_user = await api.client.post(_path(user_id), json={"reason": WHY}, headers=api.write_headers(session))
    assert as_user.status_code == 401
    bare = await api.client.post(
        _path(user_id), json={"reason": WHY}, headers={"Idempotency-Key": str(uuid.uuid4())}
    )
    assert bare.status_code == 401
    assert [r.revoked_at for r in await _sessions(api, user_id)] == [None]
    assert await _audit(api) == []


async def test_unknown_user_is_404_nothing_stored(api: ApiRig) -> None:
    key = uuid.uuid4()
    missing = uuid.uuid4()
    resp = await _revoke(api, missing, key=key)
    assert resp.status_code == 404 and resp.json()["code"] == "NOT_FOUND"
    async with api.engine.connect() as conn:
        stored = (await conn.execute(text("SELECT count(*) FROM admin_idempotency_keys"))).scalar_one()
    assert stored == 0 and await _audit(api) == []


@pytest.mark.parametrize("user_id", ["not-a-uuid", "123", "0190c5a0-0000-7000-8000"])
async def test_a_user_id_that_is_not_a_uuid_is_422(api: ApiRig, user_id: str) -> None:
    resp = await _revoke(api, user_id)
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION"


@pytest.mark.parametrize(
    "body",
    [
        {"reason": "call me on 0912345678"},  # personal data in the audit
        {"reason": "abcd"},
        {"reason": "x" * 501},
        {"reason": 12345},
        {},
        {"reason": WHY, "userId": "x"},
    ],
)
async def test_bad_bodies_are_422(api: ApiRig, body: dict[str, Any]) -> None:
    session = await api.consented_session()
    user_id = await api.user_id(session)
    resp = await api.client.post(_path(user_id), json=body, headers=api.admin_headers("SUPPORT"))
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION"
    assert "0912345678" not in resp.text
    assert [r.revoked_at for r in await _sessions(api, user_id)] == [None]


# ---------------------------------------------------------------- the socket (4401)
@pytest.fixture
async def rig_with_redis(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> AsyncIterator[tuple[ApiRig, DbUrls, str]]:
    api, lifespan = await start_api(app_engine, telebirr_keys, clean_db, redis_url)
    try:
        yield api, clean_db, redis_url
    finally:
        await stop_api(api, lifespan)


async def test_the_users_socket_closes_4401_at_the_next_check(
    rig_with_redis: tuple[ApiRig, DbUrls, str],
) -> None:
    """The gateway's own check (`recheck_sessions`, every `GATEWAY_SESSION_RECHECK_S`) is called here, not
    waited for; another user's socket stays open."""
    api, urls, redis_url = rig_with_redis
    async with running_gateway(urls, redis_url, gateway_session_recheck_s=3600) as gw:
        session = await api.consented_session()
        user_id = await api.user_id(session)
        ticket = (await api.client.post("/v1/live/ticket", headers=api.bearer(session))).json()["ticket"]
        mine = await gw.client(ticket=ticket)
        other_session = await api.login(OTHER)
        other_ticket = (await api.client.post("/v1/live/ticket", headers=api.bearer(other_session))).json()
        theirs = await gw.client(ticket=other_ticket["ticket"])
        for live in (mine, theirs):
            await live.send({"type": "ping", "t0": 1})
            await live.wait_for(lambda m: m["type"] == "pong")
        assert await gw.hub.recheck_sessions() == 0
        spare = (await api.client.post("/v1/live/ticket", headers=api.bearer(session))).json()["ticket"]
        assert (await _revoke(api, user_id)).status_code == 204
        assert await gw.hub.recheck_sessions() == 1
        assert await mine.wait_closed() == 4401
        await theirs.send({"type": "ping", "t0": 2})
        await theirs.wait_for(lambda m: m["type"] == "pong")
        # a ticket minted before the revoke and redeemed after it is refused at connect
        late = await gw.client(ticket=spare)
        assert await late.wait_closed() == 4401

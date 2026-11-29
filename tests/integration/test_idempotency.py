"""Idempotency-Key on B04 writes: same key + same request → stored response; different request → 422.

B21h (BACKLOG row 3, B21e concurrency-clock NIT 7): `store()`'s `ON CONFLICT DO NOTHING` → 422 net, tested
directly. No route reaches it since B21e (every writer holds the key's lock first, so a second writer with the
key answers 503 before it stores), so it is called here as a route that didn't hold the key would: under a key
another transaction stored before, or stores while this one waits on the key's unique index.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.shared.db import tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.idempotency import Scope, request_hash, store
from app.shared.ids import uuid7
from tests._api import CONSENT_VERSION, ApiRig

pytestmark = pytest.mark.slow

CASES: list[tuple[str, str, dict[str, Any], dict[str, Any]]] = [
    ("PATCH", "/v1/me/preferences", {"locale": "en"}, {"locale": "om"}),
    ("PUT", "/v1/me/limits", {"dailyLimitSantim": 10_000}, {"dailyLimitSantim": 9_000}),
    ("POST", "/v1/me/break", {"duration": "24h"}, {"duration": "7d"}),
]


async def _rows(api: ApiRig, table: str) -> int:
    async with api.engine.connect() as conn:
        return int((await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one())


@pytest.mark.parametrize(("method", "path", "body", "other"), CASES, ids=[c[1] for c in CASES])
async def test_replay_returns_stored_response(
    api: ApiRig, method: str, path: str, body: dict[str, Any], other: dict[str, Any]
) -> None:
    session = await api.consented_session()
    key = uuid.uuid4()
    first = await api.client.request(method, path, json=body, headers=api.write_headers(session, key))
    audits = await _rows(api, "audit_log")
    again = await api.client.request(method, path, json=body, headers=api.write_headers(session, key))
    assert (again.status_code, again.json()) == (first.status_code, first.json())
    assert await _rows(api, "audit_log") == audits  # nothing done twice
    different = await api.client.request(method, path, json=other, headers=api.write_headers(session, key))
    assert (different.status_code, different.json()["code"]) == (422, "VALIDATION")


async def test_same_key_on_another_route_is_refused(api: ApiRig) -> None:
    session = await api.consented_session()
    key = uuid.uuid4()
    await api.client.put(
        "/v1/me/limits", json={"dailyLimitSantim": 1}, headers=api.write_headers(session, key)
    )
    resp = await api.client.post(
        "/v1/me/break", json={"duration": "24h"}, headers=api.write_headers(session, key)
    )
    assert resp.status_code == 422


async def test_keys_are_per_user(api: ApiRig) -> None:
    alice = await api.consented_session("251911111111")
    bob = await api.consented_session("251922222222")
    key = uuid.uuid4()
    for session in (alice, bob):
        resp = await api.client.put(
            "/v1/me/limits", json={"dailyLimitSantim": 5}, headers=api.write_headers(session, key)
        )
        assert resp.status_code == 200
    assert (await api.me(bob))["limits"]["dailyLimitSantim"] == 5


async def test_consent_replay(api: ApiRig) -> None:
    session = await api.login()
    key = uuid.uuid4()
    for _ in range(2):
        resp = await api.client.post(
            "/v1/me/consent",
            json={"version": CONSENT_VERSION, "isAdult": True},
            headers=api.write_headers(session, key),
        )
        assert resp.status_code == 204 and resp.content == b""
    assert await _rows(api, "idempotency_keys") == 1


@pytest.mark.parametrize("key", [None, "not-a-uuid", ""])
async def test_missing_or_bad_key_422(api: ApiRig, key: str | None) -> None:
    session = await api.consented_session()
    headers = api.bearer(session) | ({} if key is None else {"Idempotency-Key": key})
    resp = await api.client.put("/v1/me/limits", json={"dailyLimitSantim": 1}, headers=headers)
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION")


# ---------------------------------------------------------------- B21h: store()'s net
_TABLE: dict[Scope, tuple[str, str]] = {
    "user": ("idempotency_keys", "user_id"),
    "admin": ("admin_idempotency_keys", "admin_id"),
}


async def _stored(engine: AsyncEngine, scope: Scope, owner: uuid.UUID, key: str) -> list[Any]:
    table, column = _TABLE[scope]
    async with engine.connect() as conn:
        sql = f"SELECT response_json FROM {table} WHERE {column} = :o AND key = :k"  # two fixed names
        return list((await conn.execute(text(sql), {"o": owner, "k": key})).scalars().all())


async def _until_waiting(engine: AsyncEngine, first_pid: int) -> None:
    """A wait the first one's transaction blocks (concurrency NIT 1: never another backend's)."""
    for _ in range(100):  # the insert's wait on the unique index is bounded by the 2 s lock_timeout
        async with engine.connect() as probe:
            waiting = (
                await probe.execute(
                    text(
                        "SELECT count(*) FROM pg_locks WHERE NOT granted "
                        "AND CAST(:b AS int) = ANY(pg_blocking_pids(pid))"
                    ),
                    {"b": first_pid},
                )
            ).scalar_one()
        if waiting:
            return
        await asyncio.sleep(0.01)
    pytest.fail("the second store never waited on the first one's row")


@pytest.mark.parametrize("scope", ["user", "admin"])
@pytest.mark.parametrize("when", ["before", "meanwhile"])
async def test_store_under_a_key_stored_by_another_request_is_422(
    api: ApiRig, scope: Scope, when: str
) -> None:
    owner = await api.user_id(await api.consented_session()) if scope == "user" else uuid7()
    key, marker = str(uuid.uuid4()), str(uuid.uuid4())
    req = request_hash("POST", "/test/b21h", {"n": 1})

    async def second() -> None:
        async with tx(api.engine) as conn:  # never takes the key's lock, as no route does since B21e
            await store(conn, owner, marker, req, 200, {"second": "marker"}, scope=scope)
            await store(conn, owner, key, req, 200, {"second": True}, scope=scope)

    async with api.engine.connect() as first:
        first_pid = int((await first.execute(text("SELECT pg_backend_pid()"))).scalar_one())
        await store(first, owner, key, req, 200, {"first": True}, scope=scope)
        if when == "before":
            await first.commit()
            racing = asyncio.create_task(second())
        else:  # stored, not committed: the second's insert waits on the key's unique index entry
            racing = asyncio.create_task(second())
            await _until_waiting(api.engine, first_pid)
            await first.commit()
        with pytest.raises(ProblemError) as lost:
            await racing
    assert (lost.value.status, lost.value.code) == (422, ErrorCode.VALIDATION)  # the net: never a 500
    assert await _stored(api.engine, scope, owner, key) == [{"first": True}]  # the first's answer stays
    assert await _stored(api.engine, scope, owner, marker) == []  # the loser's transaction rolled back

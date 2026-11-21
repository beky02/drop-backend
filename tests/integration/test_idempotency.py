"""Idempotency-Key on B04 writes: same key + same request → stored response; different request → 422."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text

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

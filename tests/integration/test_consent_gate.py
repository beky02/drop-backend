"""B04 criterion 2: write endpoints before consent → 403 `CONSENT_REQUIRED` (plan D3)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text

from tests._api import CONSENT_VERSION, ApiRig
from tests._bidders import snapshot_counts

pytestmark = pytest.mark.slow

WRITES: list[tuple[str, str, dict[str, Any]]] = [
    ("PATCH", "/v1/me/preferences", {"locale": "en"}),
    ("PUT", "/v1/me/limits", {"dailyLimitSantim": 10_000}),
    ("POST", "/v1/me/break", {"duration": "24h"}),
]


@pytest.mark.parametrize(("method", "path", "body"), WRITES, ids=[f"{m} {p}" for m, p, _ in WRITES])
async def test_writes_before_consent_403(api: ApiRig, method: str, path: str, body: dict[str, Any]) -> None:
    session = await api.login()
    resp = await api.client.request(method, path, json=body, headers=api.write_headers(session))
    assert resp.status_code == 403
    assert resp.headers["content-type"] == "application/problem+json"
    assert resp.json()["code"] == "CONSENT_REQUIRED"
    async with api.engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM user_limits"))).scalar_one() == 0
        assert (await conn.execute(text("SELECT count(*) FROM idempotency_keys"))).scalar_one() == 0


async def test_reads_allowed_before_consent(api: ApiRig) -> None:
    session = await api.login()
    assert (await api.me(session))["consentVersion"] is None


@pytest.mark.parametrize(("method", "path", "body"), WRITES, ids=[f"{m} {p}" for m, p, _ in WRITES])
async def test_consent_then_writes_ok(api: ApiRig, method: str, path: str, body: dict[str, Any]) -> None:
    session = await api.consented_session()
    resp = await api.client.request(method, path, json=body, headers=api.write_headers(session))
    assert resp.status_code == 200, resp.text
    me = await api.me(session)
    assert me["consentVersion"] == CONSENT_VERSION


async def test_consent_is_recorded_once_and_audited(api: ApiRig) -> None:
    session = await api.login()
    await api.consent(session)
    await api.consent(session)  # same version again, new key: 204, nothing new
    async with api.engine.connect() as conn:
        row = (await conn.execute(text("SELECT consent_version, consent_at FROM users"))).one()
        audits = (
            await conn.execute(text("SELECT count(*) FROM audit_log WHERE action = 'user.consent_accepted'"))
        ).scalar_one()
    assert row.consent_version == CONSENT_VERSION and row.consent_at is not None
    assert audits == 1


async def test_old_consent_version_is_required_again(api: ApiRig) -> None:
    session = await api.consented_session()
    async with api.engine.begin() as conn:
        await conn.execute(text("UPDATE users SET consent_version = '2025-01-01'"))
    resp = await api.client.put(
        "/v1/me/limits", json={"dailyLimitSantim": 1}, headers=api.write_headers(session)
    )
    assert resp.json()["code"] == "CONSENT_REQUIRED"
    assert (await api.login())["consentRequired"] is True


@pytest.mark.parametrize(
    "body",
    [
        {"version": "2025-01-01", "isAdult": True},  # not the current rules
        {"version": CONSENT_VERSION, "isAdult": False},
        {"version": CONSENT_VERSION},
        {"version": CONSENT_VERSION, "isAdult": "true"},  # strict: no string booleans
        {"version": CONSENT_VERSION, "isAdult": 1},  # B22g: 1 and 1.0 equal True in Python, not in JSON
        {"version": CONSENT_VERSION, "isAdult": 1.0},
        {"version": "", "isAdult": True},
    ],
)
async def test_consent_wrong_body_422(api: ApiRig, body: dict[str, Any]) -> None:
    session = await api.login()
    before = await snapshot_counts(api.engine)
    key = uuid.uuid4()
    resp = await api.client.post("/v1/me/consent", json=body, headers=api.write_headers(session, key))
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION")
    assert (await api.me(session))["consentVersion"] is None
    assert await snapshot_counts(api.engine) == before  # no idempotency row, no audit row (B22g)
    good = {"version": CONSENT_VERSION, "isAdult": True}  # the same key takes a good body: nothing was kept
    again = await api.client.post("/v1/me/consent", json=good, headers=api.write_headers(session, key))
    assert again.status_code == 204, again.text


async def test_consent_requires_session(api: ApiRig) -> None:
    resp = await api.client.post(
        "/v1/me/consent",
        json={"version": CONSENT_VERSION, "isAdult": True},
        headers={"Idempotency-Key": "0193a3f0-0000-7000-8000-000000000000"},
    )
    assert resp.status_code == 401

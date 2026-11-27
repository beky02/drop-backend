"""B16a (plan §2 criteria 4–6, §3.4): `POST /admin/users/{userId}/test-credit` and `POST /admin/users/search`,
OPS and FINANCE only, one admin, audited; and `make test-credit` driven through them.

The accounts: a telebirr login (`api.consented_session()`, balance 0) for the credit, its number
(`tests/_api.py` `E164`) for the search. Limits are counted, never timed (B13a).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.money import BALANCE_CAP_SANTIM
from app.shared.config import Settings
from tests._api import E164, ApiRig, start_api, stop_api
from tests._db import DbUrls
from tests._keys import KeySet
from tools.admin_token import DEV_ADMIN_ID, mint_admin_token
from tools.demo_credit import REASON, credit_by_phone

pytestmark = pytest.mark.slow

SEARCH = "/v1/admin/users/search"
WHY = "demo account for the pilot"


def _credit_path(user_id: uuid.UUID | str) -> str:
    return f"/v1/admin/users/{user_id}/test-credit"


@pytest.fixture
def make_rig(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> Callable[..., Any]:
    @asynccontextmanager
    async def build(**overrides: Any) -> AsyncIterator[ApiRig]:
        rig, lifespan = await start_api(app_engine, telebirr_keys, clean_db, redis_url, **overrides)
        try:
            yield rig
        finally:
            await stop_api(rig, lifespan)

    return build


@pytest.fixture
async def production_database(migrator_engine: AsyncEngine) -> AsyncIterator[None]:
    """The database says production while the process says test (start-up refuses this; made after it)."""
    async with migrator_engine.begin() as conn:
        await conn.execute(text("UPDATE deployment SET env = 'production'"))
    try:
        yield
    finally:
        async with migrator_engine.begin() as conn:
            await conn.execute(text("DELETE FROM deployment"))
            await conn.execute(text("INSERT INTO deployment (env) VALUES ('test')"))


async def _credit(
    api: ApiRig,
    user_id: uuid.UUID | str,
    amount: int = 5000,
    *,
    role: str = "OPS",
    key: uuid.UUID | None = None,
    reason: str = WHY,
    sub: uuid.UUID = DEV_ADMIN_ID,
) -> httpx.Response:
    return await api.client.post(
        _credit_path(user_id),
        json={"amountSantim": amount, "reason": reason},
        headers=api.admin_headers(role, key=key, sub=sub),
    )


async def _search(
    api: ApiRig, phone: str = E164, *, role: str = "OPS", reason: str = WHY, sub: uuid.UUID = DEV_ADMIN_ID
) -> httpx.Response:
    headers = api.admin_headers(role, sub=sub)
    del headers["Idempotency-Key"]  # a read: none needed
    return await api.client.post(SEARCH, json={"phone": phone, "reason": reason}, headers=headers)


async def _audit(api: ApiRig, action: str) -> list[Any]:
    async with api.engine.connect() as conn:
        sql = text(
            "SELECT actor_type, actor_id, entity, entity_id, data FROM audit_log "
            "WHERE action = :a ORDER BY id"
        )
        return list((await conn.execute(sql, {"a": action})).all())


async def _ledger(api: ApiRig, user_id: uuid.UUID) -> list[Any]:
    async with api.engine.connect() as conn:
        sql = text("SELECT * FROM ledger_entries WHERE user_id = :u ORDER BY wallet_version")
        return list((await conn.execute(sql, {"u": user_id})).all())


async def _account(api: ApiRig) -> uuid.UUID:
    """A telebirr login's account (number `E164`, balance 0)."""
    return await api.user_id(await api.consented_session())


# ---------------------------------------------------------------- the test credit
async def test_credit_books_demo_money_and_audits(api: ApiRig) -> None:
    user_id = await _account(api)
    resp = await _credit(api, user_id, 25_000)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) == {"entryId", "balanceAfterSantim"} and body["balanceAfterSantim"] == 25_000
    [entry] = await _ledger(api, user_id)
    assert (entry.id, entry.type, entry.amount_santim, entry.ref_type) == (
        uuid.UUID(body["entryId"]),
        "TEST_CREDIT",
        25_000,
        "TEST",
    )
    assert entry.idempotency_key == f"test-credit:{entry.ref_id}"  # a server key, never the client's
    [audit] = await _audit(api, "user.test_credited")
    assert (audit.actor_type, audit.actor_id, audit.entity, audit.entity_id) == (
        "ADMIN",
        DEV_ADMIN_ID,
        "user",
        user_id,
    )
    assert audit.data == {
        "amountSantim": 25_000,
        "entryId": body["entryId"],
        "balanceAfterSantim": 25_000,
        "reason": WHY,
    }
    session = await api.consented_session()
    ledger = (await api.client.get("/v1/wallet/ledger", headers=api.bearer(session))).json()["items"]
    assert [i["label"] for i in ledger] == ["Demo money"]


async def test_credit_replay_returns_the_stored_answer(api: ApiRig) -> None:
    user_id, key = await _account(api), uuid.uuid4()
    first = await _credit(api, user_id, 5000, key=key)
    again = await _credit(api, user_id, 5000, key=key)
    assert (first.status_code, again.status_code) == (200, 200)
    assert again.json() == first.json()
    assert len(await _ledger(api, user_id)) == 1 and len(await _audit(api, "user.test_credited")) == 1
    other_admin = await _credit(api, user_id, 5000, key=key, sub=uuid.uuid4())  # keys are per admin
    assert other_admin.status_code == 200 and other_admin.json()["balanceAfterSantim"] == 10_000


async def test_credit_same_key_other_body_is_422(api: ApiRig) -> None:
    user_id, key = await _account(api), uuid.uuid4()
    assert (await _credit(api, user_id, 5000, key=key)).status_code == 200
    other = await _credit(api, user_id, 6000, key=key)
    assert other.status_code == 422 and other.json()["code"] == "VALIDATION"
    assert len(await _ledger(api, user_id)) == 1


async def test_credit_same_key_same_body_other_user_is_422(api: ApiRig) -> None:
    """The stored answer is bound to the user in the path: a key reused for another account never replays the
    first account's 200 (a false success with nothing credited)."""
    first, key = await _account(api), uuid.uuid4()
    other = await api.user_id(await api.consented_session("251912000123"))
    assert (await _credit(api, first, 5000, key=key)).status_code == 200
    reused = await _credit(api, other, 5000, key=key)
    assert reused.status_code == 422 and reused.json()["code"] == "VALIDATION"
    assert await _ledger(api, other) == []


async def test_credit_over_the_cap_is_409_nothing_written(api: ApiRig) -> None:
    user_id, key = await _account(api), uuid.uuid4()
    assert (await _credit(api, user_id, BALANCE_CAP_SANTIM - 100)).status_code == 200
    over = await _credit(api, user_id, 200, key=key)
    assert over.status_code == 409 and over.json()["code"] == "BALANCE_CAP"
    assert len(await _ledger(api, user_id)) == 1 and len(await _audit(api, "user.test_credited")) == 1
    exact = await _credit(api, user_id, 100, key=key)  # nothing was stored: the key is evaluated afresh
    assert exact.status_code == 200 and exact.json()["balanceAfterSantim"] == BALANCE_CAP_SANTIM


async def test_credit_to_a_fresh_signup_is_409_at_the_cap(api: ApiRig) -> None:
    """The owner confirmed (plan §6): a new phone account starts at the ETB 1,000 cap (O11)."""
    from tests._signup import signup, signup_body, signup_token

    session = (await signup(api, signup_body(await signup_token(api)))).json()
    resp = await _credit(api, await api.user_id(session), 100)
    assert resp.status_code == 409 and resp.json()["code"] == "BALANCE_CAP"


async def test_credit_unknown_user_is_404(api: ApiRig) -> None:
    resp = await _credit(api, uuid.uuid4())
    assert resp.status_code == 404 and resp.json()["code"] == "NOT_FOUND"
    async with api.engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM wallets"))).scalar_one() == 0


async def test_credit_roles(api: ApiRig) -> None:
    user_id = await _account(api)
    for role in ("OPS", "FINANCE"):
        assert (await _credit(api, user_id, 100, role=role)).status_code == 200, role
    for role in ("ADMIN", "SUPPORT", "COMPLIANCE"):
        refused = await _credit(api, user_id, 100, role=role)
        assert refused.status_code == 403 and refused.json()["code"] == "FORBIDDEN", role
    session = await api.consented_session()
    as_user = await api.client.post(
        _credit_path(user_id), json={"amountSantim": 100, "reason": WHY}, headers=api.write_headers(session)
    )
    assert as_user.status_code == 401
    bare = await api.client.post(_credit_path(user_id), json={"amountSantim": 100, "reason": WHY})
    assert bare.status_code == 401
    assert len(await _ledger(api, user_id)) == 2


@pytest.mark.parametrize(
    "body",
    [
        {"amountSantim": 5000, "reason": "call me on 0912345678"},  # personal data in the audit
        {"amountSantim": 99, "reason": WHY},
        {"amountSantim": 100_001, "reason": WHY},
        {"amountSantim": 5000.0, "reason": WHY},
        {"amountSantim": "5000", "reason": WHY},
        {"amountSantim": 5000, "reason": "abc"},
        {"amountSantim": 5000},
        {"amountSantim": 5000, "reason": WHY, "currency": "ETB"},
    ],
)
async def test_credit_bad_bodies_are_422(api: ApiRig, body: dict[str, Any]) -> None:
    user_id = await _account(api)
    resp = await api.client.post(_credit_path(user_id), json=body, headers=api.admin_headers())
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION"
    assert "0912345678" not in resp.text
    assert await _ledger(api, user_id) == []


async def test_credit_without_a_key_is_422(api: ApiRig) -> None:
    user_id = await _account(api)
    headers = api.admin_headers()
    del headers["Idempotency-Key"]
    resp = await api.client.post(
        _credit_path(user_id), json={"amountSantim": 100, "reason": WHY}, headers=headers
    )
    assert resp.status_code == 422


@pytest.mark.usefixtures("production_database")
async def test_credit_refused_by_the_database_is_409_flag_off(api: ApiRig) -> None:
    user_id = await _account(api)
    resp = await _credit(api, user_id)
    assert resp.status_code == 409 and resp.json()["code"] == "FLAG_OFF"
    assert await _ledger(api, user_id) == [] and await _audit(api, "user.test_credited") == []


async def test_credit_in_production_is_409_flag_off(api: ApiRig, monkeypatch: pytest.MonkeyPatch) -> None:
    """The route decides on `Settings.demo_money` before any transaction (production: False)."""
    user_id = await _account(api)
    monkeypatch.setattr(Settings, "demo_money", property(lambda self: False))
    resp = await _credit(api, user_id)
    assert resp.status_code == 409 and resp.json()["code"] == "FLAG_OFF"
    assert await _ledger(api, user_id) == []


# ---------------------------------------------------------------- the search
@pytest.mark.parametrize("form", [E164, E164[1:], "0" + E164[4:], E164[4:]])
async def test_search_finds_the_account_in_any_form(api: ApiRig, form: str) -> None:
    user_id = await _account(api)
    assert (await _credit(api, user_id, 7000)).status_code == 200
    resp = await _search(api, form)
    assert resp.status_code == 200, resp.text
    user = resp.json()["user"]
    assert set(user) == {"userId", "handle", "status", "createdAt", "balanceSantim"}
    assert (user["userId"], user["status"], user["balanceSantim"]) == (str(user_id), "ACTIVE", 7000)
    me = await api.me(await api.consented_session())
    assert user["handle"] == me["handle"]
    assert user["createdAt"].endswith("Z")


async def test_search_no_match_is_null(api: ApiRig) -> None:
    resp = await _search(api, "+251912000777")
    assert resp.status_code == 200 and resp.json() == {"user": None}


@pytest.mark.parametrize("phone", ["123456789", "+1 202 555 0143", "0812345678", "09123456789x"])
async def test_search_invalid_number_is_422_phone_invalid(api: ApiRig, phone: str) -> None:
    resp = await _search(api, phone)
    assert resp.status_code == 422, resp.text
    assert (resp.json()["code"], resp.json().get("reason")) == ("VALIDATION", "PHONE_INVALID")
    assert phone not in resp.text
    assert await _audit(api, "user.searched") == []


async def test_search_is_audited_without_the_number(api: ApiRig) -> None:
    user_id = await _account(api)
    assert (await _search(api, E164)).status_code == 200
    assert (await _search(api, "+251912000777", role="FINANCE")).status_code == 200
    found, none = await _audit(api, "user.searched")
    assert (found.actor_type, found.actor_id, found.entity, found.entity_id) == (
        "ADMIN",
        DEV_ADMIN_ID,
        "user",
        user_id,
    )
    assert found.data == {"reason": WHY, "found": True}
    assert (none.entity_id, none.data) == (None, {"reason": WHY, "found": False})
    async with api.engine.connect() as conn:
        rows = (await conn.execute(text("SELECT data::text FROM audit_log"))).scalars().all()
    for row in rows:
        assert "912345642" not in row and "912000777" not in row


async def test_search_rate_limited_per_admin(make_rig: Callable[..., Any]) -> None:
    async with make_rig(rate_limit_admin_search_count=2) as rig:
        assert [(await _search(rig)).status_code for _ in range(2)] == [200, 200]
        limited = await _search(rig)
        assert limited.status_code == 429 and limited.json()["code"] == "RATE_LIMITED"
        assert int(limited.headers["Retry-After"]) >= 1
        assert (await _search(rig, sub=uuid.uuid4())).status_code == 200  # another admin's own bucket
        assert (await _search(rig, "+251912000778")).status_code == 429  # per admin, not per number
        assert len(await _audit(rig, "user.searched")) == 3  # a refused search is not one


async def test_search_roles(api: ApiRig) -> None:
    for role in ("OPS", "FINANCE"):
        assert (await _search(api, role=role)).status_code == 200, role
    for role in ("ADMIN", "SUPPORT", "COMPLIANCE"):
        assert (await _search(api, role=role)).status_code == 403, role
    session = await api.consented_session()
    as_user = await api.client.post(SEARCH, json={"phone": E164, "reason": WHY}, headers=api.bearer(session))
    assert as_user.status_code == 401
    assert (await api.client.post(SEARCH, json={"phone": E164, "reason": WHY})).status_code == 401


@pytest.mark.parametrize(
    "body",
    [
        {"phone": E164, "reason": "for +251912345642"},  # personal data in the audit
        {"phone": E164},
        {"phone": E164, "reason": WHY, "userId": str(uuid.uuid4())},
        {"phone": "12345678", "reason": WHY},  # shorter than 9
        {"phone": "+2519123456420000", "reason": WHY},  # longer than 16
        {"phone": 912345642, "reason": WHY},
    ],
)
async def test_search_bad_bodies_are_422(api: ApiRig, body: dict[str, Any]) -> None:
    resp = await api.client.post(SEARCH, json=body, headers=api.admin_headers())
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION"
    assert "912345642" not in resp.text
    assert await _audit(api, "user.searched") == []


# ---------------------------------------------------------------- make test-credit
async def test_make_test_credit_through_the_api(api: ApiRig) -> None:
    user_id = await _account(api)
    assert api.admin_signer is not None
    token = mint_admin_token(api.admin_signer, role="OPS")
    done = await credit_by_phone(api.client, token, "0" + E164[4:], 30_000)
    assert (done.user_id, done.balance_after_santim) == (str(user_id), 30_000)
    [audit] = await _audit(api, "user.test_credited")
    assert audit.data["reason"] == REASON and audit.data["amountSantim"] == 30_000

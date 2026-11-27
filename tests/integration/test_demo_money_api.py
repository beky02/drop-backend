"""B16a (plan §2 criteria 1–2, §3.2): sign-up credits demo money in its own transaction.

Every new phone account gets `SIGNUP_TEST_CREDIT_SANTIM` (default ETB 1,000, the cap) of `TEST_CREDIT`,
once: its ledger key `signup:demo-credit` is unique per user, its ref is the user. A replay credits nothing
again, a failure later in the transaction takes the credit with the account, `0` turns it off, and a database
that refuses demo money makes no account at all (it fails closed; start-up refuses that disagreement anyway).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.money import BALANCE_CAP_SANTIM
from app.modules.auth import signup as signup_module
from app.modules.auth.hashing import AuthHasher
from app.shared.config import Settings
from app.shared.errors import ErrorCode, ProblemError
from tests._api import ApiRig, start_api, stop_api
from tests._db import DbUrls
from tests._keys import KeySet
from tests._signup import NEW, signup, signup_body, signup_token

pytestmark = pytest.mark.slow

DEMO_KEY = "signup:demo-credit"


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
    """The database says production while the process says test: what `assert_deployment_env` refuses at
    start-up, made here after start-up to show sign-up fails closed."""
    async with migrator_engine.begin() as conn:
        await conn.execute(text("UPDATE deployment SET env = 'production'"))
    try:
        yield
    finally:
        async with migrator_engine.begin() as conn:
            await conn.execute(text("DELETE FROM deployment"))
            await conn.execute(text("INSERT INTO deployment (env) VALUES ('test')"))


async def _ledger(rig: ApiRig, user_id: uuid.UUID) -> list[Any]:
    async with rig.engine.connect() as conn:
        sql = text("SELECT * FROM ledger_entries WHERE user_id = :u ORDER BY wallet_version")
        return list((await conn.execute(sql, {"u": user_id})).all())


async def _wallet_rows(rig: ApiRig) -> int:
    async with rig.engine.connect() as conn:
        return int((await conn.execute(text("SELECT count(*) FROM wallets"))).scalar_one())


async def _balance(rig: ApiRig, session: dict[str, Any]) -> int:
    resp = await rig.client.get("/v1/wallet", headers=rig.bearer(session))
    assert resp.status_code == 200, resp.text
    balance: int = resp.json()["balanceSantim"]
    return balance


async def _user_id(rig: ApiRig, msisdn: str = NEW) -> uuid.UUID | None:
    async with rig.engine.connect() as conn:
        sql = text("SELECT id FROM users WHERE msisdn = :m")
        found = (await conn.execute(sql, {"m": msisdn})).scalar_one_or_none()
    return None if found is None else uuid.UUID(str(found))


async def _token_used(rig: ApiRig, token: str) -> bool:
    token_hash = AuthHasher(rig.settings.auth_hash_secret).signup_token(token)
    async with rig.engine.connect() as conn:
        sql = text("SELECT used_at FROM signup_tokens WHERE token_hash = :h")
        return (await conn.execute(sql, {"h": token_hash})).scalar_one() is not None


async def test_signup_credits_demo_money_once(api: ApiRig) -> None:
    resp = await signup(api, signup_body(await signup_token(api)))
    assert resp.status_code == 201, resp.text
    session = resp.json()
    user_id = await api.user_id(session)
    assert await _balance(api, session) == BALANCE_CAP_SANTIM == 100_000
    [entry] = await _ledger(api, user_id)
    assert (entry.type, entry.amount_santim, entry.balance_before_santim, entry.balance_after_santim) == (
        "TEST_CREDIT",
        100_000,
        0,
        100_000,
    )
    assert (entry.ref_type, entry.ref_id, entry.idempotency_key) == ("TEST", user_id, DEMO_KEY)
    assert entry.wallet_version == 1 and entry.reverses_entry_id is None
    wallet = (await api.client.get("/v1/wallet", headers=api.bearer(session))).json()
    assert wallet["topupRoomSantim"] == 0  # at the cap: a fresh account has no top-up room (O11)


async def test_signup_credit_label_in_the_ledger(api: ApiRig) -> None:
    session = (await signup(api, signup_body(await signup_token(api), locale="en"))).json()
    resp = await api.client.get("/v1/wallet/ledger", headers=api.bearer(session))
    assert resp.status_code == 200, resp.text
    [item] = resp.json()["items"]
    assert (item["type"], item["amountSantim"], item["label"]) == ("TEST_CREDIT", 100_000, "Demo money")
    assert item["dropId"] is None


async def test_signup_replay_credits_nothing_again(api: ApiRig) -> None:
    token, key = await signup_token(api), uuid.uuid4()
    first = await signup(api, signup_body(token), key)
    again = await signup(api, signup_body(token), key)
    assert (first.status_code, again.status_code) == (201, 201), again.text
    user_id = await api.user_id(again.json())
    assert len(await _ledger(api, user_id)) == 1
    assert await _balance(api, again.json()) == 100_000


async def test_signup_credit_off_when_zero(make_rig: Callable[..., Any]) -> None:
    async with make_rig(signup_test_credit_santim=0) as rig:
        resp = await signup(rig, signup_body(await signup_token(rig)))
        assert resp.status_code == 201, resp.text
        assert await _balance(rig, resp.json()) == 0
        assert await _ledger(rig, await rig.user_id(resp.json())) == []
        assert await _wallet_rows(rig) == 0  # nothing booked, not even an empty wallet


async def test_signup_credit_setting_is_the_amount(make_rig: Callable[..., Any]) -> None:
    async with make_rig(signup_test_credit_santim=25_000) as rig:
        resp = await signup(rig, signup_body(await signup_token(rig)))
        assert resp.status_code == 201, resp.text
        assert await _balance(rig, resp.json()) == 25_000


async def test_failure_after_the_credit_rolls_it_back(api: ApiRig, monkeypatch: pytest.MonkeyPatch) -> None:
    """The audit rows come after the credit: a failure there takes the account, the credit and the wallet."""
    token = await signup_token(api)

    async def boom(*args: Any, **kwargs: Any) -> None:
        raise ProblemError(ErrorCode.INTERNAL, 503, "busy", retry_after=1)

    with monkeypatch.context() as patched:
        patched.setattr(signup_module, "audit_write", boom)
        assert (await signup(api, signup_body(token))).status_code == 503
    assert await _user_id(api) is None
    assert await _wallet_rows(api) == 0
    async with api.engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM ledger_entries"))).scalar_one() == 0
    assert not await _token_used(api, token)
    resp = await signup(api, signup_body(token))
    assert resp.status_code == 201 and await _balance(api, resp.json()) == 100_000


@pytest.mark.usefixtures("production_database")
async def test_database_refusal_makes_no_account(api: ApiRig) -> None:
    """Fails closed (plan §3.2): 409 FLAG_OFF, no account, no wallet, no ledger row, the token usable."""
    token = await signup_token(api)
    resp = await signup(api, signup_body(token))
    assert resp.status_code == 409, resp.text
    assert resp.json()["code"] == "FLAG_OFF"
    assert await _user_id(api) is None and await _wallet_rows(api) == 0
    assert not await _token_used(api, token)


async def test_signup_in_production_credits_nothing(api: ApiRig, monkeypatch: pytest.MonkeyPatch) -> None:
    """Where demo money isn't allowed (`Settings.demo_money` false: production), no credit and no error."""
    monkeypatch.setattr(Settings, "demo_money", property(lambda self: False))
    resp = await signup(api, signup_body(await signup_token(api)))
    assert resp.status_code == 201, resp.text
    assert await _balance(api, resp.json()) == 0 and await _wallet_rows(api) == 0


async def test_telebirr_login_gets_no_credit(api: ApiRig) -> None:
    session = await api.consented_session()
    assert await _balance(api, session) == 0
    assert await _ledger(api, await api.user_id(session)) == []

"""B16a (plan §2 criterion 3): every answer the admin user search and test credit give in these flows, and
the wallet after a sign-up's demo credit, validates against the schema the contract declares for its status.
Bodies come from the real app on the Testcontainers DB (slow)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from app.shared.config import Settings
from tests._api import E164, ApiRig, start_api, stop_api
from tests._db import DbUrls
from tests._keys import KeySet
from tests._signup import signup, signup_body, signup_token
from tests.contract.test_b04_responses_match_contract import _response_schema
from tests.contract.test_b05_responses_match_contract import _validator  # it resolves nested $refs

pytestmark = pytest.mark.slow

SEARCH, CREDIT = "/admin/users/search", "/admin/users/{userId}/test-credit"
WHY = "demo account for the pilot"


def check(contract: dict[str, Any], method: str, path: str, resp: httpx.Response) -> None:
    """The body against the schema the contract declares for its status; a problem is problem+json."""
    schema = _response_schema(contract, method, path, resp.status_code)
    assert schema is not None, f"{method} {path} {resp.status_code} isn't declared"
    body = resp.json()
    errors = sorted(_validator(contract, schema).iter_errors(body), key=str)
    assert not errors, f"{method} {path} {resp.status_code}: {[e.message for e in errors]}"
    if resp.status_code >= 400:
        assert resp.headers["content-type"].startswith("application/problem+json"), resp.headers


async def test_b16a_bodies_match_contract(
    api: ApiRig,
    contract: dict[str, Any],
    app_engine: Any,
    clean_db: DbUrls,
    telebirr_keys: KeySet,
    redis_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    c = api.client
    seen: list[tuple[str, str, httpx.Response]] = []

    async def search(phone: str, role: str = "OPS", rig: ApiRig = api) -> httpx.Response:
        headers = rig.admin_headers(role)
        del headers["Idempotency-Key"]
        resp = await rig.client.post(f"/v1{SEARCH}", json={"phone": phone, "reason": WHY}, headers=headers)
        seen.append(("POST", SEARCH, resp))
        return resp

    async def credit(
        user_id: uuid.UUID | str, amount: int, role: str = "OPS", reason: str = WHY
    ) -> httpx.Response:
        resp = await c.post(
            f"/v1/admin/users/{user_id}/test-credit",
            json={"amountSantim": amount, "reason": reason},
            headers=api.admin_headers(role),
        )
        seen.append(("POST", CREDIT, resp))
        return resp

    session = await api.consented_session()
    user_id = await api.user_id(session)
    assert (await search(E164)).json()["user"]["balanceSantim"] == 0
    assert (await search("+251912000777")).json() == {"user": None}
    assert (await search("123456789")).status_code == 422
    assert (await search(E164, role="SUPPORT")).status_code == 403
    assert (await credit(user_id, 90_000)).status_code == 200
    assert (await credit(user_id, 20_000)).status_code == 409  # BALANCE_CAP
    assert (await credit(uuid.uuid4(), 100)).status_code == 404
    assert (await credit(user_id, 100, reason="ring 0912345678")).status_code == 422
    assert (await credit(user_id, 99)).status_code == 422  # below the contract's minimum
    assert (await credit(user_id, 100, role="COMPLIANCE")).status_code == 403
    bare = await c.post(f"/v1{SEARCH}", json={"phone": E164, "reason": WHY})
    seen.append(("POST", SEARCH, bare))
    with monkeypatch.context() as production:  # `Settings.demo_money` false, as in production
        production.setattr(Settings, "demo_money", property(lambda self: False))
        flag_off = await credit(user_id, 100)
    assert (flag_off.status_code, flag_off.json()["code"]) == (409, "FLAG_OFF")
    no_token = await c.post(
        f"/v1/admin/users/{user_id}/test-credit", json={"amountSantim": 100, "reason": WHY}
    )
    seen.append(("POST", CREDIT, no_token))

    limited, lifespan = await start_api(
        app_engine, telebirr_keys, clean_db, redis_url, rate_limit_admin_search_count=1
    )
    try:
        assert (await search(E164, rig=limited)).status_code == 200
        assert (await search(E164, rig=limited)).status_code == 429
    finally:
        await stop_api(limited, lifespan)

    signed_up = (await signup(api, signup_body(await signup_token(api), locale="en"))).json()
    wallet = await c.get("/v1/wallet", headers=api.bearer(signed_up))
    ledger = await c.get("/v1/wallet/ledger", headers=api.bearer(signed_up))
    assert wallet.json()["balanceSantim"] == 100_000 and ledger.json()["items"][0]["label"] == "Demo money"
    seen += [("GET", "/wallet", wallet), ("GET", "/wallet/ledger", ledger)]

    statuses = set()
    for method, path, resp in seen:
        check(contract, method, path, resp)
        statuses.add((path, resp.status_code))
    assert statuses == {
        (SEARCH, 200),
        (SEARCH, 401),
        (SEARCH, 403),
        (SEARCH, 422),
        (SEARCH, 429),
        (CREDIT, 200),
        (CREDIT, 401),
        (CREDIT, 403),
        (CREDIT, 404),
        (CREDIT, 409),
        (CREDIT, 422),
        ("/wallet", 200),
        ("/wallet/ledger", 200),
    }

"""`POST /live/ticket` responses vs the contract (B08): 200, 401, 403, 429 and 503 against the schema each
status declares, with ms UTC times. The 200's `url` is a WebSocket URL (`ws://` here, `wss://` in staging and
production) with the ticket in it."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests._api import ApiRig, start_api, stop_api
from tests._bidders import make_bidders
from tests._db import DbUrls
from tests._keys import KeySet
from tests.contract.test_b04_responses_match_contract import _response_schema
from tests.contract.test_b05_responses_match_contract import _dates_have_ms, _listed_codes, _validator

pytestmark = pytest.mark.slow
PATH = "/live/ticket"
WS_URL = re.compile(r"^wss?://\S+/v1/live\?ticket=[A-Za-z0-9_-]{43}$")


def _check(contract: dict[str, Any], status: int, resp: Any, seen: set[int]) -> None:
    assert resp.status_code == status, resp.text
    schema = _response_schema(contract, "post", PATH, status)
    assert schema is not None
    body = resp.json()
    errors = sorted(_validator(contract, schema).iter_errors(body), key=str)
    assert not errors, f"{status}: {[e.message for e in errors]} in {body}"
    _dates_have_ms(body)
    if status >= 400:
        assert resp.headers["content-type"].startswith("application/problem+json")
        listed = _listed_codes(contract, "post", PATH, status)
        assert not listed or body["code"] in listed, (status, body["code"], listed)
    else:
        assert WS_URL.match(body["url"]) and body["url"].endswith(body["ticket"]), body
    seen.add(status)


@pytest.fixture
async def rig(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> AsyncIterator[ApiRig]:
    api, lifespan = await start_api(
        app_engine, telebirr_keys, clean_db, redis_url, rate_limit_ticket_user_count=2
    )
    try:
        yield api
    finally:
        await stop_api(api, lifespan)


async def test_b08_ticket_bodies_match_contract(
    rig: ApiRig, contract: dict[str, Any], app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet
) -> None:
    seen: set[int] = set()
    session = await rig.login()
    _check(contract, 200, await rig.client.post("/v1/live/ticket", headers=rig.bearer(session)), seen)
    _check(contract, 401, await rig.client.post("/v1/live/ticket"), seen)  # B21a: a session is needed
    _check(
        contract, 401, await rig.client.post("/v1/live/ticket", headers={"Authorization": "Bearer x"}), seen
    )
    await rig.client.post("/v1/live/ticket", headers=rig.bearer(session))
    _check(contract, 429, await rig.client.post("/v1/live/ticket", headers=rig.bearer(session)), seen)
    user = await rig.user_id(session)
    async with rig.engine.begin() as conn:
        await conn.execute(text("UPDATE users SET status = 'SUSPENDED' WHERE id = :u"), {"u": user})
    _check(contract, 403, await rig.client.post("/v1/live/ticket", headers=rig.bearer(session)), seen)

    down, lifespan = await start_api(
        app_engine, telebirr_keys, clean_db, "redis://127.0.0.1:1/0", flush_redis=False
    )
    try:
        (active,) = await make_bidders(down.engine, down.jwt_keys, down.settings, None, 1, balance_santim=0)
        bearer = {"Authorization": f"Bearer {active.token}"}
        _check(contract, 503, await down.client.post("/v1/live/ticket", headers=bearer), seen)
    finally:
        await stop_api(down, lifespan)
    assert seen == {200, 401, 403, 429, 503}
    declared = set(contract["paths"][PATH]["post"]["responses"])
    assert declared == {str(s) for s in seen}  # every declared status is exercised, and nothing else

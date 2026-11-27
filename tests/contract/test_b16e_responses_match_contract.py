"""B16e (criterion 1): every answer the rename (`PATCH /me/handle`) gives validates against the schema the
contract declares for its status (200, and the problems for 401, 403, 409 ×3, 422 ×2, 429 and 503 with
`Retry-After`). Bodies come from the real app on the Testcontainers DB (slow)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.shared.db import db_now_ms, tx
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import Bidder, make_bidders, register
from tests._db import DbUrls
from tests._drops import insert_drop, insert_product, move_status
from tests._keys import KeySet
from tests._signup import account_with_handle
from tests.contract.test_b04_responses_match_contract import check

pytestmark = pytest.mark.slow

RENAME = "/me/handle"


async def _bidder(api: ApiRig, prefix: str) -> Bidder:
    (bidder,) = await make_bidders(api.engine, api.jwt_keys, api.settings, None, 1, prefix=prefix)
    return bidder


async def test_b16e_bodies_match_contract(api: ApiRig, contract: dict[str, Any]) -> None:
    seen: list[httpx.Response] = []

    async def patch(body: dict[str, Any], headers: dict[str, str]) -> httpx.Response:
        resp = await api.client.patch("/v1/me/handle", json=body, headers=headers)
        seen.append(resp)
        return resp

    renamer, locked, busy = [await _bidder(api, p) for p in ("Renamer", "Locked", "Busy")]
    await account_with_handle(api.engine, "Abebe_7")
    key = uuid.uuid4()
    assert (await patch({"handle": "Kebede_8"}, renamer.headers(key))).status_code == 200
    assert (await patch({"handle": "Kebede_8"}, renamer.headers(key))).status_code == 200  # the replay
    too_soon = await patch({"handle": "Kebede_9"}, renamer.headers())
    assert (too_soon.status_code, too_soon.json()["code"]) == (409, "HANDLE_CHANGE_TOO_SOON")
    assert "nextChangeAt" in too_soon.json()
    taken = await patch({"handle": "abebe_7"}, locked.headers())
    assert (taken.status_code, taken.json()["code"]) == (409, "HANDLE_TAKEN")
    async with tx(api.engine) as conn:  # a LIVE drop the second user joined
        product = await insert_product(conn)
        drop, _ = await insert_drop(conn, product, entry_fee_santim=0)
        await register(conn, drop, locked.user_id, 0, await db_now_ms(conn))
        await move_status(conn, drop, "LIVE")
    live = await patch({"handle": "Kebede_10"}, locked.headers())
    assert (live.status_code, live.json()["code"]) == (409, "HANDLE_LOCKED_LIVE")
    invalid = await patch({"handle": "ab"}, renamer.headers())
    assert (invalid.status_code, invalid.json()["code"], invalid.json()["reason"]) == (
        422,
        "HANDLE_INVALID",
        "TOO_SHORT",
    )
    inexact = await patch({"handle": "Kebede_8", "x": 1}, renamer.headers())
    assert (inexact.status_code, inexact.json()["code"]) == (422, "VALIDATION")
    anonymous = await patch({"handle": "Kebede_8"}, {"Idempotency-Key": str(uuid.uuid4())})
    assert (anonymous.status_code, anonymous.json()["code"]) == (401, "UNAUTHENTICATED")
    unconsented = await api.login()
    gated = await patch({"handle": "Kebede_11"}, api.write_headers(unconsented))
    assert (gated.status_code, gated.json()["code"]) == (403, "CONSENT_REQUIRED")
    busy_key = uuid.uuid4()
    async with api.engine.connect() as holder:  # the account busy past the 2 s lock_timeout: 503
        await holder.execute(text("SELECT 1 FROM users WHERE id = :u FOR UPDATE"), {"u": busy.user_id})
        refused = await patch({"handle": "Kebede_12"}, busy.headers(busy_key))
        await holder.rollback()
    assert refused.status_code == 503 and "retry-after" in refused.headers, refused.text
    assert (await patch({"handle": "Kebede_12"}, busy.headers(busy_key))).status_code == 200  # nothing stored

    statuses = set()
    for resp in seen:
        check(contract, "PATCH", RENAME, resp)
        statuses.add(resp.status_code)
        if resp.status_code != 200:  # B04's `check` reads the body, not its type
            assert resp.headers["content-type"].startswith("application/problem+json"), resp.status_code
    assert statuses == {200, 401, 403, 409, 422, 503}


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


async def test_b16e_rate_limited_body_matches_contract(
    make_rig: Callable[..., Any], contract: dict[str, Any]
) -> None:
    async with make_rig(rate_limit_me_writes_count=1) as rig:
        bidder = await _bidder(rig, "Limited")
        first = await rig.client.patch("/v1/me/handle", json={"handle": "Kebede_8"}, headers=bidder.headers())
        assert first.status_code == 200, first.text
        limited = await rig.client.patch(
            "/v1/me/handle", json={"handle": "Kebede_9"}, headers=bidder.headers()
        )
        assert limited.status_code == 429 and "retry-after" in limited.headers, limited.text
        for resp in (first, limited):
            check(contract, "PATCH", RENAME, resp)

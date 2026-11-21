"""B06 endpoints vs `contracts/openapi.yaml` 0.4.0 beyond path drift (same approach as the B04/B05 files).

- Every bid response these flows produce (201, a replay, 401/403/404/409/422/429) and every rate-limited
  route's 429 (and login's 503) validates against the schema the contract declares for that status, with ms
  UTC times; problem bodies are `application/problem+json` with a code the status lists; 429 and 503 carry
  an integer `Retry-After` ≥ 1, as `components.headers.RetryAfter` says.
- 409 extension members appear exactly with their code: `lateByMs` with TOO_LATE, `shortfallSantim` with
  INSUFFICIENT_FUNDS, `breakUntil` with ON_BREAK.
- `BidRequest` and the code accept and refuse the same bodies.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.limits import addis_day_key
from app.modules.flags.interface import clear_cache
from app.shared.db import db_now_ms, tx
from app.shared.ports import TelebirrIdentity
from tests._api import CONSENT_VERSION, ApiRig, start_api, stop_api
from tests._bidders import Bidder, live_drop, make_bidders, post_bid
from tests._db import DbUrls, set_test_flags
from tests._keys import KeySet
from tests.contract.test_b04_responses_match_contract import _request_schema
from tests.contract.test_b05_responses_match_contract import _validator, check

pytestmark = pytest.mark.slow
BIDS = "/drops/{dropId}/bids"
EXTRAS = {"TOO_LATE": "lateByMs", "INSUFFICIENT_FUNDS": "shortfallSantim", "ON_BREAK": "breakUntil"}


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


def _check_bid(contract: dict[str, Any], resp: httpx.Response, seen: set[str]) -> None:
    check(contract, "POST", BIDS, resp, seen)
    if resp.status_code == 201:
        body = resp.json()
        assert body["acceptedAt"].endswith("Z") and len(body["acceptedAt"]) == 24
    if resp.status_code == 409:
        body = resp.json()
        for code, member in EXTRAS.items():
            assert (member in body) == (body["code"] == code), body
    if resp.status_code in (429, 503):
        assert int(resp.headers["retry-after"]) >= 1


async def _bid_flows(rig: ApiRig, contract: dict[str, Any], clean_db: DbUrls, seen: set[str]) -> None:
    drop = await live_drop(rig.engine)
    a, b, poor, resting, out = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 5)
    (spectator,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1)
    async with tx(rig.engine) as conn:
        now = await db_now_ms(conn)
        await conn.execute(
            text("INSERT INTO user_limits (user_id, break_until) VALUES (:u, :t)"),
            {"u": resting.user_id, "t": now + timedelta(days=1)},
        )
        await conn.execute(
            text("INSERT INTO user_limits (user_id, excluded_until) VALUES (:u, :t)"),
            {"u": out.user_id, "t": now + timedelta(days=1)},
        )
        await conn.execute(
            text("INSERT INTO spend_counters (user_id, period, spent_santim) VALUES (:u, :p, 29_900)"),
            {"u": poor.user_id, "p": addis_day_key(now)},
        )
    key = uuid.uuid4()
    _check_bid(contract, await post_bid(rig.client, a, drop, 1, key=key), seen)  # 201
    _check_bid(contract, await post_bid(rig.client, a, drop, 1, key=key), seen)  # replay 201
    _check_bid(contract, await post_bid(rig.client, a, drop, 2), seen)  # ALREADY_LEADING
    _check_bid(contract, await post_bid(rig.client, b, drop, 3), seen)  # FEE_CHANGED
    _check_bid(contract, await post_bid(rig.client, spectator, drop, 1), seen)  # NOT_REGISTERED
    _check_bid(contract, await post_bid(rig.client, resting, drop, 1), seen)  # ON_BREAK
    _check_bid(contract, await post_bid(rig.client, out, drop, 1), seen)  # EXCLUDED
    _check_bid(contract, await post_bid(rig.client, poor, drop, 1), seen)  # LIMIT_REACHED_DAILY
    (broke,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1, balance_santim=50)
    _check_bid(contract, await post_bid(rig.client, broke, drop, 1), seen)  # INSUFFICIENT_FUNDS
    short = await live_drop(rig.engine, ladder=(100,))
    c, d = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, short, 2)
    await post_bid(rig.client, c, short, 1)
    await post_bid(rig.client, d, short, 1)
    _check_bid(contract, await post_bid(rig.client, c, short, 1), seen)  # NO_BIDS_LEFT
    late = await live_drop(rig.engine, deadline_in=timedelta(seconds=-1))
    (e,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, late, 1)
    _check_bid(contract, await post_bid(rig.client, e, late, 1), seen)  # TOO_LATE
    async with tx(rig.engine) as conn:
        await conn.execute(
            text("UPDATE drops SET status = 'CLOSED', closed_at = deadline_at WHERE id = :d"), {"d": late}
        )
    _check_bid(contract, await post_bid(rig.client, e, late, 1), seen)  # NOT_LIVE
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=False)
    clear_cache()
    _check_bid(contract, await post_bid(rig.client, b, drop, 1), seen)  # FLAG_OFF
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    clear_cache()
    # 401, 403, 404, 422
    no_token = await rig.client.post(
        f"/v1/drops/{drop}/bids", json={"expectedBidNumber": 1, "useFreeToken": False}
    )
    _check_bid(contract, no_token, seen)
    async with tx(rig.engine) as conn:
        await conn.execute(text("UPDATE users SET consent_version = NULL WHERE id = :u"), {"u": b.user_id})
    _check_bid(contract, await post_bid(rig.client, b, drop, 1), seen)
    _check_bid(contract, await post_bid(rig.client, a, uuid.uuid4(), 1), seen)
    _check_bid(
        contract, await post_bid(rig.client, a, drop, 1, key=key, use_free_token=True), seen
    )  # reused key
    bad = await rig.client.post(f"/v1/drops/{drop}/bids", json={"expectedBidNumber": 0}, headers=a.headers())
    _check_bid(contract, bad, seen)


async def test_bid_bodies_match_contract(
    make_rig: Callable[..., Any], contract: dict[str, Any], clean_db: DbUrls
) -> None:
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True, FREE_TOKENS_ENABLED=True)
    seen: set[str] = set()
    async with make_rig(rate_limit_bid_interval_ms=1, rate_limit_bid_user_count=10_000) as rig:
        await _bid_flows(rig, contract, clean_db, seen)
    async with make_rig() as rig:  # the real 700 ms interval
        drop = await live_drop(rig.engine)
        (a,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1)
        await post_bid(rig.client, a, drop, 1)
        _check_bid(contract, await post_bid(rig.client, a, drop, 2), seen)  # 429
    expected = {f"POST {BIDS} {s}" for s in (201, 401, 403, 404, 409, 422, 429)}
    codes = {
        f"POST {BIDS} 409 {c}"
        for c in (
            "NOT_LIVE",
            "TOO_LATE",
            "ALREADY_LEADING",
            "NOT_REGISTERED",
            "NO_BIDS_LEFT",
            "FEE_CHANGED",
            "EXCLUDED",
            "ON_BREAK",
            "FLAG_OFF",
            "INSUFFICIENT_FUNDS",
            "LIMIT_REACHED_DAILY",
        )
    }
    assert expected | codes <= seen, sorted((expected | codes) - seen)


async def _me(rig: ApiRig, bidder: Bidder, route: str) -> httpx.Response:
    h = bidder.headers()
    if route == "/me/consent":
        return await rig.client.post(
            "/v1" + route, json={"version": CONSENT_VERSION, "isAdult": True}, headers=h
        )
    if route == "/me/preferences":
        return await rig.client.patch("/v1" + route, json={"smsReminders": True}, headers=h)
    if route == "/me/limits":
        return await rig.client.put("/v1" + route, json={"dailyLimitSantim": 100}, headers=h)
    return await rig.client.post("/v1" + route, json={"duration": "24h"}, headers=h)


async def test_rate_limited_bodies_match_contract(
    make_rig: Callable[..., Any], contract: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: set[str] = set()
    low = {
        "rate_limit_login_ip_count": 1,
        "rate_limit_refresh_ip_count": 1,
        "rate_limit_refresh_session_count": 1,
        "rate_limit_me_writes_count": 1,
        "rate_limit_registrations_count": 1,
    }
    async with make_rig(**low) as rig:
        first = await rig.client.post("/v1/auth/telebirr", json={"authCode": "test-251911111111"})
        check(contract, "POST", "/auth/telebirr", first, seen)
        limited = await rig.client.post("/v1/auth/telebirr", json={"authCode": "test-251911111112"})
        check(contract, "POST", "/auth/telebirr", limited, seen)
        token = first.json()["refreshToken"]
        r1 = await rig.client.post("/v1/auth/refresh", json={"refreshToken": token})
        check(contract, "POST", "/auth/refresh", r1, seen)
        r2 = await rig.client.post("/v1/auth/refresh", json={"refreshToken": r1.json()["refreshToken"]})
        check(contract, "POST", "/auth/refresh", r2, seen)  # 429 per session
        assert r2.status_code == 429
        for _ in range(2):  # unknown tokens share the per-IP bucket: 401, then 429
            guess = await rig.client.post("/v1/auth/refresh", json={"refreshToken": "not-a-token"})
            check(contract, "POST", "/auth/refresh", guess, seen)
        assert guess.status_code == 429
        for route in ("/me/consent", "/me/preferences", "/me/limits", "/me/break"):
            (user,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1)
            await _me(rig, user, "/me/preferences" if route != "/me/preferences" else "/me/limits")
            resp = await _me(rig, user, route)
            method = {"/me/preferences": "PATCH", "/me/limits": "PUT"}.get(route, "POST")
            check(contract, method, route, resp, seen)
        drop = await rig.scheduled_drop(entry_fee_santim=0)
        (j,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1)
        joined = await rig.client.post(f"/v1/drops/{drop}/registrations", headers=j.headers())
        check(contract, "POST", "/drops/{dropId}/registrations", joined, seen)
        other = await rig.scheduled_drop(entry_fee_santim=0)
        again = await rig.client.post(f"/v1/drops/{other}/registrations", headers=j.headers())
        check(contract, "POST", "/drops/{dropId}/registrations", again, seen)
        left = await rig.client.delete(f"/v1/drops/{drop}/registrations", headers=j.headers())
        check(contract, "DELETE", "/drops/{dropId}/registrations", left, seen)
    async with make_rig(telebirr_max_in_flight=1) as rig:
        release, entered = asyncio.Event(), asyncio.Event()
        real = rig.telebirr.adapter.exchange_auth_code

        async def slow(code: str) -> TelebirrIdentity:
            entered.set()
            await release.wait()
            identity: TelebirrIdentity = await real(code)
            return identity

        monkeypatch.setattr(rig.telebirr.adapter, "exchange_auth_code", slow)
        held = asyncio.create_task(
            rig.client.post("/v1/auth/telebirr", json={"authCode": "test-251922222221"})
        )
        await asyncio.wait_for(entered.wait(), 10)
        busy = await rig.client.post("/v1/auth/telebirr", json={"authCode": "test-251922222222"})
        check(contract, "POST", "/auth/telebirr", busy, seen)
        release.set()
        await held
    expected = {
        "POST /auth/telebirr 429",
        "POST /auth/telebirr 503",
        "POST /auth/refresh 429",
        "POST /me/consent 429",
        "PATCH /me/preferences 429",
        "PUT /me/limits 429",
        "POST /me/break 429",
        "POST /drops/{dropId}/registrations 429",
        "DELETE /drops/{dropId}/registrations 429",
    }
    assert expected <= seen, sorted(expected - seen)


async def test_bid_request_schema_matches_code(
    make_rig: Callable[..., Any], contract: dict[str, Any], clean_db: DbUrls
) -> None:
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    bodies: list[Any] = [
        {"expectedBidNumber": 1, "useFreeToken": False},
        {"expectedBidNumber": 10, "useFreeToken": True},
        {"expectedBidNumber": 0, "useFreeToken": False},
        {"expectedBidNumber": 11, "useFreeToken": False},
        {"expectedBidNumber": "1", "useFreeToken": False},
        {"expectedBidNumber": 1.5, "useFreeToken": False},
        {"expectedBidNumber": 1, "useFreeToken": "false"},
        {"expectedBidNumber": 1},
        {"useFreeToken": False},
        {"expectedBidNumber": 1, "useFreeToken": False, "extra": 1},
        {},
        [],
    ]
    validator = _validator(contract, _request_schema(contract, "POST", BIDS))
    async with make_rig(rate_limit_bid_interval_ms=1, rate_limit_bid_user_count=10_000) as rig:
        drop = await live_drop(rig.engine)
        (a,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1)
        for body in bodies:
            allowed = validator.is_valid(body)
            resp = await rig.client.post(f"/v1/drops/{drop}/bids", json=body, headers=a.headers())
            refused = resp.status_code == 422 and resp.json()["code"] == "VALIDATION"
            assert allowed != refused, (body, allowed, resp.status_code, resp.text)


async def test_bid_503_monthly_and_stored_409_match_contract(
    make_rig: Callable[..., Any], contract: dict[str, Any], clean_db: DbUrls
) -> None:
    """Contract review L8: the bid 503 (a lock wait past `lock_timeout`: never recorded, `Retry-After`),
    LIMIT_REACHED_MONTHLY, and a stored 409 replayed with the same body."""
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    seen: set[str] = set()
    async with make_rig(rate_limit_bid_interval_ms=1, rate_limit_bid_user_count=10_000) as rig:
        drop = await live_drop(rig.engine)
        a, m = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2)
        async with rig.engine.connect() as holder:  # longer than the 2 s lock_timeout
            await holder.begin()
            await holder.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
            busy = await post_bid(rig.client, a, drop, 1)
            await holder.rollback()
        _check_bid(contract, busy, seen)
        assert busy.status_code == 503 and busy.json()["code"] == "INTERNAL"
        async with rig.engine.connect() as conn:
            stored = (await conn.execute(text("SELECT count(*) FROM bid_attempts"))).scalar_one()
        assert stored == 0  # a 503 is never a decision
        async with tx(rig.engine) as conn:
            await conn.execute(
                text("INSERT INTO user_limits (user_id, monthly_limit_santim) VALUES (:u, 100)"),
                {"u": m.user_id},
            )
        key = uuid.uuid4()
        first = await post_bid(rig.client, m, drop, 1, key=key)
        _check_bid(contract, first, seen)
        again = await post_bid(rig.client, m, drop, 1, key=key)  # the stored 409
        _check_bid(contract, again, seen)
        assert again.json() == first.json() and first.json()["code"] == "LIMIT_REACHED_MONTHLY"
    assert {f"POST {BIDS} 503", f"POST {BIDS} 409 LIMIT_REACHED_MONTHLY"} <= seen, sorted(seen)

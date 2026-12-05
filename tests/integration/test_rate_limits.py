"""Rate limits (B06 criterion 6; ADR-011): over each limit → 429 `RATE_LIMITED` + `Retry-After`, nothing
written; another IP, session, user or drop is unaffected; X-Forwarded-For counts only from a trusted proxy;
with Redis stopped the per-process fallback still limits. Plus the login in-flight cap (503 + `Retry-After`).

Each test builds its own rig with low limits (settings overrides) on the session's Redis (flushed first).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.shared.ports import TelebirrIdentity
from tests._api import CONSENT_VERSION, ApiRig, age_refresh_tokens, start_api, stop_api
from tests._bidders import Bidder, live_drop, make_bidders, post_bid, snapshot_counts
from tests._db import DbUrls, set_test_flags
from tests._keys import KeySet
from tests._polls import insert_poll

pytestmark = pytest.mark.slow

LOW = 2  # the limit used by most cases
Rig = Callable[..., Any]


@pytest.fixture
def make_rig(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> Callable[..., Any]:
    @asynccontextmanager
    async def build(*, redis: str | None = redis_url, **overrides: Any) -> AsyncIterator[ApiRig]:
        rig, lifespan = await start_api(app_engine, telebirr_keys, clean_db, redis, **overrides)
        try:
            yield rig
        finally:
            await stop_api(rig, lifespan)

    return build


def _limited(resp: httpx.Response) -> None:
    assert resp.status_code == 429, resp.text
    assert resp.headers["content-type"].startswith("application/problem+json")
    assert resp.json()["code"] == "RATE_LIMITED"
    assert int(resp.headers["retry-after"]) >= 1


async def _login(rig: ApiRig, n: int, headers: dict[str, str] | None = None) -> httpx.Response:
    return await rig.client.post(
        "/v1/auth/telebirr", json={"authCode": f"test-2519{10_000_000 + n}"}, headers=headers or {}
    )


async def _bidder(rig: ApiRig, drop: uuid.UUID | None = None) -> Bidder:
    (bidder,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1)
    return bidder


async def _me_write(rig: ApiRig, bidder: Bidder, route: str) -> httpx.Response:
    h = bidder.headers()
    if route == "me_consent":
        return await rig.client.post(
            "/v1/me/consent", json={"version": CONSENT_VERSION, "isAdult": True}, headers=h
        )
    if route == "me_preferences":
        return await rig.client.patch("/v1/me/preferences", json={"smsReminders": True}, headers=h)
    if route == "me_limits":
        return await rig.client.put("/v1/me/limits", json={"dailyLimitSantim": 20_000}, headers=h)
    if route == "me_handle":  # B16e: the rename shares the bucket
        return await rig.client.patch("/v1/me/handle", json={"handle": "Kebede_8"}, headers=h)
    return await rig.client.post("/v1/me/break", json={"duration": "24h"}, headers=h)


async def _over(
    rig: ApiRig,
    allowed: Callable[[], Awaitable[httpx.Response]],
    refused: Callable[[], Awaitable[httpx.Response]],
) -> None:
    """`allowed` succeeds (not 429), then `refused` gets 429 and writes nothing at all."""
    first = await allowed()
    assert first.status_code != 429, first.text
    before = await snapshot_counts(rig.engine)
    _limited(await refused())
    assert await snapshot_counts(rig.engine) == before


# ------------------------------------------------------------------ over each limit
async def test_bid_same_drop_over_limit(make_rig: Rig, clean_db: DbUrls) -> None:
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    async with make_rig() as rig:  # the real 700 ms interval
        drop = await live_drop(rig.engine)
        a = await _bidder(rig, drop)
        await _over(rig, lambda: post_bid(rig.client, a, drop, 1), lambda: post_bid(rig.client, a, drop, 2))


async def test_bid_user_cap_across_drops(make_rig: Rig, clean_db: DbUrls) -> None:
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    async with make_rig(rate_limit_bid_user_count=LOW, rate_limit_bid_user_window_s=60) as rig:
        drops = [await live_drop(rig.engine) for _ in range(3)]
        a = await _bidder(rig, None)
        assert (
            await post_bid(rig.client, a, drops[0], 1)
        ).status_code != 429  # NOT_REGISTERED, still counted
        await _over(
            rig, lambda: post_bid(rig.client, a, drops[1], 1), lambda: post_bid(rig.client, a, drops[2], 1)
        )


async def test_login_ip_over_limit(make_rig: Rig) -> None:
    async with make_rig(rate_limit_login_ip_count=LOW) as rig:
        assert (await _login(rig, 1)).status_code == 200
        await _over(rig, lambda: _login(rig, 2), lambda: _login(rig, 3))


async def test_refresh_unknown_tokens_limited_per_ip_valid_ones_not(make_rig: Rig) -> None:
    """Security review M3: only unknown tokens (guessing) share a per-IP bucket, so one client behind a shared
    carrier-NAT address can't lock everyone else out of refreshing."""
    async with make_rig(rate_limit_refresh_ip_count=LOW) as rig:
        token = (await _login(rig, 1)).json()["refreshToken"]
        refresh = rig.client.post
        assert (await refresh("/v1/auth/refresh", json={"refreshToken": "guess-1"})).status_code == 401
        before = await snapshot_counts(rig.engine)
        await _over(
            rig,
            lambda: refresh("/v1/auth/refresh", json={"refreshToken": "guess-2"}),
            lambda: refresh("/v1/auth/refresh", json={"refreshToken": "guess-3"}),
        )
        assert await snapshot_counts(rig.engine) == before
        ok = await refresh("/v1/auth/refresh", json={"refreshToken": token})  # same IP, a real session
        assert ok.status_code == 200, ok.text


async def test_reuse_still_revokes_when_the_session_bucket_is_full(make_rig: Rig) -> None:
    """Security review M1: someone holding a stolen chain can't keep the session bucket full to turn the
    victim's reuse into a 429: a used token is never rate limited, so the session is revoked."""
    async with make_rig(rate_limit_refresh_session_count=1) as rig:
        stolen = (await _login(rig, 1)).json()["refreshToken"]
        rotated = await rig.client.post("/v1/auth/refresh", json={"refreshToken": stolen})
        assert rotated.status_code == 200  # the attacker's rotation fills the session bucket
        newest = rotated.json()["refreshToken"]
        _limited(await rig.client.post("/v1/auth/refresh", json={"refreshToken": newest}))  # bucket full
        await age_refresh_tokens(rig.engine)  # outside B16g's window (inside it, this would be the retry)
        reuse = await rig.client.post("/v1/auth/refresh", json={"refreshToken": stolen})  # the victim's app
        assert reuse.status_code == 401
        async with rig.engine.connect() as conn:
            revoked = (await conn.execute(text("SELECT revoke_reason FROM auth_sessions"))).scalar_one()
        assert revoked == "REUSE_DETECTED"
        assert rig.redis is not None
        await rig.redis.flushdb()
        assert (await rig.client.post("/v1/auth/refresh", json={"refreshToken": newest})).status_code == 401


async def test_refresh_session_over_limit_and_the_token_still_works(make_rig: Rig) -> None:
    async with make_rig(rate_limit_refresh_session_count=1) as rig:
        token = (await _login(rig, 1)).json()["refreshToken"]
        first = await rig.client.post("/v1/auth/refresh", json={"refreshToken": token})
        assert first.status_code == 200
        new = first.json()["refreshToken"]
        before = await snapshot_counts(rig.engine)
        _limited(await rig.client.post("/v1/auth/refresh", json={"refreshToken": new}))
        assert await snapshot_counts(rig.engine) == before
        assert rig.redis is not None
        await rig.redis.flushdb()
        assert (await rig.client.post("/v1/auth/refresh", json={"refreshToken": new})).status_code == 200


@pytest.mark.parametrize("route", ["me_consent", "me_preferences", "me_limits", "me_break", "me_handle"])
async def test_me_writes_over_limit(make_rig: Rig, route: str) -> None:
    async with make_rig(rate_limit_me_writes_count=1) as rig:
        a = await _bidder(rig)
        other = "me_preferences" if route != "me_preferences" else "me_consent"
        # one bucket for every /me write: the first (another route) uses it up
        await _over(rig, lambda: _me_write(rig, a, other), lambda: _me_write(rig, a, route))


async def test_the_poll_vote_shares_the_me_writes_bucket(make_rig: Rig) -> None:
    """B34b plan D3: the vote counts against the one `/me/*` writes bucket per user, both ways: after another
    `/me` write it gets 429 with nothing written (no vote, no key); after a vote, another `/me` write does."""
    async with make_rig(rate_limit_me_writes_count=1) as rig:
        a = await _bidder(rig)
        async with rig.engine.begin() as conn:
            poll_id, options = await insert_poll(conn)
            await conn.execute(text("UPDATE polls SET status = 'OPEN' WHERE id = :id"), {"id": poll_id})

        async def vote() -> httpx.Response:
            body = {"optionId": str(options[0])}
            resp: httpx.Response = await rig.client.post(
                f"/v1/polls/{poll_id}/votes", json=body, headers=a.headers()
            )
            return resp

        await _over(rig, lambda: _me_write(rig, a, "me_preferences"), vote)
        assert rig.redis is not None
        await rig.redis.flushdb()
        await _over(rig, vote, lambda: _me_write(rig, a, "me_preferences"))
        assert (await snapshot_counts(rig.engine))["poll_votes"] == 1


async def test_the_poll_vote_checks_consent_before_the_rate_limit(make_rig: Rig) -> None:
    """B34b plan D1 (security review NIT 2): without the current consent the vote is 403 every time, never
    429, even past the bucket: the consent comes before the limit, which a refused vote never uses."""
    async with make_rig(rate_limit_me_writes_count=2) as rig:
        a = await _bidder(rig)
        async with rig.engine.begin() as conn:
            poll_id, options = await insert_poll(conn)
            await conn.execute(text("UPDATE polls SET status = 'OPEN' WHERE id = :id"), {"id": poll_id})
            await conn.execute(
                text("UPDATE users SET consent_version = NULL WHERE id = :u"), {"u": a.user_id}
            )
        url, body = f"/v1/polls/{poll_id}/votes", {"optionId": str(options[0])}
        for _ in range(3):  # more than the bucket holds
            refused = await rig.client.post(url, json=body, headers=a.headers())
            assert refused.status_code == 403 and refused.json()["code"] == "CONSENT_REQUIRED", refused.text
        assert (await _me_write(rig, a, "me_consent")).status_code == 204  # the bucket's first write
        voted = await rig.client.post(url, json=body, headers=a.headers())
        assert voted.status_code == 201, voted.text  # its second


async def _opt_out(rig: ApiRig, bidder: Bidder) -> httpx.Response:
    return await rig.client.patch(
        "/v1/me/preferences", json={"smsReminders": False}, headers=bidder.headers()
    )


async def test_consent_free_opt_out_is_rate_limited(make_rig: Rig) -> None:
    """B22d (security-privacy MINOR-1): a patch that only turns things off skips the consent gate, not the
    `/me/*` bucket: a session without the current consent gets 200, then 429 with nothing written."""
    async with make_rig(rate_limit_me_writes_count=1) as rig:
        a = await _bidder(rig)
        async with rig.engine.begin() as conn:
            await conn.execute(
                text("UPDATE users SET consent_version = NULL WHERE id = :u"), {"u": a.user_id}
            )
        first = await _opt_out(rig, a)
        assert first.status_code == 200, first.text
        before = await snapshot_counts(rig.engine)
        _limited(await _opt_out(rig, a))
        assert await snapshot_counts(rig.engine) == before


async def test_join_over_limit(make_rig: Rig) -> None:
    async with make_rig(rate_limit_registrations_count=1) as rig:
        drops = [await rig.scheduled_drop(entry_fee_santim=0) for _ in range(2)]
        a = await _bidder(rig)
        join = rig.client.post
        await _over(
            rig,
            lambda: join(f"/v1/drops/{drops[0]}/registrations", headers=a.headers()),
            lambda: join(f"/v1/drops/{drops[1]}/registrations", headers=a.headers()),
        )


async def test_leave_over_limit(make_rig: Rig) -> None:
    async with make_rig(rate_limit_registrations_count=1) as rig:
        drop = await rig.scheduled_drop(entry_fee_santim=0)
        a = await _bidder(rig)
        await _over(
            rig,
            lambda: rig.client.post(f"/v1/drops/{drop}/registrations", headers=a.headers()),
            lambda: rig.client.delete(f"/v1/drops/{drop}/registrations", headers=a.headers()),
        )
        async with rig.engine.connect() as conn:
            count = (await conn.execute(text("SELECT count(*) FROM registrations"))).scalar_one()
        assert count == 1  # still joined


async def test_login_in_flight_cap_503_retry_after(make_rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    async with make_rig(telebirr_max_in_flight=2) as rig:
        release, both_in = asyncio.Event(), asyncio.Event()
        calls = 0
        real = rig.telebirr.adapter.exchange_auth_code

        async def slow(code: str) -> TelebirrIdentity:
            nonlocal calls
            calls += 1
            if calls == 2:
                both_in.set()
            await release.wait()
            identity: TelebirrIdentity = await real(code)
            return identity

        monkeypatch.setattr(rig.telebirr.adapter, "exchange_auth_code", slow)
        held = [asyncio.create_task(_login(rig, n)) for n in (1, 2)]
        await asyncio.wait_for(both_in.wait(), 10)
        before = await snapshot_counts(rig.engine)
        busy = await _login(rig, 3)
        assert busy.status_code == 503 and busy.json()["code"] == "INTERNAL"
        assert busy.headers["retry-after"] == "1"
        assert calls == 2 and await snapshot_counts(rig.engine) == before  # telebirr never saw the third
        release.set()
        assert [t.status_code for t in await asyncio.gather(*held)] == [200, 200]
        assert (await _login(rig, 3)).status_code == 200  # a slot is free again


# ------------------------------------------------------------------ others unaffected
async def test_other_ip_unaffected(make_rig: Rig) -> None:
    async with make_rig(rate_limit_login_ip_count=1) as rig:  # the ASGI peer is 127.0.0.1: trusted by default
        ip_a, ip_b = {"X-Forwarded-For": "203.0.113.1"}, {"X-Forwarded-For": "203.0.113.2"}
        assert (await _login(rig, 1, ip_a)).status_code == 200
        _limited(await _login(rig, 2, ip_a))
        assert (await _login(rig, 3, ip_b)).status_code == 200


async def test_other_session_unaffected(make_rig: Rig) -> None:
    async with make_rig(rate_limit_refresh_session_count=1) as rig:
        t1, t2 = [(await _login(rig, n)).json()["refreshToken"] for n in (1, 2)]
        r1 = await rig.client.post("/v1/auth/refresh", json={"refreshToken": t1})
        _limited(await rig.client.post("/v1/auth/refresh", json={"refreshToken": r1.json()["refreshToken"]}))
        assert (await rig.client.post("/v1/auth/refresh", json={"refreshToken": t2})).status_code == 200


async def test_other_user_unaffected(make_rig: Rig) -> None:
    async with make_rig(rate_limit_me_writes_count=1) as rig:
        a, b = await _bidder(rig), await _bidder(rig)
        assert (await _me_write(rig, a, "me_preferences")).status_code == 200
        _limited(await _me_write(rig, a, "me_preferences"))
        assert (await _me_write(rig, b, "me_preferences")).status_code == 200


async def test_other_drop_unaffected(make_rig: Rig, clean_db: DbUrls) -> None:
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    async with make_rig() as rig:
        d1, d2 = await live_drop(rig.engine), await live_drop(rig.engine)
        (a,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, d1, 1)
        async with rig.engine.begin() as conn:
            await conn.execute(
                text("INSERT INTO registrations (drop_id, user_id) VALUES (:d, :u)"),
                {"d": d2, "u": a.user_id},
            )
        assert (await post_bid(rig.client, a, d1, 1)).status_code == 201
        _limited(await post_bid(rig.client, a, d1, 2))
        assert (await post_bid(rig.client, a, d2, 1)).status_code == 201


async def test_bid_same_key_retry_passes_the_bid_limit(make_rig: Rig, clean_db: DbUrls) -> None:
    """A client that timed out retries with the same key inside the 700 ms: it gets its answer, not 429."""
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    async with make_rig() as rig:
        drop = await live_drop(rig.engine)
        a = await _bidder(rig, drop)
        key = uuid.uuid4()
        first = await post_bid(rig.client, a, drop, 1, key=key)
        again = await post_bid(rig.client, a, drop, 1, key=key)
        assert first.status_code == again.status_code == 201 and again.json() == first.json()
        _limited(await post_bid(rig.client, a, drop, 1))  # a new key is a new tap


# ------------------------------------------------------------------ the forwarded header
async def test_untrusted_peer_forwarded_header_ignored(make_rig: Rig) -> None:
    async with make_rig(rate_limit_login_ip_count=1, client=("198.51.100.20", 4000)) as rig:
        assert (await _login(rig, 1, {"X-Forwarded-For": "203.0.113.1"})).status_code == 200
        _limited(
            await _login(rig, 2, {"X-Forwarded-For": "203.0.113.2"})
        )  # keyed on the peer, not the header
        _limited(await _login(rig, 3))


async def test_trusted_proxy_forwarded_header_used(make_rig: Rig) -> None:
    async with make_rig(
        rate_limit_login_ip_count=1, client=("10.0.0.2", 4000), trusted_proxy_ips="10.0.0.2"
    ) as rig:
        assert (await _login(rig, 1, {"X-Forwarded-For": "203.0.113.1"})).status_code == 200
        assert (await _login(rig, 2, {"X-Forwarded-For": "203.0.113.2"})).status_code == 200
        _limited(await _login(rig, 3, {"X-Forwarded-For": "203.0.113.1"}))
        # a client can't pick its key by prepending addresses: the right-most untrusted hop counts
        _limited(await _login(rig, 4, {"X-Forwarded-For": "6.6.6.6, 203.0.113.2"}))


# ------------------------------------------------------------------ Redis down
async def test_redis_stopped_fallback_still_limits(make_rig: Rig) -> None:
    from testcontainers.redis import RedisContainer

    container = RedisContainer("redis:7-alpine")
    container.start()
    stopped = False
    try:
        url = f"redis://{container.get_container_host_ip()}:{container.get_exposed_port(6379)}/0"
        async with make_rig(redis=url, rate_limit_login_ip_count=LOW) as rig:
            assert (await _login(rig, 1)).status_code == 200  # counted in Redis
            container.stop()
            stopped = True
            codes = [(await _login(rig, n)).status_code for n in range(2, 6)]
            assert all(c in (200, 429) for c in codes), codes  # never a 5xx
            assert codes[:2] == [200, 200] and codes[2:] == [429, 429]  # the fallback's own window
    finally:
        if not stopped:
            container.stop()


async def test_redis_unreachable_from_start_limits(make_rig: Rig) -> None:
    async with make_rig(redis=None, rate_limit_login_ip_count=1) as rig:  # no Redis at all
        assert (await _login(rig, 1)).status_code == 200
        _limited(await _login(rig, 2))
    async with make_rig(redis="redis://127.0.0.1:1/0", flush_redis=False, rate_limit_login_ip_count=1) as rig:
        assert (await _login(rig, 3)).status_code == 200  # connection refused → fallback
        _limited(await _login(rig, 4))

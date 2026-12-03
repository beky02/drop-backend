"""B04 criterion 6: no PII in logs across the whole auth / settings flow (CLAUDE.md rule 11).

Logging is configured at DEBUG with the real processors (redaction included). Everything written to stdout is
then searched for the MSISDN in every usual spelling, the KYC name, the auth code and both tokens.
"""

from __future__ import annotations

import re
import uuid

import httpx
import pytest
import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.auth.hashing import AuthHasher
from app.shared.logging import configure_logging, get_logger
from tests._api import MSISDN, ApiRig, age_refresh_tokens, start_api, stop_api
from tests._bidders import grant_tokens, live_drop, make_bidders, post_bid
from tests._db import DbUrls, set_test_flags
from tests._keys import KeySet

pytestmark = pytest.mark.slow


def _msisdn_spellings(msisdn: str) -> list[str]:
    national = msisdn[3:]  # 912345642
    return [
        msisdn,
        f"+{msisdn}",
        f"0{national}",
        f"+251 {national[0]}{national[1:3]} {national[3:6]} {national[6:]}",
        national,
    ]


async def test_auth_flow_logs_contain_no_pii(api: ApiRig, capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("DEBUG", json=True)
    capsys.readouterr()
    log = get_logger("test")
    log.debug("flow_start")

    auth_code = f"test-{MSISDN}"
    session = await api.login()
    me = await api.me(session)
    await api.consent(session)
    for method, path, body in [
        ("PATCH", "/v1/me/preferences", {"locale": "en", "showMaskedPhone": True}),
        ("PUT", "/v1/me/limits", {"dailyLimitSantim": 20_000}),
        ("PUT", "/v1/me/limits", {"dailyLimitSantim": 25_000}),
        ("POST", "/v1/me/break", {"duration": "24h"}),
    ]:
        resp = await api.client.request(method, path, json=body, headers=api.write_headers(session))
        assert resp.status_code == 200, resp.text
    first = session["refreshToken"]
    rotated = (await api.client.post("/v1/auth/refresh", json={"refreshToken": first})).json()
    retried = (await api.client.post("/v1/auth/refresh", json={"refreshToken": first})).json()  # B16g
    assert "refreshToken" in retried  # the one lost-answer retry: a fresh pair, audited with ids only
    assert (
        await api.client.post("/v1/auth/refresh", json={"refreshToken": first})
    ).status_code == 401  # a second retry is reuse
    assert (await api.client.post("/v1/auth/telebirr", json={"authCode": "test-nope"})).status_code == 401
    assert (
        await api.client.post("/v1/auth/telebirr", json={"authCode": f"{auth_code}-minor"})
    ).status_code == 403

    class Down(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError(f"down while sending {request.content!r}", request=request)

    api.telebirr.adapter._client._transport = Down()
    assert (await api.client.post("/v1/auth/telebirr", json={"authCode": auth_code})).status_code == 502
    log.debug("flow_end")

    async with api.engine.connect() as conn:
        name = (await conn.execute(text("SELECT display_name FROM users"))).scalar_one()
    out = capsys.readouterr().out
    assert '"event": "flow_end"' in out and '"event": "auth.login"' in out  # logging really was captured
    assert '"event": "auth.refresh_rejected"' in out and "REUSE_DETECTED" in out
    assert '"event": "auth.refresh_retried"' in out  # B16g
    secrets = [
        *_msisdn_spellings(MSISDN),
        name,
        name.split()[0] + " ",  # the first name followed by the surname
        auth_code,
        session["accessToken"],
        session["refreshToken"],
        rotated["accessToken"],
        rotated["refreshToken"],
        retried["accessToken"],
        retried["refreshToken"],
        me["displayName"],
        me["phoneMaskedOwn"],  # B22d: the owner's own mask (last 3 digits) is never logged
        me["phoneMaskedOwn"][-10:],
    ]
    for secret in secrets:
        assert secret not in out, f"PII/secret leaked into logs: {secret[:6]}…"
    assert not re.search(r"(?<!\d)9\d{8}(?!\d)", out.replace(str(me["userId"]), ""))  # any 9-digit mobile
    structlog.reset_defaults()


@pytest.mark.usefixtures("paid_flags_on")
async def test_b05_flows_log_no_pii(api: ApiRig, capsys: pytest.CaptureFixture[str]) -> None:
    """B05: join (paid, short, replayed), leave, my state, share, the lists, admin create/publish/list, a
    refused admin token and a phone number in a publish reason: nothing personal reaches the logs."""
    configure_logging("DEBUG", json=True)
    capsys.readouterr()
    log = get_logger("test")
    log.debug("flow_start")
    c = api.client
    session = await api.consented_session()
    await api.fund(session, 5000)
    poor = await api.consented_session("251911000400")
    paid = await api.scheduled_drop(entry_fee_santim=1000)
    free = await api.scheduled_drop(entry_fee_santim=0)
    key = uuid.uuid4()
    for _ in range(2):
        await c.post(f"/v1/drops/{paid}/registrations", headers=api.write_headers(session, key))
    await c.post(f"/v1/drops/{paid}/registrations", headers=api.write_headers(poor))  # INSUFFICIENT_FUNDS
    await c.post(f"/v1/drops/{free}/registrations", headers=api.write_headers(session))
    await c.delete(f"/v1/drops/{free}/registrations", headers=api.write_headers(session))
    await c.delete(f"/v1/drops/{paid}/registrations", headers=api.write_headers(session))  # CANNOT_LEAVE_PAID
    await c.get(f"/v1/drops/{paid}/me", headers=api.bearer(session))
    await c.get(f"/v1/drops/{paid}/share", headers=api.bearer(session))
    await c.get("/v1/drops", params={"status": "upcoming"}, headers=api.bearer(session))
    await c.get(f"/v1/drops/{paid}", headers=api.bearer(session))
    await c.get("/v1/admin/drops", headers=api.admin_headers("FINANCE"))
    phone_reason = "call +251 911 234 567 before"
    draft = await api.create_drop()
    await c.post(
        f"/v1/admin/drops/{draft['id']}/publish", json={"reason": phone_reason}, headers=api.admin_headers()
    )
    bad_admin = api.admin_headers("ROOT")
    await c.get("/v1/admin/drops", headers=bad_admin)
    log.debug("flow_end")

    async with api.engine.connect() as conn:
        names = [r[0] for r in await conn.execute(text("SELECT display_name FROM users"))]
    out = capsys.readouterr().out
    assert '"event": "flow_end"' in out
    secrets = [
        *_msisdn_spellings(MSISDN),
        *_msisdn_spellings("251911000400"),
        *names,
        session["accessToken"],
        poor["accessToken"],
        bad_admin["Authorization"].removeprefix("Bearer "),
        "911 234 567",
    ]
    for secret in secrets:
        assert secret not in out, f"PII/secret leaked into logs: {secret[:6]}…"
    structlog.reset_defaults()


async def test_b06_flows_log_no_pii(
    app_engine: AsyncEngine,
    clean_db: DbUrls,
    telebirr_keys: KeySet,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """B06: accepted, rejected and replayed bids, `useFreeToken: true` (ignored since B18a), the rate limits
    (429) and a Redis outage warning: no MSISDN, name, token, client IP or rate-limit key in the logs."""
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    rig, lifespan = await start_api(
        app_engine,
        telebirr_keys,
        clean_db,
        "redis://127.0.0.1:1/0",  # unreachable: the limiter warns once and falls back
        flush_redis=False,
        rate_limit_login_ip_count=2,
        rate_limit_me_writes_count=1,
        telebirr_max_in_flight=1,
    )
    try:
        configure_logging("DEBUG", json=True)
        capsys.readouterr()
        log = get_logger("test")
        log.debug("flow_start")
        c = rig.client
        drop = await live_drop(rig.engine, entry_fee_santim=1000)
        a, b = await make_bidders(
            rig.engine, rig.jwt_keys, rig.settings, drop, 2, entry_fee_santim=1000, show_masked_phone=True
        )
        await grant_tokens(rig.engine, b.user_id, 1)
        key = uuid.uuid4()
        await post_bid(c, a, drop, 1, key=key)
        await post_bid(c, a, drop, 1, key=key)  # replay
        await post_bid(c, a, drop, 2)  # 429 (700 ms) — no IP or key may be logged
        await post_bid(c, b, drop, 1, use_free_token=True)
        await post_bid(c, b, drop, 5)  # FEE_CHANGED
        forwarded = {"X-Forwarded-For": "203.0.113.77"}
        for n in range(3):  # the third is 429 for this client IP
            await c.post("/v1/auth/telebirr", json={"authCode": f"test-25191100050{n}"}, headers=forwarded)
        await c.patch("/v1/me/preferences", json={"smsReminders": True}, headers=a.headers())
        await c.patch("/v1/me/preferences", json={"smsReminders": False}, headers=a.headers())  # 429
        log.debug("flow_end")
        async with rig.engine.connect() as conn:
            people = list(await conn.execute(text("SELECT msisdn, display_name FROM users")))
    finally:
        await stop_api(rig, lifespan)
    out = capsys.readouterr().out
    assert '"event": "flow_end"' in out
    assert "ratelimit.redis_unavailable" in out  # the outage is logged (once), without keys
    secrets = [
        *(spelling for p in people for spelling in _msisdn_spellings(p.msisdn.removeprefix("+"))),
        *(p.display_name for p in people),
        a.token,
        b.token,
        "203.0.113.77",
        "rl:",  # a rate-limit key
    ]
    for secret in secrets:
        assert secret not in out, f"PII/secret leaked into logs: {secret[:6]}…"
    structlog.reset_defaults()


async def test_b07_flows_log_no_pii(
    app_engine: AsyncEngine,
    clean_db: DbUrls,
    telebirr_keys: KeySet,
    redis_url: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """B07: the engine (gate with refunds, start, close, phase.soon, a failing relay), and the two-admin
    commands with their reasons and refunds: no MSISDN, name, token or event payload in the logs."""
    from datetime import timedelta

    from tests._db import ADMIN_A, ADMIN_B
    from tests._drops import insert_drop, insert_product
    from tests._engine import running_engine, wait_until

    class DownPublisher:
        async def publish(self, channel: str, message: str) -> None:
            raise ConnectionError("redis is down")

    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    rig, lifespan = await start_api(app_engine, telebirr_keys, clean_db, redis_url)
    try:
        configure_logging("DEBUG", json=True)
        capsys.readouterr()
        log = get_logger("test")
        log.debug("flow_start")
        # the engine: one drop postponed (refunds), one started and closed with a winner
        async with rig.engine.begin() as conn:
            product = await insert_product(conn)
            postponed, _ = await insert_drop(
                conn, product, start_in=timedelta(minutes=5), min_registrations=9
            )
            played, _ = await insert_drop(
                conn,
                product,
                start_in=timedelta(seconds=1),
                phases=((0, 2),),
                entry_fee_santim=0,
                min_registrations=0,
            )
        await make_bidders(rig.engine, rig.jwt_keys, rig.settings, postponed, 2, entry_fee_santim=1000)
        a, b = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, played, 2, show_masked_phone=True)
        async with running_engine(clean_db, publisher=DownPublisher()):

            async def live() -> bool:
                async with rig.engine.connect() as conn:
                    s = (
                        await conn.execute(text("SELECT status FROM drops WHERE id = :d"), {"d": played})
                    ).scalar()
                return bool(s == "LIVE")

            await wait_until(live, within=10, what="the start")
            await post_bid(rig.client, a, played, 1)
            await post_bid(rig.client, b, played, 1)

            async def done() -> bool:
                async with rig.engine.connect() as conn:
                    s = (
                        await conn.execute(text("SELECT status FROM drops WHERE id = :d"), {"d": played})
                    ).scalar()
                return bool(s == "AWARDED")

            await wait_until(done, within=15, what="the close")
        # the commands: a pause request refused for personal data, then a cancel with refunds
        cancelled = await live_drop(rig.engine, entry_fee_santim=1000)
        await make_bidders(rig.engine, rig.jwt_keys, rig.settings, cancelled, 2, entry_fee_santim=1000)
        await rig.command(cancelled, "pause", reason="call +251 911 223 344 now", sub=ADMIN_A)
        await rig.two_admins(
            cancelled, "cancel", reason="the supplier cancelled", requester=ADMIN_A, approver=ADMIN_B
        )
        log.debug("flow_end")
        async with rig.engine.connect() as conn:
            people = list(await conn.execute(text("SELECT msisdn, display_name FROM users")))
    finally:
        await stop_api(rig, lifespan)
    out = capsys.readouterr().out
    assert '"event": "flow_end"' in out
    assert "relay_redis_unavailable" in out and "engine_action_done" in out
    secrets = [
        *(spelling for p in people for spelling in _msisdn_spellings(p.msisdn.removeprefix("+"))),
        *(p.display_name for p in people),
        a.token,
        b.token,
        "911 223 344",  # the refused reason
        a.handle,  # event payloads (handles) never reach the logs
        b.handle,
    ]
    for secret in secrets:
        assert secret not in out, f"PII/secret leaked into logs: {secret[:6]}…"
    structlog.reset_defaults()


async def test_b08_flows_log_no_pii(
    app_engine: AsyncEngine,
    clean_db: DbUrls,
    telebirr_keys: KeySet,
    redis_url: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """B08: tickets issued and redeemed (`?ticket=` in every connect URL), snapshots and bids of an opted-in
    bidder (masks), `you` messages, a bad ticket, a feed loss and resync, a session ended by refresh reuse and
    closed at the recheck: no ticket, token, MSISDN, mask, name or message payload in any log line."""
    from tests._engine import running_engine
    from tests._gateway import LiveClient, running_gateway, user_claims

    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    rig, lifespan = await start_api(
        app_engine,
        telebirr_keys,
        clean_db,
        redis_url,
        rate_limit_bid_interval_ms=1,
        rate_limit_bid_user_count=1000,
    )
    tickets: list[str] = []
    try:
        async with (
            running_engine(clean_db, redis_url),
            running_gateway(clean_db, redis_url, gateway_session_recheck_s=0.5) as gw,
        ):
            configure_logging("DEBUG", json=True)
            capsys.readouterr()
            log = get_logger("test")
            log.debug("flow_start")
            drop = await live_drop(rig.engine)
            a, b = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2, show_masked_phone=True)
            outsider_session = await rig.login("251911000731")  # B21a: a lobby socket
            session = await rig.login()  # a real session, to end it by refresh reuse
            for headers in (rig.bearer(outsider_session), rig.bearer(session)):
                resp = await rig.client.post("/v1/live/ticket", headers=headers)
                assert resp.status_code == 200
                tickets.append(resp.json()["ticket"])
            assert (await rig.client.post("/v1/live/ticket")).status_code == 401  # no spectator tickets
            spectator = await gw.client(ticket=tickets[0])
            signed_in = await gw.client(ticket=tickets[1])
            alice = await gw.client(await user_claims(rig.engine, a.user_id))
            for c in (spectator, signed_in, alice):
                await c.sub(drop)
            await post_bid(rig.client, a, drop, 1)
            await post_bid(rig.client, b, drop, 1)
            await alice.wait_for(lambda m: m["type"] == "you" and m["seq"] == 2)
            bad = await LiveClient.open(gw.url("x" * 43))
            assert await bad.wait_closed() == 4401
            await gw.redis.client_kill_filter(_type="pubsub")  # feed loss and resync
            await spectator.wait_for(lambda m: m["type"] == "lobby", since=1, within=10)
            old = session["refreshToken"]
            await rig.client.post("/v1/auth/refresh", json={"refreshToken": old})
            await age_refresh_tokens(rig.engine)  # outside B16g's lost-answer window
            await rig.client.post("/v1/auth/refresh", json={"refreshToken": old})  # reuse: revoked
            assert await signed_in.wait_closed(within=5) == 4401
            log.debug("flow_end")
            async with rig.engine.connect() as conn:
                people = list(await conn.execute(text("SELECT msisdn, display_name FROM users")))
            masks = sorted({r["phoneMask"] for m in alice.of("bid") for r in [m["bid"]] if r["phoneMask"]})
    finally:
        await stop_api(rig, lifespan)
    out = capsys.readouterr().out
    assert '"event": "flow_end"' in out
    assert "live_feed_down" in out and "live_resync" in out and "live_sessions_ended" in out
    assert masks, "the opted-in bidders' masks went out on the socket"
    secrets = [
        *(spelling for p in people for spelling in _msisdn_spellings(p.msisdn.removeprefix("+"))),
        *(p.display_name for p in people),
        *tickets,
        "x" * 43,  # the bad ticket
        a.token,
        b.token,
        session["accessToken"],
        session["refreshToken"],
        *masks,
        "•• •••",  # any mask at all
        a.handle,  # message payloads never reach the logs
        b.handle,
    ]
    for secret in secrets:
        assert secret not in out, f"PII/secret leaked into logs: {secret[:6]}…"
    structlog.reset_defaults()


async def test_b09_flows_log_no_pii(
    clean_db: DbUrls,
    telebirr_keys: KeySet,
    redis_url: str,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """B09: notifies that carry the payer's number and name (verified, forged, malformed, failing to process),
    reconciliation and settlement (a refund row with personal text): none of it reaches a log line or a
    Sentry message, though it is all stored (rule 11)."""
    import json
    from datetime import date

    import sentry_sdk

    from app.modules.topups import payments
    from app.shared.ports import SettlementReport
    from tests._payments import pay_rig

    payer, payer_name, trade = "251911556677", "Almaz Worku", "TRADE-SECRET-REF"
    personal = {"payerMsisdn": payer, "payerName": payer_name}
    alerts: list[str] = []
    monkeypatch.setattr(sentry_sdk, "capture_message", lambda msg, **_: alerts.append(str(msg)))
    async with pay_rig(clean_db, telebirr_keys, redis_url) as rig:
        configure_logging("DEBUG", json=True)
        capsys.readouterr()
        log = get_logger("test")
        log.debug("flow_start")
        session, _ = await rig.user()
        order = await rig.order(session, 5000)
        good = rig.signed({**await rig.payment_fields(order, tradeNo=trade), **personal})

        async def broken(*args: object, **kwargs: object) -> None:
            raise RuntimeError(f"failed on {payer} {payer_name}")

        with monkeypatch.context() as patched:
            patched.setattr(payments, "credit", broken)
            assert (await rig.hook(good)).status_code == 500
        assert (await rig.hook(good)).status_code == 200
        other = await rig.payment_fields(order, "49.00")
        await rig.hook(rig.signed({**other, **personal}, key="merchant"))  # forged
        await rig.hook(rig.signed({**other, **personal}))  # a case
        await rig.hook(rig.signed({**other, **personal, "status": payer_name}))  # signed but malformed
        refund = {**other, **personal, "notifyType": "REFUND", "failureCode": f"{payer_name} {payer}"}
        await rig.hook(rig.signed(refund))  # no notify of ours
        rows = [{"kind": "REFUND", "id": f"{payer_name} {payer}", "amount": "50.00"}]
        fetch = rig.api.telebirr.adapter.fetch_settlement

        async def with_a_personal_row(day: date) -> SettlementReport:
            report = await fetch(day)
            evidence = {**report.evidence, "rows": json.dumps(rows)}
            return SettlementReport(day, report.rows, evidence=evidence, bad_rows=(0,))

        rig.api.telebirr.adapter.fetch_settlement = with_a_personal_row  # type: ignore[method-assign]
        await rig.reconcile()
        await rig.settle()
        log.debug("flow_end")
        stored = await rig.count("SELECT count(*) FROM payment_events WHERE raw_bytes IS NOT NULL")
        people = await rig.rows("SELECT msisdn, display_name FROM users")
        token = session["accessToken"]
    out = capsys.readouterr().out
    assert '"event": "flow_end"' in out
    assert "finance_case" in out
    assert "unhandled_exception" in out
    assert stored >= 5
    assert alerts
    secrets = [
        *_msisdn_spellings(payer),
        payer_name,
        "Almaz",
        trade,
        '"payerName"',
        *(spelling for p in people for spelling in _msisdn_spellings(p.msisdn.removeprefix("+"))),
        *(p.display_name for p in people),
        token,
    ]
    for secret in secrets:
        assert secret not in out, f"PII/secret leaked into logs: {secret[:6]}…"
        assert not any(secret in alert for alert in alerts)
    structlog.reset_defaults()


async def test_b10_flows_log_no_pii(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """B10: the claim flow (contact phones, the KYC name, an address), the call desk, the jobs (forfeit,
    purge) and the notification sender, also with SMS failing: no number, name, place or text reaches a log
    line."""
    from datetime import timedelta

    from app.modules.claims.interface import forfeit_expired, purge_contacts
    from app.modules.notifications.interface import send_due
    from app.shared.ports import SmsUnavailable
    from tests._claims import (
        OTHER,
        PHONE,
        SLOT,
        attempt,
        awarded_drop,
        claim,
        claims_rig,
        deadline_passed,
        finished_back,
        patch,
    )
    from tests._notify import config, mock_push

    class _Down:
        async def send_sms(self, msisdn: str, text: str, *, purpose: str, locale: str) -> str:
            raise SmsUnavailable("down")

        async def aclose(self) -> None:
            return None

    async with claims_rig(clean_db, telebirr_keys, redis_url, push_mode="mock") as rig:
        configure_logging("DEBUG", json=True)
        capsys.readouterr()
        log = get_logger("test")
        log.debug("flow_start")
        won = await awarded_drop(rig, losers=1)
        await claim(rig, won, PHONE)
        await claim(rig, won, OTHER)
        await attempt(rig, won, "WRONG_NUMBER")  # UNREACHABLE: SMS + push queued
        await rig.client.post(won.url("/callback"), headers=won.winner.headers())
        await attempt(rig, won, "REACHED")
        await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
        await rig.client.get("/v1/admin/claims", headers=rig.admin_headers("SUPPORT"))
        now = await rig.db_now()
        await send_due(rig.engine, _Down(), mock_push(), config(), now=now)  # SMS fails, push goes
        await patch(rig, won, {"status": "FORFEITED", "reason": "winner declined the prize"})
        other = await awarded_drop(rig, losers=0, prefix="Late")
        await deadline_passed(clean_db.admin, other.drop_id)
        await forfeit_expired(rig.engine)
        await finished_back(clean_db.admin, won.drop_id, timedelta(days=91))
        await purge_contacts(rig.engine)
        log.debug("flow_end")
        async with rig.engine.connect() as conn:
            people = list(await conn.execute(text("SELECT msisdn, display_name FROM users")))
    out = capsys.readouterr().out
    assert '"event": "flow_end"' in out and "claims.contacts_purged" in out
    secrets = [
        *_msisdn_spellings(PHONE.removeprefix("+")),
        *_msisdn_spellings(OTHER.removeprefix("+")),
        SLOT["place"],
        *(spelling for p in people for spelling in _msisdn_spellings(p.msisdn.removeprefix("+"))),
        *(p.display_name for p in people),
        "couldn't reach you",
    ]
    for secret in secrets:
        assert secret not in out, f"PII leaked into logs: {secret[:6]}…"
    structlog.reset_defaults()


async def test_phone_login_logs_contain_no_pii(api: ApiRig, capsys: pytest.CaptureFixture[str]) -> None:
    """B16 criterion 3 (BACKLOG §4 B16; ADR-018 D3, D5): request, a wrong and a right verify, a replay, a
    replay with another code, a failed SMS, the lock and logout. No log line carries the number in any
    spelling, a code, a token, the sign-up token or the Idempotency-Key, and no stored row keeps a plain code
    or key. B16c criterion 8: check and suggest with the `Signup-Token` header (and a token in a query
    string), a sign-up's 422 and 409, the sign-up, its replay and the same key with another body; the used
    token's row keeps no number. B16d criterion 5: support's session revoke and its replay log neither the
    reason, the key nor the admin token. B16e criterion 4: a rename, its replay and the same key with another
    handle log neither the key nor a token. B21h (security-privacy MINOR 2): a verify and a sign-up whose row
    another request holds answer 503 at once, and the shared handler's `db_busy` line names neither the
    number, the token nor the key."""
    configure_logging("DEBUG", json=True)
    capsys.readouterr()
    log = get_logger("test")
    log.debug("flow_start")
    e164 = "+" + MSISDN
    new_number = "+251912000555"
    c = api.client
    await api.login()  # the telebirr mock makes the account for MSISDN, so its code signs in
    assert (await api.otp_request(e164)).status_code == 202
    code = api.sms.last_code(e164)
    wrong = f"{(int(code) + 1) % 1_000_000:06d}"
    key = uuid.uuid4()
    assert (await api.otp_verify(wrong, e164, key=uuid.uuid4())).status_code == 400
    signed = await api.otp_verify(code, e164, key=key)
    assert signed.status_code == 200, signed.text
    replayed = await api.otp_verify(code, e164, key=key)
    assert replayed.status_code == 200
    assert (await api.otp_verify(wrong, e164, key=key)).status_code == 422  # the key with another code
    assert (await api.otp_request(new_number)).status_code == 202
    new_code = api.sms.last_code(new_number)
    profile = await api.otp_verify(new_code, new_number)
    assert profile.json()["result"] == "PROFILE_REQUIRED"
    api.sms.fail_next = 1
    assert (await api.otp_request("+251912000556")).status_code == 503
    other = "+251912000557"
    assert (await api.otp_request(other)).status_code == 202
    for _ in range(3):
        await api.otp_verify(f"{(int(api.sms.last_code(other)) + 1) % 1_000_000:06d}", other)
    assert (await api.otp_request(other)).status_code == 429  # locked
    await api.otp_request("0912 not a number")
    first, second = signed.json()["session"], replayed.json()["session"]
    # B16c: the handle routes and sign-up with the new number's token
    token, signup_key = profile.json()["signupToken"], uuid.uuid4()
    taken = (await api.me(second))["handle"]
    with_token = {"Signup-Token": token}
    assert (
        await c.get("/v1/handles/check", params={"handle": "Selam_42"}, headers=with_token)
    ).status_code == 200
    assert (await c.get("/v1/handles/suggest", headers=with_token)).status_code == 200
    in_query = await c.get("/v1/handles/check", params={"handle": "Selam_42", "signupToken": token})
    assert in_query.status_code == 401
    body = {
        "signupToken": token,
        "handle": "Selam_42",
        "locale": "en",
        "smsReminders": True,
        "isAdult": True,
        "consentVersion": api.settings.consent_version,
    }
    keyed = {"Idempotency-Key": str(signup_key)}
    assert (await c.post("/v1/auth/signup", json={**body, "handle": "ab"}, headers=keyed)).status_code == 422
    assert (await c.post("/v1/auth/signup", json={**body, "handle": taken}, headers=keyed)).status_code == 409
    made = await c.post("/v1/auth/signup", json=body, headers=keyed)
    assert made.status_code == 201, made.text
    remade = await c.post("/v1/auth/signup", json=body, headers=keyed)
    assert remade.status_code == 201
    assert (await c.post("/v1/auth/signup", json={**body, "locale": "am"}, headers=keyed)).status_code == 422
    assert (await c.post("/v1/auth/logout", json={"refreshToken": second["refreshToken"]})).status_code == 204
    # B16d: support's revoke of the new account's sessions, and its replay; the reason is never logged
    new_user = (await api.me(remade.json()))["userId"]
    revoke_key, revoke_reason = uuid.uuid4(), "lost phone, support case QX-ZB"
    revoke_headers = api.admin_headers("SUPPORT", key=revoke_key)
    with_number = await c.post(  # a reason holding the number: 422, never echoed or logged
        f"/v1/admin/users/{new_user}/sessions/revoke",
        json={"reason": f"lost phone {new_number}"},
        headers=api.admin_headers("SUPPORT"),
    )
    assert with_number.status_code == 422 and new_number not in with_number.text
    for _ in range(2):
        revoked = await c.post(
            f"/v1/admin/users/{new_user}/sessions/revoke",
            json={"reason": revoke_reason},
            headers=revoke_headers,
        )
        assert revoked.status_code == 204, revoked.text
    # B16e: a rename (a fresh session of the first account), its replay, and the key with another handle
    renamer = await api.consented_session()
    rename_key = uuid.uuid4()
    rename_headers = {**api.bearer(renamer), "Idempotency-Key": str(rename_key)}
    for _ in range(2):
        renamed = await c.patch("/v1/me/handle", json={"handle": "Kebede_8"}, headers=rename_headers)
        assert renamed.status_code == 200, renamed.text
    assert (
        await c.patch("/v1/me/handle", json={"handle": "Kebede_9"}, headers=rename_headers)
    ).status_code == 422
    # B21h: the number's row and the (used) token's row held, as a running check or sign-up holds them: each
    # NOWAIT answers 503 before anything else is looked at
    hasher = AuthHasher(api.settings.auth_hash_secret)
    busy_verify_key, busy_signup_key = uuid.uuid4(), uuid.uuid4()
    async with api.engine.connect() as holder:
        await holder.execute(
            text("SELECT 1 FROM otp_numbers WHERE phone_hash = :p FOR UPDATE"), {"p": hasher.phone(e164)}
        )
        await holder.execute(
            text("SELECT 1 FROM signup_tokens WHERE token_hash = :h FOR UPDATE"),
            {"h": hasher.signup_token(token)},
        )
        assert (await api.otp_verify(code, e164, key=busy_verify_key)).status_code == 503
        busy = await c.post("/v1/auth/signup", json=body, headers={"Idempotency-Key": str(busy_signup_key)})
        assert busy.status_code == 503, busy.text
        await holder.rollback()
    log.debug("flow_end")

    out = capsys.readouterr().out
    assert '"event": "flow_end"' in out and '"event": "auth.otp_verify"' in out
    assert '"event": "auth.otp_request"' in out and '"event": "auth.logout"' in out
    assert '"event": "auth.signup"' in out
    assert '"event": "admin.sessions_revoked"' in out
    assert out.count('"event": "db_busy"') >= 2  # B21h: the two held rows' 503s were logged (safe fields)
    secrets = [
        *_msisdn_spellings(MSISDN),
        *_msisdn_spellings(new_number[1:]),
        *_msisdn_spellings(other[1:]),
        code,
        wrong,
        new_code,
        str(key),
        first["accessToken"],
        first["refreshToken"],
        second["accessToken"],
        second["refreshToken"],
        profile.json()["signupToken"],
        str(signup_key),
        made.json()["accessToken"],
        made.json()["refreshToken"],
        remade.json()["accessToken"],
        remade.json()["refreshToken"],
        str(revoke_key),
        revoke_reason,
        revoke_headers["Authorization"].removeprefix("Bearer "),
        str(rename_key),
        renamer["accessToken"],
        renamer["refreshToken"],
        str(busy_verify_key),
        str(busy_signup_key),
    ]
    for (
        secret
    ) in secrets:  # a code is 6 digits: only a 6-digit run on its own counts (timestamps hold others)
        found = (
            re.search(rf"(?<![0-9]){re.escape(secret)}(?![0-9])", out) if secret.isdigit() else secret in out
        )
        assert not found, f"PII/secret leaked into logs: {secret[:6]}…"
    async with api.engine.connect() as conn:
        stored = " ".join(
            [
                str(r)
                for table in ("otp_numbers", "otp_sends", "signup_tokens", "idempotency_keys", "audit_log")
                for r in (await conn.execute(text(f"SELECT * FROM {table}"))).all()
            ]
        )
        stored_tokens = (
            await conn.execute(text("SELECT * FROM signup_tokens WHERE used_at IS NOT NULL"))
        ).all()
    assert stored_tokens  # the sign-up's token, used
    plain = (
        code,
        wrong,
        new_code,
        str(key),
        token,
        str(signup_key),
        first["refreshToken"],
        made.json()["refreshToken"],
    )  # B16e's key is stored as every /me write's is (idempotency_keys): only never logged
    for secret in plain:
        assert secret not in stored, f"a plain secret was stored: {secret[:6]}…"
    for spelling in _msisdn_spellings(new_number[1:]):  # B16c: a used token's row keeps no number
        assert spelling not in " ".join(str(r) for r in stored_tokens), (
            f"the token kept a number: {spelling[:6]}…"
        )
    structlog.reset_defaults()


async def test_admin_user_routes_log_no_number(
    api: ApiRig,
    capsys: pytest.CaptureFixture[str],
    app_engine: AsyncEngine,
    clean_db: DbUrls,
    telebirr_keys: KeySet,
    redis_url: str,
) -> None:
    """B16a criterion 5: the admin user search (found, none, an invalid number, a reason with a number, the
    per-admin 429) and the test credit (200, its replay, 409): no log line carries a searched number in any
    spelling, and no stored row keeps one outside `users` (the audit row holds the reason and the match's id
    only)."""
    configure_logging("DEBUG", json=True)
    capsys.readouterr()
    log = get_logger("test")
    log.debug("flow_start")
    user_id = await api.user_id(await api.consented_session())  # the account holding MSISDN
    nobody, invalid = "251912000666", "0812345678"
    c = api.client
    read = api.admin_headers("FINANCE")
    del read["Idempotency-Key"]
    why = "demo account for the pilot"
    for phone in (f"+{MSISDN}", f"0{MSISDN[3:]}", f"+{nobody}", nobody[3:], invalid):
        resp = await c.post("/v1/admin/users/search", json={"phone": phone, "reason": why}, headers=read)
        assert resp.status_code in (200, 422), resp.text
    personal = await c.post(
        "/v1/admin/users/search", json={"phone": f"+{MSISDN}", "reason": f"for 0{MSISDN[3:]}"}, headers=read
    )
    assert personal.status_code == 422
    key = uuid.uuid4()
    path = f"/v1/admin/users/{user_id}/test-credit"
    for amount, status in ((90_000, 200), (90_000, 200), (20_000, 409)):
        headers = api.admin_headers("OPS", key=key if status == 200 else None)
        resp = await c.post(path, json={"amountSantim": amount, "reason": why}, headers=headers)
        assert resp.status_code == status, resp.text
    limited, lifespan = await start_api(
        app_engine, telebirr_keys, clean_db, redis_url, rate_limit_admin_search_count=1
    )
    try:  # the per-admin limit's 429, with the number in the body
        for status in (200, 429):
            resp = await limited.client.post(
                "/v1/admin/users/search", json={"phone": f"+{MSISDN}", "reason": why}, headers=read
            )
            assert resp.status_code == status, resp.text
    finally:
        await stop_api(limited, lifespan)
    log.debug("flow_end")

    out = capsys.readouterr().out
    assert '"event": "flow_end"' in out and '"event": "admin.user_search"' in out
    assert '"event": "admin.test_credit"' in out
    for spelling in (*_msisdn_spellings(MSISDN), *_msisdn_spellings(nobody), invalid, invalid[1:]):
        assert spelling not in out, f"a number leaked into logs: {spelling[:6]}…"
    rows: list[str] = []
    async with api.engine.connect() as conn:
        for table in ("audit_log", "admin_idempotency_keys", "ledger_entries", "wallets"):
            rows += [str(r) for r in (await conn.execute(text(f"SELECT * FROM {table}"))).all()]
    stored = " ".join(rows)
    for spelling in (*_msisdn_spellings(MSISDN)[:3], *_msisdn_spellings(nobody)[:3], invalid):
        assert spelling not in stored, f"a number was stored: {spelling[:6]}…"
    structlog.reset_defaults()

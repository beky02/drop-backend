"""Review R6 and X10 (S-H1, S-H2, S-L8, S-L9): what anyone, or a replay, can make us store is bounded."""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections.abc import AsyncIterator

import httpx
import pytest

from app.modules.topups import payments, webhooks
from tests._db import DbUrls
from tests._keys import APP_ID, KeySet
from tests._payments import PAYMENT_HOOK, PayRig, pay_rig

pytestmark = pytest.mark.slow

EVENTS = "SELECT count(*) FROM payment_events"


def _variants(body: bytes, n: int) -> list[bytes]:
    """The same signed message in other bytes: padding, and key order."""
    fields = json.loads(body)
    backwards = json.dumps(dict(reversed(list(fields.items())))).encode()
    return [(backwards if i % 2 else body) + b" " * i for i in range(n)]


# ---------------------------------------------------------------- signed messages: three copies kept
async def test_signed_replays_are_stored_three_times(pay: PayRig) -> None:
    session, user = await pay.user()
    order = await pay.order(session)
    body = await pay.pay_notify(order)
    for variant in _variants(body, 25):
        assert (await pay.hook(variant)).status_code == 200
    assert await pay.count(EVENTS) == 3
    assert await pay.ledger(user) == [("TOPUP_CREDIT", 5000)]
    assert await pay.cases() == set()


async def test_processed_replays_do_no_work(pay: PayRig, monkeypatch: pytest.MonkeyPatch) -> None:
    session, _ = await pay.user()
    body = await pay.pay_notify(await pay.order(session))
    for _ in range(3):
        assert (await pay.hook(body)).status_code == 200

    async def never(*_: object) -> None:
        raise AssertionError("settled again")

    monkeypatch.setattr(webhooks, "settle", never)
    assert (await pay.hook(body)).status_code == 200


async def test_never_swallows_a_message_that_failed(pay: PayRig, monkeypatch: pytest.MonkeyPatch) -> None:
    """The copies ran out while processing was failing: it is still processed, from the first stored copy."""
    session, user = await pay.user()
    order = await pay.order(session)
    body = await pay.pay_notify(order)

    async def broken(*_: object) -> None:
        raise RuntimeError("the database went away")

    monkeypatch.setattr(webhooks, "settle", broken)
    for _ in range(5):
        assert (await pay.hook(body)).status_code >= 500
    monkeypatch.setattr(webhooks, "settle", payments.settle)
    assert (await pay.hook(body)).status_code == 200
    assert await pay.balance(user) == 5000
    first = await pay.one("SELECT id FROM payment_events ORDER BY received_at, id LIMIT 1")
    assert (await pay.stored_order(order)).paid_event_id == first.id
    assert await pay.count(EVENTS) == 3


async def test_signed_malformed_is_bounded(pay: PayRig) -> None:
    body = pay.signed(await pay.payment_fields(uuid.uuid4(), status="SOMETHING"))
    for variant in _variants(body, 10):
        assert (await pay.hook(variant)).status_code == 400
    assert await pay.count(EVENTS) == 3
    assert await pay.count("SELECT count(*) FROM finance_cases") == 1


async def test_concurrent_copies_are_still_three(pay: PayRig) -> None:
    session, user = await pay.user()
    body = await pay.pay_notify(await pay.order(session))
    answers = await asyncio.gather(*(pay.hook(body) for _ in range(12)))
    assert [a.status_code for a in answers] == [200] * 12
    assert await pay.count(EVENTS) == 3
    assert await pay.ledger(user) == [("TOPUP_CREDIT", 5000)]


# ---------------------------------------------------------------- what counts as unverified
@pytest.mark.parametrize("what", ["other_merchant", "no_app_id", "no_type", "other_type", "answer"])
async def test_not_a_notify_of_ours_counts_as_unverified(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str, what: str
) -> None:
    async with pay_rig(clean_db, telebirr_keys, redis_url, rate_limit_webhook_invalid_ip_count=2) as rig:
        fields = await rig.payment_fields(uuid.uuid4())
        if what == "other_merchant":
            fields["appId"] = "some-other-merchant"
        elif what == "no_app_id":
            del fields["appId"]
        elif what == "no_type":
            del fields["notifyType"]
        elif what == "other_type":
            fields["notifyType"] = "MARKETING"
        else:
            fields = {"appId": APP_ID, "merchOrderId": str(uuid.uuid4()), "error": "ORDER_NOT_FOUND"}
        body = rig.signed(fields)
        assert [(await rig.hook(body)).status_code for _ in range(3)] == [400, 400, 429]
        events = await rig.rows("SELECT * FROM payment_events")
        assert [e.signature_valid for e in events] == [False, False]
        assert await rig.cases() == set()


async def test_refund_notify_is_never_limited_away(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> None:
    """ADR-016: telebirr's signed word of a refund is kept, and is a case."""
    async with pay_rig(clean_db, telebirr_keys, redis_url, rate_limit_webhook_invalid_ip_count=1) as rig:
        assert (await rig.hook(b"junk")).status_code == 400  # the budget of unverified bodies is spent
        fields = await rig.payment_fields(uuid.uuid4())
        fields |= {"notifyType": "REFUND", "status": "SUCCEEDED", "refundRequestNo": str(uuid.uuid4())}
        assert [(await rig.hook(rig.signed(fields))).status_code for _ in range(2)] == [400, 400]
        kept = await rig.rows("SELECT signature_valid FROM payment_events ORDER BY received_at")
        assert [e.signature_valid for e in kept] == [False, True, True]
        assert await rig.cases() == {"WEBHOOK_MALFORMED"}  # it names no order of ours


@pytest.mark.parametrize("size", [1, 1024, 1025, 8192])
async def test_unverified_keeps_1_kib_size_and_hash(pay: PayRig, size: int) -> None:
    body = b"x" * size
    assert (await pay.hook(body)).status_code == 400
    event = await pay.one("SELECT * FROM payment_events")
    assert bytes(event.raw_bytes) == body[:1024]
    assert event.body_size == size
    assert bytes(event.body_sha256) == hashlib.sha256(body).digest()


async def test_cut_body_claims_no_size(pay: PayRig) -> None:
    """S-L9: what we didn't read has no size and no hash."""
    assert (await pay.hook(b"x" * 20_000)).status_code == 400
    event = await pay.one("SELECT * FROM payment_events")
    assert (len(bytes(event.raw_bytes)), event.body_size, event.body_sha256) == (1024, None, None)


# ---------------------------------------------------------------- budgets
async def _from(rig: PayRig, address: str, body: bytes) -> int:
    app = rig.api.client._transport.app  # type: ignore[attr-defined]
    transport = httpx.ASGITransport(app=app, client=(address, 40000))
    async with httpx.AsyncClient(transport=transport, base_url="http://api") as client:
        return (await client.post(PAYMENT_HOOK, content=body)).status_code


async def test_ipv6_site_shares_a_budget(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> None:
    async with pay_rig(clean_db, telebirr_keys, redis_url, rate_limit_webhook_invalid_net_count=4) as rig:
        codes = [await _from(rig, f"2001:db8:1:{n:x}::1", b"forged") for n in range(6)]
        assert codes == [400] * 4 + [429] * 2
        assert await _from(rig, "2001:db8:2::1", b"forged") == 400  # another /48
        assert await rig.count(EVENTS) == 5


async def test_everyone_shares_the_global_budget(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> None:
    async with pay_rig(clean_db, telebirr_keys, redis_url, rate_limit_webhook_invalid_all_count=4) as rig:
        codes = [await _from(rig, f"203.0.113.{n}", b"forged") for n in range(1, 7)]
        assert codes == [400] * 4 + [429] * 2
        assert await rig.count(EVENTS) == 4
        session, user = await rig.user()
        assert (await rig.pay(await rig.order(session))).status_code == 200  # a verified one is never limited
        assert await rig.balance(user) == 5000


async def test_exhausted_budget_alerts_once(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    alerts: list[str] = []
    monkeypatch.setattr("sentry_sdk.capture_message", lambda message, **_: alerts.append(message))
    async with pay_rig(clean_db, telebirr_keys, redis_url, rate_limit_webhook_invalid_ip_count=1) as rig:
        for _ in range(8):
            await rig.hook(b"forged")
    assert alerts == ["unverified webhook bodies over their limit"]


# ---------------------------------------------------------------- X10
async def test_body_has_a_read_deadline(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> None:
    async def dribble() -> AsyncIterator[bytes]:
        yield b"{"
        await asyncio.sleep(3.0)  # B13a: 10x the 0.3 s read deadline; cut at 0.3 s, it costs nothing
        yield b"}"

    async with pay_rig(clean_db, telebirr_keys, redis_url, webhook_read_timeout_s=0.3) as rig:
        resp = await rig.api.client.post(PAYMENT_HOOK, content=dribble())
        assert (resp.status_code, resp.json()["code"]) == (400, "VALIDATION")
        assert await rig.count(EVENTS) == 0

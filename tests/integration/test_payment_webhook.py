"""B09 criteria 1 and 2: `POST /webhooks/telebirr/payment` on the real app and DB, with the mock's bodies."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.modules.topups import payments, webhooks
from app.shared.db import create_engine
from tests._db import DbUrls, set_test_flags
from tests._keys import APP_ID, KeySet
from tests._payments import PAYMENT_HOOK, PayRig, pay_rig

pytestmark = pytest.mark.slow

CREDITS = "SELECT count(*) FROM ledger_entries WHERE type = 'TOPUP_CREDIT'"
EVENTS = "SELECT * FROM payment_events ORDER BY received_at, id"


# ---------------------------------------------------------------- criterion 1
async def test_same_notify_three_times_one_credit(pay: PayRig) -> None:
    """Criterion 1: the same body ×3 → three 200s, three stored events, one credit."""
    session, user = await pay.user()
    order = await pay.order(session, 5000)
    body = await pay.pay_notify(order)
    for _ in range(3):
        resp = await pay.hook(body)
        assert resp.status_code == 200, resp.text
        assert resp.content == b""
    events = await pay.rows(EVENTS)
    assert len(events) == 3
    for event in events:
        assert (event.signature_valid, event.merch_order_id) == (True, order)
        assert bytes(event.raw_bytes) == body
        assert event.raw_body == json.loads(body)
    assert await pay.ledger(user) == [("TOPUP_CREDIT", 5000)]
    assert await pay.balance(user) == 5000
    stored = await pay.stored_order(order)
    assert (stored.status, stored.credit_outcome) == ("PAID", "CREDITED")
    assert stored.paid_event_id == events[0].id
    assert await pay.cases() == set()


async def test_repeat_with_a_new_signature_one_credit(pay: PayRig) -> None:
    """A retry is a different body (PSS is randomised, the time moves): still one credit."""
    session, user = await pay.user()
    order = await pay.order(session, 5000)
    for trade in ("T1", "T1"):
        body = pay.signed(await pay.payment_fields(order, tradeNo=trade))
        assert (await pay.hook(body)).status_code == 200
    assert await pay.ledger(user) == [("TOPUP_CREDIT", 5000)]


# ---------------------------------------------------------------- criterion 2
FORGERIES = [
    "other_key",
    "changed_amount",
    "changed_order",
    "no_sign",
    "wrong_sign_type",
    "not_json",
    "deep_nesting",
    "nul",
    "lone_surrogate",
    "huge_number",
    "empty",
    "oversized",
]


@pytest.mark.parametrize("forgery", FORGERIES)
async def test_forged_notify_stored_no_credit_400(pay: PayRig, forgery: str) -> None:
    """Criterion 2: stored with `signature_valid=false`, nothing else touched, 400."""
    session, user = await pay.user()
    order = await pay.order(session, 5000)
    fields = await pay.payment_fields(order)
    real = json.loads(pay.signed(fields))
    bodies = {
        "other_key": pay.signed(fields, key="merchant"),
        "changed_amount": json.dumps({**real, "amount": "500.00"}).encode(),
        "changed_order": json.dumps({**real, "merchOrderId": str(uuid.uuid4())}).encode(),
        "no_sign": json.dumps(fields).encode(),
        "wrong_sign_type": json.dumps({**real, "sign_type": "NONE"}).encode(),
        "not_json": b"merchOrderId=1&status=PAID \xff\xfe",
        "deep_nesting": b"[" * 8192,
        "nul": json.dumps({**real, "tradeNo": "T\x00"}).encode(),
        "lone_surrogate": b'{"tradeNo":"\\ud800","sign":"x"}',
        "huge_number": b'{"amount":1e999999}',
        "empty": b"",
        "oversized": json.dumps({**real, "pad": "x" * 9000}).encode(),
    }
    body = bodies[forgery]
    before = await pay.stored_order(order)

    resp = await pay.hook(body)

    assert resp.status_code == 400, resp.text
    assert resp.headers["content-type"] == "application/problem+json"
    assert resp.json()["code"] == "VALIDATION"
    assert "merchOrderId" not in resp.text  # never echoed
    (event,) = await pay.rows(EVENTS)
    assert event.signature_valid is False
    assert event.merch_order_id is None  # an attacker's word is not an index entry
    assert bytes(event.raw_bytes) == body[:1024]  # what is kept of an unverified body (review R6)
    # a body cut at the limit has no known size (review X10)
    assert event.body_size == (None if len(body) > 8192 else len(body))
    assert event.raw_body == {}
    assert await pay.stored_order(order) == before
    assert await pay.ledger(user) == []
    assert await pay.cases() == set()


async def test_forged_cannot_be_the_evidence_of_a_payment(pay: PayRig) -> None:
    """The stored forgery doesn't help even a buggy caller mark the order PAID (0006)."""
    session, _ = await pay.user()
    order = await pay.order(session, 5000)
    await pay.hook(pay.signed(await pay.payment_fields(order), key="merchant"))
    (event,) = await pay.rows(EVENTS)
    with pytest.raises(Exception, match="needs the verified telebirr event"):
        async with pay.engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE topup_orders SET status = 'PAID', paid_at = clock_timestamp(), "
                    "paid_event_id = :e, credit_outcome = 'CREDITED' WHERE id = :o"
                ),
                {"e": event.id, "o": order},
            )


async def test_invalid_notifies_rate_limited_valid_never(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> None:
    async with pay_rig(clean_db, telebirr_keys, redis_url, rate_limit_webhook_invalid_ip_count=3) as rig:
        session, user = await rig.user()
        junk = [(await rig.hook(b"forged")).status_code for _ in range(5)]
        assert junk == [400, 400, 400, 429, 429]
        limited = await rig.hook(b"forged")
        assert limited.json()["code"] == "RATE_LIMITED"
        assert int(limited.headers["Retry-After"]) >= 1
        assert await rig.count("SELECT count(*) FROM payment_events") == 3  # a 429 stores nothing
        for _ in range(5):  # telebirr's own notifies from the same address still land
            order = await rig.order(session, 1000)
            assert (await rig.pay(order)).status_code == 200
        assert await rig.balance(user) == 5000
        assert await rig.violations() == []


# ---------------------------------------------------------------- 200 only after commit
async def test_commit_failure_is_not_200_event_kept(pay: PayRig, monkeypatch: pytest.MonkeyPatch) -> None:
    session, user = await pay.user()
    order = await pay.order(session, 5000)
    body = await pay.pay_notify(order)

    async def broken(*args: object, **kwargs: object) -> None:
        raise RuntimeError("the database went away")

    with monkeypatch.context() as patched:
        patched.setattr(payments, "credit", broken)
        failed = await pay.hook(body)
    assert failed.status_code == 500
    assert await pay.count("SELECT count(*) FROM payment_events") == 1  # the event is kept
    assert (await pay.stored_order(order)).status == "PENDING"  # PAID and the credit: both or neither
    assert await pay.ledger(user) == []
    assert (await pay.hook(body)).status_code == 200  # telebirr retries
    assert await pay.ledger(user) == [("TOPUP_CREDIT", 5000)]


async def test_200_is_sent_after_the_commit(
    pay: PayRig, clean_db: DbUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When the response object is made, another session already sees the credit."""
    session, _ = await pay.user()
    order = await pay.order(session, 5000)
    body = await pay.pay_notify(order)
    other = create_engine(clean_db.readonly, pool_size=1, max_overflow=0)
    real = webhooks.handle
    seen: list[int] = []

    async def then_look(*args: object, **kwargs: object) -> None:
        await real(*args, **kwargs)  # type: ignore[arg-type]
        async with other.connect() as conn:
            seen.append(int((await conn.execute(text(CREDITS))).scalar_one()))

    monkeypatch.setattr(webhooks, "handle", then_look)
    try:
        assert (await pay.hook(body)).status_code == 200
    finally:
        await other.dispose()
    assert seen == [1]


async def test_busy_wallet_is_503_then_retry(pay: PayRig) -> None:
    session, user = await pay.user()
    await pay.fund(user, 100)
    order = await pay.order(session, 5000)
    body = await pay.pay_notify(order)
    async with pay.engine.connect() as holder:
        await holder.begin()
        await holder.execute(text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": user})
        busy = await pay.hook(body)
        await holder.rollback()
    assert busy.status_code == 503
    assert int(busy.headers["Retry-After"]) >= 1
    assert (await pay.hook(body)).status_code == 200
    assert await pay.balance(user) == 5100


# ---------------------------------------------------------------- signed, but not a credit
@pytest.mark.parametrize("amount", ["49.99", "500.00"])
async def test_amount_mismatch_case_no_credit(pay: PayRig, amount: str) -> None:
    session, user = await pay.user()
    order = await pay.order(session, 5000)
    assert (await pay.hook(pay.signed(await pay.payment_fields(order, amount)))).status_code == 200
    stored = await pay.stored_order(order)
    assert (stored.status, stored.next_check_at) == ("PENDING", None)  # and it will never expire as unpaid
    assert await pay.ledger(user) == []
    assert await pay.cases() == {"PAYMENT_AMOUNT_MISMATCH"}


async def test_unknown_order_case_no_credit(pay: PayRig) -> None:
    unknown = uuid.uuid4()
    for _ in range(2):
        assert (await pay.hook(pay.signed(await pay.payment_fields(unknown)))).status_code == 200
    cases = await pay.rows("SELECT * FROM finance_cases")
    assert [(c.kind, c.subject_id, c.amount_santim) for c in cases] == [
        ("PAYMENT_UNKNOWN_ORDER", unknown, 5000)
    ]
    assert await pay.count(CREDITS) == 0


async def test_trade_no_reused_case_no_credit(pay: PayRig) -> None:
    session, user = await pay.user()
    first, second = await pay.order(session, 5000), await pay.order(session, 5000)
    for order in (first, second):
        body = pay.signed(await pay.payment_fields(order, tradeNo="SAME"))
        assert (await pay.hook(body)).status_code == 200
    assert await pay.ledger(user) == [("TOPUP_CREDIT", 5000)]
    assert (await pay.stored_order(second)).status == "PENDING"
    assert await pay.cases() == {"PAYMENT_TRADE_NO_REUSED"}


async def test_second_trade_no_on_a_paid_order_is_a_conflict(pay: PayRig) -> None:
    session, user = await pay.user()
    order = await pay.order(session, 5000)
    for trade in ("FIRST", "SECOND"):
        body = pay.signed(await pay.payment_fields(order, tradeNo=trade))
        assert (await pay.hook(body)).status_code == 200
    assert await pay.ledger(user) == [("TOPUP_CREDIT", 5000)]
    assert (await pay.stored_order(order)).telebirr_trade_no == "FIRST"
    assert await pay.cases() == {"PAYMENT_CONFLICT"}


async def test_failed_never_overrides_paid(pay: PayRig) -> None:
    session, user = await pay.user()
    (order,) = await pay.credited(session, 5000)
    body = pay.signed(await pay.payment_fields(order, status="FAILED"))
    assert (await pay.hook(body)).status_code == 200
    assert (await pay.stored_order(order)).status == "PAID"
    assert await pay.balance(user) == 5000


@pytest.mark.parametrize("closed", ["FAILED", "EXPIRED"])
async def test_late_paid_after_failed_or_expired_credits(pay: PayRig, closed: str) -> None:
    session, user = await pay.user()
    order = await pay.order(session, 5000)
    body = pay.signed(await pay.payment_fields(order, status=closed))
    assert (await pay.hook(body)).status_code == 200
    stored = await pay.stored_order(order)
    assert stored.status == closed
    assert stored.next_check_at is not None  # plan D30: still asked about until it is 24 h old
    assert (await pay.hook(pay.signed(await pay.payment_fields(order)))).status_code == 200
    assert (await pay.stored_order(order)).status == "PAID"
    assert await pay.ledger(user) == [("TOPUP_CREDIT", 5000)]


@pytest.mark.parametrize("change", [{"status": "PAYING"}, {"tradeNo": "T\x00"}, {"amount": "50"}])
async def test_signed_but_malformed(pay: PayRig, change: dict[str, str]) -> None:
    session, user = await pay.user()
    order = await pay.order(session, 5000)
    body = pay.signed({**await pay.payment_fields(order), **change})
    for _ in range(2):
        assert (await pay.hook(body)).status_code == 400
    events = await pay.rows(EVENTS)
    assert [(e.signature_valid, bytes(e.raw_bytes)) for e in events] == [(True, body)] * 2
    if "\x00" in "".join(change.values()):
        assert events[0].raw_body == {}  # jsonb can't hold it; the bytes can
    assert await pay.count("SELECT count(*) FROM finance_cases WHERE kind = 'WEBHOOK_MALFORMED'") == 1
    assert await pay.ledger(user) == []


async def test_refund_notify_on_the_payment_url(pay: PayRig) -> None:
    session, _ = await pay.user()
    order = await pay.order(session, 5000)
    fields = await pay.payment_fields(order)
    fields |= {"notifyType": "REFUND", "status": "SUCCEEDED", "refundRequestNo": str(uuid.uuid4())}
    assert (await pay.hook(pay.signed(fields))).status_code == 400  # counts as unverified (review R6)
    assert (await pay.stored_order(order)).status == "PENDING"
    assert await pay.cases() == {"WEBHOOK_WRONG_KIND"}


# ---------------------------------------------------------------- plan D16
@pytest.mark.parametrize("when", ["two_days_old", "ten_minutes_ahead", "undated"])
async def test_stale_notify_queries_before_credit(pay: PayRig, when: str) -> None:
    session, user = await pay.user()
    order = await pay.order(session, 5000)
    await pay.lose_notify(order)  # telebirr does have the money
    now = await pay.api.db_now()
    sent = {
        "two_days_old": (now - timedelta(days=2)).isoformat(),
        "ten_minutes_ahead": (now + timedelta(minutes=10)).isoformat(),
        "undated": "n/a",
    }[when]
    body = pay.signed(await pay.payment_fields(order, notifyTime=sent))
    assert (await pay.hook(body)).status_code == 200
    assert await pay.ledger(user) == []  # it doesn't decide by itself
    assert await pay.reconcile() == 1  # due at once, not in 2 minutes
    assert await pay.ledger(user) == [("TOPUP_CREDIT", 5000)]
    evidence = await pay.one(
        "SELECT e.source FROM topup_orders o JOIN payment_events e ON e.id = o.paid_event_id WHERE o.id = :o",
        o=order,
    )
    assert evidence.source == "query"


async def test_replayed_old_paid_for_an_unpaid_order_credits_nothing(pay: PayRig) -> None:
    session, user = await pay.user()
    order = await pay.order(session, 5000)
    old = (await pay.api.db_now() - timedelta(days=3)).isoformat()
    body = pay.signed(await pay.payment_fields(order, notifyTime=old))
    assert (await pay.hook(body)).status_code == 200
    await pay.reconcile()  # telebirr says PENDING
    assert await pay.ledger(user) == []
    assert (await pay.stored_order(order)).status == "PENDING"


# ---------------------------------------------------------------- flag and cap
async def test_paid_order_credited_after_flag_off(pay: PayRig) -> None:
    """ADR-009: never check TOPUP_ENABLED on the credit path."""
    session, user = await pay.user()
    order = await pay.order(session, 5000)
    await set_test_flags(pay.urls, TOPUP_ENABLED=False, PAID_BIDDING_ENABLED=False)
    assert (await pay.pay(order)).status_code == 200
    assert await pay.ledger(user) == [("TOPUP_CREDIT", 5000)]


async def test_paid_over_cap_auto_refunded_not_credited(pay: PayRig) -> None:
    """Plan D2: money that arrives over the cap goes straight back to telebirr."""
    session, user = await pay.user()
    order = await pay.order(session, 20_000)
    await pay.fund(user, 90_000)  # the room went between creating and paying
    assert (await pay.pay(order)).status_code == 200
    assert await pay.ledger(user) == [("TEST_CREDIT", 90_000)]
    (refund,) = await pay.refunds()
    assert (refund.kind, refund.order_id, refund.amount_santim, refund.return_id) == (
        "OVER_CAP",
        order,
        20_000,
        None,
    )
    shown = (await pay.poll(session, order)).json()
    assert (shown["status"], shown["notCreditedReason"], shown["balanceAfterSantim"]) == (
        "PAID",
        "BALANCE_CAP",
        None,
    )
    assert (await pay.wallet(session))["refundableSantim"] == 0  # not the user's to return
    assert await pay.send_refunds() == 1
    assert pay.mock.orders[str(order)].refunded_santim == 20_000
    assert (await pay.stored_order(order)).refunded_santim == 20_000
    assert await pay.balance(user) == 90_000
    assert await pay.cases() == {"PAYMENT_OVER_CAP"}


async def test_webhook_needs_no_session_or_key(pay: PayRig) -> None:
    session, _ = await pay.user()
    order = await pay.order(session, 5000)
    body = await pay.pay_notify(order)
    resp = await pay.api.client.post(PAYMENT_HOOK, content=body)  # no Authorization, key or content type
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "no-store"
    assert APP_ID.encode() not in resp.content

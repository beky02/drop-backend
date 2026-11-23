"""B09 criterion 3 and plan D1: a lost notify is found by asking telebirr."""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest

from app.adapters.telebirr.mock import MockTelebirr
from tests._keys import APP_ID, SHORT_CODE, mock_telebirr
from tests._payments import PayRig

pytestmark = pytest.mark.slow

ASKED = "SELECT check_count FROM topup_orders WHERE id = :o"


async def test_lost_notify_credited_by_reconciliation(pay: PayRig) -> None:
    """Criterion 3: the user paid and telebirr's notify never came."""
    session, user = await pay.user()
    order = await pay.order(session, 5000)
    await pay.lose_notify(order)
    assert await pay.reconcile() == 0  # not before it is 2 minutes old
    assert await pay.balance(user) == 0
    await pay.age_order(order, 121)

    assert await pay.reconcile() == 1

    assert await pay.ledger(user) == [("TOPUP_CREDIT", 5000)]
    stored = await pay.stored_order(order)
    assert (stored.status, stored.credit_outcome, stored.next_check_at) == ("PAID", "CREDITED", None)
    event = await pay.one("SELECT * FROM payment_events WHERE id = :e", e=stored.paid_event_id)
    assert (event.source, event.signature_valid, event.merch_order_id) == ("query", True, order)
    polled = (await pay.poll(session, order)).json()
    assert (polled["status"], polled["balanceAfterSantim"]) == ("PAID", 5000)


async def test_due_two_minutes_after_creation(pay: PayRig) -> None:
    session, _ = await pay.user()
    stored = await pay.stored_order(await pay.order(session))
    assert stored.next_check_at - stored.created_at == timedelta(minutes=2)


@pytest.mark.parametrize(
    ("age_s", "gaps_s"), [(130, {55}), (899, {55}), (901, {55, 115, 175}), (40_000, {55, 115, 175})]
)
async def test_answer_sets_the_next_check(pay: PayRig, age_s: int, gaps_s: set[int]) -> None:
    """The stored schedule is core's, so the criterion's proof (unit test) holds for the real job. Tests run
    unaligned: the run's start is its tick, and the next check is 5 s before a later one (B09b)."""
    session, _ = await pay.user()
    order = await pay.order(session)
    await pay.age_order(order, age_s)
    before = await pay.api.db_now()
    assert await pay.reconcile() == 1
    after = await pay.api.db_now()
    stored = await pay.stored_order(order)
    assert any(
        before + timedelta(seconds=g) <= stored.next_check_at <= after + timedelta(seconds=g) for g in gaps_s
    )
    assert stored.check_lease_until is None
    assert await pay.reconcile() == 0  # not due again before then


async def test_notify_after_reconciliation_one_credit(pay: PayRig) -> None:
    session, user = await pay.user()
    order = await pay.order(session, 5000)
    body = await pay.pay_notify(order)
    await pay.age_order(order, 121)
    await pay.reconcile()
    assert (await pay.hook(body)).status_code == 200
    assert await pay.ledger(user) == [("TOPUP_CREDIT", 5000)]
    assert await pay.cases() == set()


async def test_failed_at_telebirr_marks_failed(pay: PayRig) -> None:
    session, user = await pay.user()
    order = await pay.order(session)
    await pay.lose_notify(order, "fail")
    await pay.age_order(order, 121)
    await pay.reconcile()
    stored = await pay.stored_order(order)
    assert stored.status == "FAILED"
    assert stored.next_check_at is not None  # plan D30
    assert await pay.balance(user) == 0


async def test_expires_only_after_an_answer(pay: PayRig) -> None:
    session, _ = await pay.user()
    young, old = await pay.order(session), await pay.order(session)
    await pay.age_order(young, 23 * 3600)
    await pay.age_order(old, 24 * 3600 + 1)
    assert await pay.reconcile() == 2
    assert (await pay.stored_order(young)).status == "PENDING"
    closed = await pay.stored_order(old)
    assert (closed.status, closed.next_check_at) == ("EXPIRED", None)


async def test_order_telebirr_never_got_expires(pay: PayRig) -> None:
    session, _ = await pay.user()
    order = await pay.order(session)
    del pay.mock.orders[str(order)]
    await pay.age_order(order, 24 * 3600 + 1)
    await pay.reconcile()
    assert (await pay.stored_order(order)).status == "EXPIRED"


class _Down(httpx.AsyncBaseTransport):
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)


async def test_outage_never_expires(pay: PayRig) -> None:
    session, _ = await pay.user()
    order = await pay.order(session)
    await pay.age_order(order, 3 * 24 * 3600)
    down = mock_telebirr(pay.keys, transport=_Down()).adapter
    try:
        from app.entrypoints.worker import reconcile_topups

        assert await reconcile_topups(pay.worker_ctx(down)) == 1
    finally:
        await down.aclose()
    stored = await pay.stored_order(order)
    assert stored.status == "PENDING"
    assert stored.next_check_at is not None  # it will be asked again


async def test_unsigned_paid_answer_credits_nothing(pay: PayRig) -> None:
    """Plan D8: a PAID that telebirr didn't sign is no payment."""
    session, user = await pay.user()
    order = await pay.order(session)
    await pay.age_order(order, 121)
    answer = {"appId": APP_ID, "merchOrderId": str(order), "status": "PAID", "amount": "50.00"}
    liar = MockTelebirr(
        base_url="http://telebirr",
        app_id=APP_ID,
        short_code=SHORT_CODE,
        merchant_private_key=pay.keys.merchant_private(),
        telebirr_public_key=pay.keys.telebirr_public(),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=answer)),
    )
    try:
        from app.entrypoints.worker import reconcile_topups

        await reconcile_topups(pay.worker_ctx(liar))
    finally:
        await liar.aclose()
    assert await pay.balance(user) == 0
    assert (await pay.stored_order(order)).status == "PENDING"


async def test_two_workers_one_query(pay: PayRig) -> None:
    import asyncio

    session, user = await pay.user()
    orders = [await pay.order(session, 1000) for _ in range(12)]
    for order in orders:
        await pay.lose_notify(order)
        await pay.age_order(order, 121)
    runs = await asyncio.gather(*(pay.reconcile() for _ in range(3)))
    assert sum(runs) == 12
    for order in orders:
        assert (await pay.one(ASKED, o=order)).check_count == 1
    assert await pay.balance(user) == 12_000


async def test_one_bad_order_never_stops_the_others(pay: PayRig) -> None:
    session, user = await pay.user()
    bad, good = await pay.order(session, 5000), await pay.order(session, 1000)
    for order in (bad, good):
        await pay.lose_notify(order)
        await pay.age_order(order, 121)
    pay.mock.orders[str(bad)].amount_santim = 4999
    await pay.reconcile()
    assert await pay.balance(user) == 1000
    stored = await pay.stored_order(bad)
    assert (stored.status, stored.next_check_at) == ("PENDING", None)  # a person decides now
    assert await pay.cases() == {"PAYMENT_AMOUNT_MISMATCH"}


async def test_reconciliation_ignores_the_flag(pay: PayRig) -> None:
    from tests._db import set_test_flags

    session, user = await pay.user()
    order = await pay.order(session, 5000)
    await pay.lose_notify(order)
    await pay.age_order(order, 121)
    await set_test_flags(pay.urls, TOPUP_ENABLED=False)
    await pay.reconcile()
    assert await pay.balance(user) == 5000


# ---------------------------------------------------------------- plan D30: closed isn't final until 24 h
@pytest.mark.parametrize("closed", ["FAILED", "EXPIRED"])
async def test_lost_notify_after_failed_or_expired_still_found(pay: PayRig, closed: str) -> None:
    """Criterion 3 for a payment telebirr takes after it told us FAILED: its notify is lost too."""
    session, user = await pay.user()
    order = await pay.order(session, 5000)
    body = pay.signed(await pay.payment_fields(order, status=closed))
    assert (await pay.hook(body)).status_code == 200
    await pay.age_order(order, 121)
    assert await pay.reconcile() == 1  # nothing paid yet
    assert (await pay.stored_order(order)).status == closed
    await pay.lose_notify(order)
    await pay.age_order(order, 300)
    assert await pay.reconcile() == 1
    assert await pay.ledger(user) == [("TOPUP_CREDIT", 5000)]


async def test_closed_order_is_left_alone_at_24_h(pay: PayRig) -> None:
    session, _ = await pay.user()
    order = await pay.order(session)
    await pay.lose_notify(order, "fail")
    await pay.age_order(order, 121)
    await pay.reconcile()
    await pay.age_order(order, 24 * 3600)
    assert await pay.reconcile() == 1
    stored = await pay.stored_order(order)
    assert (stored.status, stored.next_check_at) == ("FAILED", None)
    await pay.age_order(order, 3600)
    assert await pay.reconcile() == 0


async def test_failed_notify_after_24_h_stops_checking(pay: PayRig) -> None:
    """Asked once more, then never again (review X1: the notify doesn't own the schedule)."""
    session, _ = await pay.user()
    order = await pay.order(session)
    await pay.age_order(order, 24 * 3600 + 1)
    body = pay.signed(await pay.payment_fields(order, status="FAILED"))
    assert (await pay.hook(body)).status_code == 200
    assert (await pay.stored_order(order)).status == "FAILED"
    assert await pay.reconcile() == 1
    stored = await pay.stored_order(order)
    assert (stored.status, stored.next_check_at) == ("FAILED", None)
    await pay.age_order(order, 3600)
    assert await pay.reconcile() == 0


async def test_repeated_failed_answers_store_one_event(pay: PayRig) -> None:
    """Hundreds of checks a day must not be hundreds of rows in an append-only table."""
    session, _ = await pay.user()
    order = await pay.order(session)
    await pay.lose_notify(order, "fail")
    await pay.age_order(order, 121)
    for _ in range(5):
        assert await pay.reconcile() == 1
        await pay.age_order(order, 300)
    assert await pay.count("SELECT count(*) FROM payment_events WHERE source = 'query'") == 1

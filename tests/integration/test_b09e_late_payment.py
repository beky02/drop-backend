"""B09e (M2-L7, Y13): a payment made after `payableUntil` is one finance case, and is still credited (R5).

A query answer says when the payment was made (`paidAt`). A notify only says when it was sent (`notifyTime`),
so the case's code says which time was used.
"""

from __future__ import annotations

import dataclasses
import uuid
from datetime import timedelta
from typing import Any

import pytest

from app.shared.ports import OrderStatus
from tests._payments import PayRig
from tests._waiting import make_room

pytestmark = pytest.mark.slow

KIND = "PAYMENT_LATE"
PAST_EXPIRY_S = 20 * 60


async def _late(pay: PayRig) -> list[Any]:
    sql = "SELECT subject_id, user_id, amount_santim, code FROM finance_cases WHERE kind = :k"
    return await pay.rows(sql, k=KIND)


async def _aged(pay: PayRig, n: int = 0) -> tuple[dict[str, Any], uuid.UUID, uuid.UUID]:
    session, user = await pay.user(n)
    order = await pay.order(session)
    await pay.age_order(order, PAST_EXPIRY_S)
    return session, user, order


@pytest.mark.parametrize(("source", "code"), [("notify", "NOTIFY_TIME"), ("query", "PAID_AT")])
async def test_late_payment_one_case_and_credited(pay: PayRig, source: str, code: str) -> None:
    session, user = await pay.user()
    order = await pay.order(session)
    body = await pay.pay_notify(order)  # telebirr took it, whatever expiry we asked for
    await pay.age_order(order, PAST_EXPIRY_S)
    if source == "notify":
        assert (await pay.hook(body)).status_code == 200
    else:
        assert await pay.reconcile() == 1
    assert await pay.balance(user) == 5000
    assert [tuple(row) for row in await _late(pay)] == [(order, user, 5000, code)]


async def test_late_payment_that_waits_keeps_both_cases(pay: PayRig) -> None:
    _, user, order = await _aged(pay)
    await pay.fund(user, 100_000)
    assert (await pay.hook(pay.signed(await pay.payment_fields(order)))).status_code == 200
    assert await pay.cases() == {KIND, "PAYMENT_OVER_CAP"}
    await make_room(pay, user, 5000)
    assert await pay.credit_waiting() == 1
    assert await pay.balance(user) == 100_000
    assert len(await _late(pay)) == 1


async def test_late_repeat_one_case(pay: PayRig) -> None:
    _, user, order = await _aged(pay)
    fields = await pay.payment_fields(order, tradeNo="LATE-1")
    body = pay.signed(fields)
    for _ in range(4):
        assert (await pay.hook(body)).status_code == 200
    resent = await pay.payment_fields(order, tradeNo="LATE-1")
    assert (await pay.hook(pay.signed(resent))).status_code == 200
    await pay.reconcile()
    assert await pay.balance(user) == 5000
    assert len(await _late(pay)) == 1


@pytest.mark.parametrize("before_ms", [1, 0], ids=["before", "exactly"])
async def test_payment_in_time_no_case(pay: PayRig, before_ms: int) -> None:
    """It reached us after the expiry, but was made by then."""
    _, user, order = await _aged(pay)
    until = (await pay.stored_order(order)).created_at + timedelta(minutes=15)
    at = (until - timedelta(milliseconds=before_ms)).isoformat()
    assert (await pay.hook(pay.signed(await pay.payment_fields(order, notifyTime=at)))).status_code == 200
    assert await pay.balance(user) == 5000
    assert await _late(pay) == []


async def test_untimed_answer_no_case(pay: PayRig) -> None:
    session, user = await pay.user()
    order = await pay.order(session)
    await pay.lose_notify(order)
    await pay.age_order(order, PAST_EXPIRY_S)
    adapter = pay.api.telebirr.adapter
    real = adapter.query_order

    async def untimed(order_id: uuid.UUID) -> OrderStatus:
        return dataclasses.replace(await real(order_id), paid_at=None)

    adapter.query_order = untimed  # type: ignore[method-assign,assignment]
    assert await pay.reconcile() == 1
    assert await pay.balance(user) == 5000
    assert await _late(pay) == []


async def test_message_after_paid_no_late_case(pay: PayRig) -> None:
    """A resend about a payment made in time carries a new notifyTime."""
    session, _ = await pay.user()
    (order,) = await pay.credited(session, 5000)
    trade = (await pay.stored_order(order)).telebirr_trade_no
    await pay.age_order(order, PAST_EXPIRY_S)
    again = await pay.payment_fields(order, tradeNo=trade)
    assert (await pay.hook(pay.signed(again))).status_code == 200
    assert await pay.cases() == set()

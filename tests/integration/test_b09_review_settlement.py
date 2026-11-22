"""Review X3 (M-H4, K-8, K-9): a second movement of money is never silent, and one bad row hides nothing."""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.modules.wallet.interface import lock_for_update
from app.shared.db import tx
from app.shared.ports import SettlementReport, SettlementRow
from tests._payments import PayRig

pytestmark = pytest.mark.slow


def _report(pay: PayRig, *by_call: list[SettlementRow]) -> None:
    """The three days a run reads, oldest first."""
    calls: list[date] = []

    async def report(day: date) -> SettlementReport:
        calls.append(day)
        rows = by_call[(len(calls) - 1) % 3]
        return SettlementReport(day, tuple(rows), evidence={"day": day.isoformat()})

    pay.api.telebirr.adapter.fetch_settlement = report  # type: ignore[method-assign]


async def _subject(pay: PayRig, kind: str) -> tuple[uuid.UUID, str]:
    """A settled payment or refund of ETB 50: its id and the trade number we hold."""
    session, _ = await pay.user()
    (order,) = await pay.credited(session, 5000)
    if kind == "PAYMENT":
        return order, (await pay.stored_order(order)).telebirr_trade_no
    await pay.returned(session, 5000)
    await pay.send_refunds()
    (refund,) = await pay.refunds()
    return refund.id, refund.telebirr_refund_no


@pytest.mark.parametrize("kind", ["PAYMENT", "REFUND"])
@pytest.mark.parametrize("how", ["same_day", "two_days", "same_row_twice", "no_trade_no_then_one"])
async def test_second_movement_is_a_case(pay: PayRig, kind: Any, how: str) -> None:
    subject, trade = await _subject(pay, kind)
    ours = SettlementRow(kind, subject, 5000, trade)
    other = SettlementRow(kind, subject, 5000, "ANOTHER")
    bare = SettlementRow(kind, subject, 5000, None)
    days: list[list[SettlementRow]] = {
        "same_day": [[], [], [ours, other]],
        "two_days": [[], [ours], [other]],
        "same_row_twice": [[], [], [ours, ours]],
        "no_trade_no_then_one": [[], [], [bare, ours]],
    }[how]
    _report(pay, *days)
    assert await pay.settle()
    assert "SETTLEMENT_DOUBLE_MOVEMENT" in await pay.cases()


@pytest.mark.parametrize("kind", ["PAYMENT", "REFUND"])
async def test_other_trade_number_is_a_case(pay: PayRig, kind: Any) -> None:
    subject, _ = await _subject(pay, kind)
    _report(pay, [], [], [SettlementRow(kind, subject, 5000, "ANOTHER")])
    assert await pay.settle()
    assert await pay.cases() == {"SETTLEMENT_TRADE_NO_MISMATCH"}


@pytest.mark.parametrize("kind", ["PAYMENT", "REFUND"])
async def test_reading_a_day_again_is_not_a_second_movement(pay: PayRig, kind: Any) -> None:
    subject, trade = await _subject(pay, kind)
    _report(pay, [], [], [SettlementRow(kind, subject, 5000, trade)])
    for _ in range(3):
        assert await pay.settle()
    assert await pay.cases() == set()


@pytest.mark.parametrize(
    "how", ["first_without_trade_no", "stale_second", "stale_other_amount", "fresh_failed"]
)
async def test_contradiction_on_a_paid_order_is_a_case(pay: PayRig, how: str) -> None:
    session, user = await pay.user()
    order = await pay.order(session)
    first = {} if how == "first_without_trade_no" else {"tradeNo": "T-ONE"}
    assert (await pay.hook(pay.signed(await pay.payment_fields(order, **first)))).status_code == 200
    second = {"tradeNo": "T-TWO"}
    if how.startswith("stale"):
        second["notifyTime"] = (await pay.api.db_now() - timedelta(days=2)).isoformat()
    if how == "fresh_failed":
        second["status"] = "FAILED"
    amount = "70.00" if how == "stale_other_amount" else "50.00"
    body = pay.signed(await pay.payment_fields(order, amount, **second))
    assert (await pay.hook(body)).status_code == 200
    expected = "PAYMENT_AMOUNT_MISMATCH" if how == "stale_other_amount" else "PAYMENT_CONFLICT"
    assert await pay.cases() == {expected}
    assert await pay.balance(user) == 5000


async def test_one_busy_row_never_drops_the_rest_of_the_day(pay: PayRig) -> None:
    session, _ = await pay.user()
    orders = await pay.credited(session, 1000, 1100, 1200, 1300)
    rows = [
        SettlementRow("PAYMENT", o, a, None) for o, a in zip(orders, (1000, 1100, 1200, 1300), strict=True)
    ]
    _report(pay, [], [], rows)
    async with tx(pay.engine) as conn:
        await conn.execute(text("SELECT 1 FROM topup_orders WHERE id = :i FOR UPDATE"), {"i": orders[0]})
        assert not await pay.settle()
    assert await pay.count("SELECT count(*) FROM settlement_items") == 3


async def test_refund_is_matched_under_its_locks(pay: PayRig) -> None:
    """K-8: a success just being applied was reported as a wrong state."""
    session, user = await pay.user()
    await pay.credited(session, 5000)
    await pay.returned(session, 5000)
    await pay.simulate("/simulate/refunds?mode=lost")
    await pay.send_refunds()
    (refund,) = await pay.refunds()
    _report(pay, [], [], [SettlementRow("REFUND", refund.id, 5000, None)])
    async with tx(pay.engine) as conn:  # its answer being applied
        await lock_for_update(conn, user)
        await conn.execute(
            text("SELECT 1 FROM topup_orders WHERE id = :i FOR UPDATE"), {"i": refund.order_id}
        )
        await conn.execute(
            text(
                "UPDATE return_refunds SET status = 'SUCCEEDED', finished_at = clock_timestamp() "
                "WHERE id = :i"
            ),
            {"i": refund.id},
        )
        await conn.execute(
            text("UPDATE topup_orders SET refunded_santim = 5000 WHERE id = :i"), {"i": refund.order_id}
        )
        run = asyncio.create_task(pay.settle())
        await asyncio.sleep(0.4)
    assert await run
    assert await pay.cases() == set()

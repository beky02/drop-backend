"""B09 plan D20: the daily settlement reconcile against telebirr's report."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest

from app.core.limits import ADDIS_ABABA
from app.shared.ports import TelebirrUnavailable
from tests._payments import PayRig

pytestmark = pytest.mark.slow

DAY = timedelta(days=1)


async def _yesterday(pay: PayRig) -> str:
    """Noon of yesterday in Addis, as the mock stamps times."""
    local = (await pay.api.db_now()).astimezone(ADDIS_ABABA) - DAY
    return local.replace(hour=12, minute=0, second=0, microsecond=0).isoformat()


async def _paid_yesterday(pay: PayRig, amount: int = 5000) -> uuid.UUID:
    session, _ = await pay.user()
    (order,) = await pay.credited(session, amount)
    pay.mock.orders[str(order)].paid_at = await _yesterday(pay)
    return order


async def test_match_no_case(pay: PayRig) -> None:
    order = await _paid_yesterday(pay)
    assert await pay.settle()
    item = await pay.one("SELECT * FROM settlement_items")
    assert (item.kind, item.subject_id, item.amount_santim) == ("PAYMENT", order, 5000)
    assert await pay.cases() == set()
    assert await pay.count("SELECT count(*) FROM payment_events WHERE source = 'settlement'") == 3


async def test_refund_matches(pay: PayRig) -> None:
    session, _ = await pay.user()
    (order,) = await pay.credited(session, 5000)
    pay.mock.orders[str(order)].paid_at = await _yesterday(pay)
    await pay.returned(session, 5000)
    await pay.send_refunds()
    (refund,) = await pay.refunds()
    pay.mock.refunds[str(refund.id)].at = await _yesterday(pay)
    assert await pay.settle()
    kinds = {r.kind for r in await pay.rows("SELECT kind FROM settlement_items")}
    assert kinds == {"PAYMENT", "REFUND"}
    assert await pay.cases() == set()


@pytest.mark.parametrize("what", ["amount", "unknown", "missing", "not_credited", "refund_state"])
async def test_mismatch_opens_one_case(pay: PayRig, what: str) -> None:
    session, _ = await pay.user()
    when = await _yesterday(pay)
    if what == "not_credited":
        order = await pay.order(session, 5000)
        await pay.lose_notify(order)
    else:
        (order,) = await pay.credited(session, 5000)
    at_telebirr = pay.mock.orders[str(order)]
    at_telebirr.paid_at = when
    subject = order
    if what == "amount":
        at_telebirr.amount_santim = 4900
    elif what == "unknown":
        subject = uuid.uuid4()
        at_telebirr.merch_order_id = str(subject)
    elif what == "missing":
        at_telebirr.status = "PENDING"  # telebirr's report doesn't have it
        await pay.as_superuser(
            "UPDATE topup_orders SET paid_at = paid_at - interval '3 days' WHERE id = :o", o=order
        )
    elif what == "refund_state":
        await pay.returned(session, 5000)
        await pay.simulate("/simulate/refunds?mode=lost")
        await pay.send_refunds()  # done at telebirr, unknown to us
        (refund,) = await pay.refunds()
        pay.mock.refunds[str(refund.id)].at = when
        subject = refund.id
    expected = {
        "amount": "SETTLEMENT_AMOUNT_MISMATCH",
        "unknown": "SETTLEMENT_UNKNOWN",
        "missing": "SETTLEMENT_MISSING",
        "not_credited": "SETTLEMENT_NOT_CREDITED",
        "refund_state": "SETTLEMENT_REFUND_STATE",
    }[what]
    for _ in range(2):
        assert await pay.settle()
    cases = await pay.rows("SELECT kind, subject_id FROM finance_cases")
    assert [(c.kind, c.subject_id) for c in cases] == [(expected, subject)]


async def test_report_never_credits(pay: PayRig) -> None:
    session, user = await pay.user()
    order = await pay.order(session, 5000)
    await pay.lose_notify(order)
    pay.mock.orders[str(order)].paid_at = await _yesterday(pay)
    await pay.settle()
    assert await pay.balance(user) == 0
    assert await pay.reconcile() == 1  # the report made it due for a query, and the query settles it
    assert await pay.balance(user) == 5000


async def test_report_revives_a_closed_order(pay: PayRig) -> None:
    session, user = await pay.user()
    order = await pay.order(session, 5000)
    body = pay.signed(await pay.payment_fields(order, status="FAILED"))
    await pay.hook(body)
    await pay.lose_notify(order)
    pay.mock.orders[str(order)].paid_at = await _yesterday(pay)
    await pay.settle()
    await pay.reconcile()
    assert await pay.balance(user) == 5000


async def test_rerun_idempotent(pay: PayRig) -> None:
    await _paid_yesterday(pay)
    for _ in range(3):
        assert await pay.settle()
    assert await pay.count("SELECT count(*) FROM settlement_items") == 1
    assert await pay.cases() == set()


async def test_today_is_not_missing_yet(pay: PayRig) -> None:
    session, _ = await pay.user()
    await pay.credited(session, 5000)  # paid today: in no closed day's report
    assert await pay.settle()
    assert await pay.cases() == set()


async def test_unreadable_report_flags_nothing_missing(pay: PayRig) -> None:
    session, _ = await pay.user()
    (order,) = await pay.credited(session, 5000)
    await pay.as_superuser(
        "UPDATE topup_orders SET paid_at = paid_at - interval '3 days' WHERE id = :o", o=order
    )

    async def down(day: object) -> None:
        raise TelebirrUnavailable("down")

    pay.api.telebirr.adapter.fetch_settlement = down  # type: ignore[assignment,method-assign]
    assert not await pay.settle()
    assert await pay.cases() == set()

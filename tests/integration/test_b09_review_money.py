"""The B09 reviews' money probes that still apply as regression tests (docs/tasks/B09/review.md R2, X6, X11,
X12). The ones about returns and refunds went with them (ADR-016).
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from sqlalchemy import text

from app.modules.lifecycle.interface import CommandContext, apply_command, lock, run_action
from app.shared.db import db_now_ms, tx
from app.shared.ids import uuid7
from tests._drops import insert_drop, insert_product
from tests._payments import PayRig

pytestmark = pytest.mark.slow


# ---------------------------------------------------------------- R2: the cap
@pytest.mark.parametrize("how", ["start", "cancel"])
async def test_waiting_payment_never_jams_a_drop(pay: PayRig, how: str) -> None:
    """M-B1, C-H2 under ADR-016: credit above the cap and every refund of the drop would fail with it. B25a:
    the funding gate's refunds are gone (O6): a start below the minimum starts LIVE and refunds nothing, a
    cancel refunds past the cap."""
    session, user = await pay.user()
    victim, victim_id = await pay.user(1)
    await pay.credited(victim, 5000)
    late = await pay.order(session, 5000)  # created while there was room
    await pay.fund(user, 100_000)
    async with tx(pay.engine) as conn:
        product = await insert_product(conn)
        drop, _ = await insert_drop(conn, product, entry_fee_santim=1000, min_registrations=5)
    for who in (session, victim):
        joined = await pay.api.client.post(
            f"/v1/drops/{drop}/registrations", headers=pay.api.write_headers(who)
        )
        assert joined.status_code == 201, joined.text
    await pay.fund(user, 1000)
    assert (await pay.pay(late)).status_code == 200
    assert (await pay.stored_order(late)).credit_outcome == "WAITING"
    assert await pay.credit_waiting() == 0

    if how == "cancel":
        async with tx(pay.engine) as conn:
            locked = await lock(conn, drop)
            ctx = CommandContext(uuid7(), uuid7(), uuid7(), "supplier failed", "review")
            await apply_command(conn, "cancel", locked, await db_now_ms(conn), ctx)
    else:
        async with tx(pay.engine) as conn:
            await conn.execute(
                text(
                    "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) "
                    "- interval '1 second' WHERE id = :d"
                ),
                {"d": drop},
            )
        assert (await run_action(pay.engine, "start", drop)).detail == "STARTED"  # 2 of 5 asked: no gate
    status = (await pay.one("SELECT status FROM drops WHERE id = :d", d=drop)).status
    assert status == ("CANCELLED" if how == "cancel" else "LIVE")
    assert await pay.balance(victim_id) == (5000 if how == "cancel" else 4000)  # a start keeps the entry
    assert await pay.balance(user) == (101_000 if how == "cancel" else 100_000)  # the refund may pass the cap
    assert await pay.credit_waiting() == 0  # the waiting payment may not


# ---------------------------------------------------------------- X6, X11, X12
async def test_every_transition_has_its_evidence(pay: PayRig) -> None:
    session, _ = await pay.user()
    (paid,) = await pay.credited(session, 5000)
    unpaid = await pay.order(session, 2000)
    await pay.age_order(unpaid, 25 * 3600)
    await pay.reconcile()
    assert (await pay.stored_order(unpaid)).status == "EXPIRED"
    event = (await pay.stored_order(paid)).paid_event_id
    linked = await pay.one("SELECT source FROM payment_events WHERE id = :e", e=event)
    assert linked.source == "notify.payment"
    asked = "SELECT count(*) FROM payment_events WHERE source = 'query' AND merch_order_id = :o"
    assert await pay.count(asked, o=unpaid) == 1


async def test_key_is_bound_before_telebirr_is_called(pay: PayRig) -> None:
    """M-L7, C-M1: one key made an order and another write."""
    session, user = await pay.user()
    await pay.credited(session, 5000)
    async with tx(pay.engine) as conn:
        product = await insert_product(conn)
        drop, _ = await insert_drop(conn, product, entry_fee_santim=1000, min_registrations=5)
    key = uuid.uuid4()
    adapter = pay.api.telebirr.adapter
    real = adapter.create_order

    async def meanwhile(request: Any) -> Any:
        joined = await pay.api.client.post(
            f"/v1/drops/{drop}/registrations", headers=pay.api.write_headers(session, key)
        )
        assert joined.status_code == 422, joined.text
        return await real(request)

    adapter.create_order = meanwhile  # type: ignore[method-assign]
    assert (await pay.topup(session, 2000, key)).status_code == 201
    assert await pay.balance(user) == 5000


async def test_trade_number_race_is_a_case_not_a_500(pay: PayRig) -> None:
    """K-10."""
    bodies = []
    for n in range(6):
        session, _ = await pay.user(n)
        order = await pay.order(session)
        bodies.append(pay.signed(await pay.payment_fields(order, tradeNo="SAME")))
    answers = await asyncio.gather(*(pay.hook(body) for body in bodies))
    assert [a.status_code for a in answers] == [200] * 6
    assert await pay.count("SELECT count(*) FROM ledger_entries WHERE type = 'TOPUP_CREDIT'") == 1
    assert await pay.cases() == {"PAYMENT_TRADE_NO_REUSED"}

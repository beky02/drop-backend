"""B09: payments racing each other (criterion 1, plan D2, D15). Every test ends with clean books (fixture)."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.shared.db import db_now_ms, tx
from tests._bidders import live_drop, register
from tests._payments import PayRig

pytestmark = pytest.mark.slow

DEADLOCKS = "SELECT deadlocks FROM pg_stat_database WHERE datname = current_database()"


async def test_three_notifies_at_once_one_credit(pay: PayRig) -> None:
    session, user = await pay.user()
    order = await pay.order(session, 5000)
    body = await pay.pay_notify(order)
    responses = await asyncio.gather(*(pay.hook(body) for _ in range(3)))
    assert [r.status_code for r in responses] == [200, 200, 200]
    assert await pay.ledger(user) == [("TOPUP_CREDIT", 5000)]


async def test_twenty_notifies_at_once_one_credit(pay: PayRig) -> None:
    session, user = await pay.user()
    order = await pay.order(session, 5000)
    body = await pay.pay_notify(order)
    responses = await asyncio.gather(*(pay.hook(body) for _ in range(20)))
    assert {r.status_code for r in responses} == {200}
    assert await pay.ledger(user) == [("TOPUP_CREDIT", 5000)]


async def test_notify_vs_reconcile_one_credit(pay: PayRig) -> None:
    sessions = [await pay.user(i) for i in range(10)]
    work = []
    for session, _ in sessions:
        order = await pay.order(session, 5000)
        work.append(await pay.pay_notify(order))
        await pay.age_order(order, 121)
    await asyncio.gather(pay.reconcile(), *(pay.hook(body) for body in work), pay.reconcile())
    for _, user in sessions:
        assert await pay.ledger(user) == [("TOPUP_CREDIT", 5000)]
    assert await pay.cases() == set()


async def test_two_payments_race_for_the_cap(pay: PayRig) -> None:
    """ADR-016 (was plan D2): whoever gets the wallet first fits; the other waits."""
    session, user = await pay.user()
    first, second = await pay.order(session, 50_000), await pay.order(session, 50_000)
    await pay.fund(user, 40_000)  # a refund that arrived meanwhile
    bodies = [await pay.pay_notify(first), await pay.pay_notify(second)]
    responses = await asyncio.gather(*(pay.hook(body) for body in bodies))
    assert [r.status_code for r in responses] == [200, 200]
    assert await pay.balance(user) == 90_000
    outcomes = sorted([(await pay.stored_order(o)).credit_outcome for o in (first, second)])
    assert outcomes == ["CREDITED", "WAITING"]
    assert await pay.credit_waiting() == 0


async def test_topup_notify_bid_no_deadlock(pay: PayRig) -> None:
    """Plan D15: wallet → orders everywhere, next to the bid path's drop → registration → wallet."""
    session, user = await pay.user()
    rival, rival_id = await pay.user(1)
    await pay.credited(session, *([2000] * 8))
    await pay.fund(rival_id, 50_000)
    drop = await live_drop(pay.engine, deadline_in=timedelta(minutes=5))
    async with tx(pay.engine) as conn:
        now = await db_now_ms(conn)
        await register(conn, drop, user, 0, now)
        await register(conn, drop, rival_id, 0, now)
    async with pay.engine.connect() as conn:
        before = int((await conn.execute(text(DEADLOCKS))).scalar_one())

    notify_bodies = [await pay.pay_notify(await pay.order(session, 1000)) for _ in range(6)]

    async def bidding() -> list[int]:
        out = []
        for number in range(1, 5):
            for who in (session, rival):
                resp = await pay.api.client.post(
                    f"/v1/drops/{drop}/bids",
                    json={"expectedBidNumber": number, "useFreeToken": False},
                    headers=pay.api.write_headers(who),
                )
                out.append(resp.status_code)
        return out

    async def creating() -> list[int]:
        return [(await pay.topup(session, 700)).status_code for _ in range(6)]

    async def status_of(body: bytes) -> list[int]:
        return [(await pay.hook(body)).status_code]

    async def crediting() -> list[int]:
        await pay.credit_waiting()
        return []

    results = await asyncio.gather(
        bidding(),
        creating(),
        crediting(),
        *(status_of(body) for body in notify_bodies),
        crediting(),
    )

    statuses = [status for result in results for status in result]
    assert set(statuses) <= {200, 201}, statuses
    async with pay.engine.connect() as conn:
        await conn.execute(text("SELECT pg_stat_clear_snapshot()"))
        assert int((await conn.execute(text(DEADLOCKS))).scalar_one()) == before

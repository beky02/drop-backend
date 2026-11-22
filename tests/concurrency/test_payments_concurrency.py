"""B09: payments racing each other (criterion 1, plan D2, D15). Every test ends with clean books (fixture)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.shared.db import db_now_ms, tx
from tests._bidders import live_drop, register
from tests._payments import REFUND_HOOK, PayRig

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
    """Plan D2: whoever gets the wallet first fits; the other goes back to telebirr."""
    session, user = await pay.user()
    await pay.fund(user, 40_000)
    first, second = await pay.order(session, 50_000), await pay.order(session, 50_000)
    bodies = [await pay.pay_notify(first), await pay.pay_notify(second)]
    responses = await asyncio.gather(*(pay.hook(body) for body in bodies))
    assert [r.status_code for r in responses] == [200, 200]
    assert await pay.balance(user) == 90_000
    outcomes = sorted([(await pay.stored_order(o)).credit_outcome for o in (first, second)])
    assert outcomes == ["CREDITED", "OVER_CAP"]
    await pay.send_refunds()
    assert sum(o.refunded_santim for o in pay.mock.orders.values()) == 50_000


async def test_concurrent_returns_never_over_allocate(pay: PayRig) -> None:
    session, user = await pay.user()
    await pay.credited(session, 5000, 5000)
    await pay.fund(user, 50_000)  # balance isn't what limits them: the top-ups' room is
    responses = await asyncio.gather(*(pay.give_back(session, 1000) for _ in range(20)))
    codes = sorted(r.status_code for r in responses)
    assert codes == [202] * 10 + [409] * 10
    refused = {r.json()["code"] for r in responses if r.status_code == 409}
    assert refused == {"INSUFFICIENT_REFUNDABLE"}
    assert sum(int(r.amount_santim) for r in await pay.refunds()) == 10_000
    await pay.send_refunds()
    assert all(o.refunded_santim == o.amount_santim for o in pay.mock.orders.values())


async def test_same_key_returns_at_once_one_return(pay: PayRig) -> None:
    session, user = await pay.user()
    await pay.credited(session, 10_000)
    key = uuid.uuid4()
    responses = await asyncio.gather(*(pay.give_back(session, 3000, key) for _ in range(8)))
    assert {r.status_code for r in responses} == {202}
    assert len({r.json()["returnId"] for r in responses}) == 1
    assert await pay.balance(user) == 7000


async def test_two_refund_workers_send_each_once(pay: PayRig) -> None:
    session, _ = await pay.user()
    await pay.credited(session, *([1000] * 20))
    await pay.returned(session, 20_000)
    runs = await asyncio.gather(*(pay.send_refunds() for _ in range(3)))
    assert sum(runs) == 20
    assert await pay.count("SELECT count(*) FROM return_refunds WHERE attempts <> 1") == 0


async def test_return_notify_bid_no_deadlock(pay: PayRig) -> None:
    """Plan D15: wallet → orders → refunds everywhere, next to the bid path's drop → registration → wallet."""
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

    await pay.returned(session, 1500)
    await pay.simulate("/simulate/refunds?mode=pending")
    await pay.send_refunds()
    processing = await pay.refunds()
    refund_bodies = [pay.signed(await pay.refund_fields(r, "FAILED")) for r in processing]
    await pay.simulate("/simulate/refunds?mode=success")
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

    async def returning() -> list[int]:
        return [(await pay.give_back(session, 700)).status_code for _ in range(6)]

    async def status_of(body: bytes, path: str) -> list[int]:
        return [(await pay.hook(body, path)).status_code]

    async def sending() -> list[int]:
        await pay.send_refunds()
        return []

    results = await asyncio.gather(
        bidding(),
        returning(),
        sending(),
        *(status_of(body, "/v1/webhooks/telebirr/payment") for body in notify_bodies),
        *(status_of(body, REFUND_HOOK) for body in refund_bodies),
        sending(),
    )

    statuses = [status for result in results for status in result]
    assert set(statuses) <= {200, 201, 202}, statuses
    async with pay.engine.connect() as conn:
        await conn.execute(text("SELECT pg_stat_clear_snapshot()"))
        assert int((await conn.execute(text(DEADLOCKS))).scalar_one()) == before
    await pay.send_refunds()

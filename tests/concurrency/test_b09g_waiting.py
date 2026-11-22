"""B09g criteria 5 and 6 under concurrency."""

from __future__ import annotations

import asyncio
import random
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.shared.db import db_now_ms, tx
from tests._bidders import live_drop, register
from tests._payments import PayRig
from tests._waiting import credits, make_room, over_limit, reported, worker_tick

pytestmark = pytest.mark.slow

DEADLOCKS = "SELECT deadlocks FROM pg_stat_database WHERE datname = current_database()"


async def test_credited_once_under_races(pay: PayRig) -> None:
    rng = random.Random(16)  # noqa: S311 - a reproducible schedule, not a secret
    for n in range(12):
        session, user = await pay.user(n)
        order = await pay.order(session, 5000)
        await pay.fund(user, 100_000)
        body = await pay.pay_notify(order)
        assert (await pay.hook(body)).status_code == 200

        async def later(what: str, user: uuid.UUID = user, body: bytes = body) -> None:
            await asyncio.sleep(rng.random() / 20)
            if what == "room":
                await make_room(pay, user, 5000)
            elif what == "notify":
                assert (await pay.hook(body)).status_code == 200
            else:
                await worker_tick(pay)

        await asyncio.gather(*(later(what) for what in ("room", "notify", "tick", "tick", "tick", "tick")))
        await worker_tick(pay)
        assert await credits(pay, user) == [5000]
        assert await pay.balance(user) == 100_000


async def test_waiting_takes_no_wallet_lock(pay: PayRig) -> None:
    session, user, _ = await over_limit(pay)
    async with tx(pay.engine) as conn:
        await conn.execute(text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": user})
        await asyncio.wait_for(worker_tick(pay), timeout=1.0)  # no room: no reason to touch the wallet
    assert (await pay.wallet(session))["waitingTopupSantim"] == 5000


async def test_one_busy_wallet_never_stops_the_others(pay: PayRig) -> None:
    _, stuck, _ = await over_limit(pay, 0)
    _, free, _ = await over_limit(pay, 1)
    for user in (stuck, free):
        await make_room(pay, user, 5000)
    async with tx(pay.engine) as conn:
        await conn.execute(text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": stuck})
        await worker_tick(pay)
        assert await credits(pay, free) == [5000]
    await worker_tick(pay)
    assert await credits(pay, stuck) == [5000]


async def test_concurrent_creates_share_no_room(pay: PayRig) -> None:
    session, _ = await pay.user()
    answers = await asyncio.gather(*(pay.topup(session, 30_000) for _ in range(8)))
    assert sorted(a.status_code for a in answers) == [201] * 3 + [409] * 5
    assert {a.json()["code"] for a in answers if a.status_code == 409} == {"BALANCE_CAP"}


async def test_credit_bid_create_no_deadlock(pay: PayRig) -> None:
    """Wallet before orders in the worker, next to the bid's drop, registration, wallet."""
    session, user, _ = await over_limit(pay, amount=2000)
    drop = await live_drop(pay.engine, deadline_in=timedelta(minutes=5))
    async with tx(pay.engine) as conn:
        await register(conn, drop, user, 0, await db_now_ms(conn))
    before = await pay.count(DEADLOCKS)
    await make_room(pay, user, 2000)

    async def bid() -> int:
        resp = await pay.api.client.post(
            f"/v1/drops/{drop}/bids",
            json={"expectedBidNumber": 1, "useFreeToken": False},
            headers=pay.api.write_headers(session),
        )
        return resp.status_code

    code, *_ = await asyncio.gather(bid(), worker_tick(pay), pay.topup(session, 100), worker_tick(pay))
    assert code in (201, 503)  # 503: its own wallet was briefly busy (B09c)
    await worker_tick(pay)
    assert await credits(pay, user) == [2000]
    async with pay.engine.connect() as conn:
        await conn.execute(text("SELECT pg_stat_clear_snapshot()"))
        assert int((await conn.execute(text(DEADLOCKS))).scalar_one()) == before


async def _someone_waits_for_a_lock(pay: PayRig) -> None:
    asked = "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock'"
    for _ in range(100):
        if await pay.count(asked):
            return
        await asyncio.sleep(0.01)
    raise AssertionError("nobody waits for a lock")


async def test_refund_report_waits_for_a_credit_in_flight(pay: PayRig) -> None:
    """Review H1: once a refund is on record, no credit that read the orders before it may follow."""
    _, user, order = await over_limit(pay)
    await make_room(pay, user, 5000)
    await reported(pay, [{"kind": "REFUND", "id": str(order), "amount": "50.00"}])
    async with tx(pay.engine) as conn:
        await conn.execute(text("SELECT 1 FROM topup_orders WHERE id = :o FOR UPDATE"), {"o": order})
        ticking = asyncio.create_task(worker_tick(pay))
        await _someone_waits_for_a_lock(pay)  # it has the wallet and its list, and waits for the order
        settling = asyncio.create_task(pay.settle())
        await asyncio.sleep(0.5)
        overtook = settling.done()
    await asyncio.gather(ticking, settling)
    assert not overtook, "the refund was committed, and a credit followed it"
    assert await credits(pay, user) == [5000]  # the credit came first: the case is finance's
    assert "SETTLEMENT_REFUND_UNEXPECTED" in await pay.cases()

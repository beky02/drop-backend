"""B09d criterion 1 (S2-1): under a flood of replays an honest bid before the deadline is accepted, as it is
under the same flood of forged bodies. Webhooks never hold more than their slots of the pool bids use."""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest

from app.modules.lifecycle import service as lifecycle
from app.shared.db import db_now_ms, tx
from tests._bidders import live_drop, register
from tests._payments import PAYMENT_HOOK, PayRig

pytestmark = pytest.mark.slow

IN_FLIGHT = 120  # webhook requests in flight at once, all the time
SLOTS = 4  # WEBHOOK_MAX_IN_FLIGHT's default
FLOOD_SHARES_THE_LOOP = pytest.mark.skip(
    reason="B13: the flood and the bid share this process's event loop, so under coverage (make verify) "
    "the loop, not the pool, decides; it fails for the forged baseline too. Redesign with the API in its "
    "own process."
)


@contextlib.asynccontextmanager
async def flood(send: Callable[[], Awaitable[Any]]) -> AsyncIterator[None]:
    stop = asyncio.Event()

    async def one() -> None:
        while not stop.is_set():
            with contextlib.suppress(Exception):
                await send()

    tasks = [asyncio.create_task(one()) for _ in range(IN_FLIGHT)]
    await asyncio.sleep(0.3)  # the flood has formed
    try:
        yield
    finally:
        stop.set()
        await asyncio.gather(*tasks)


async def _honest_bid_under(pay: PayRig, send: Callable[[], Awaitable[Any]]) -> None:
    session, user = await pay.user(99)
    await pay.fund(user, 50_000)
    drop = uuid.UUID(str(await live_drop(pay.engine)))
    async with tx(pay.engine) as conn:
        await register(conn, drop, user, 0, await db_now_ms(conn))
    async with flood(send):
        await pay.as_superuser(
            "UPDATE drops SET deadline_at = date_trunc('milliseconds', clock_timestamp()) "
            "+ interval '1500 milliseconds' WHERE id = :d",
            d=drop,
        )
        bid = pay.api.client.post(
            f"/v1/drops/{drop}/bids",
            json={"expectedBidNumber": 1, "useFreeToken": False},
            headers=pay.api.write_headers(session),
        )
        try:
            async with asyncio.timeout(1.2):  # sent 1.5 s before the deadline: it must be decided before it
                accepted = await bid
        except TimeoutError:
            pytest.fail("the bid was still waiting for a connection")
    assert accepted.status_code == 201, accepted.text
    await pay.as_superuser(
        "UPDATE drops SET deadline_at = date_trunc('milliseconds', clock_timestamp()) WHERE id = :d", d=drop
    )
    await asyncio.sleep(0.05)
    await lifecycle.close_due(pay.engine, drop)
    closed = await pay.one("SELECT leader_user_id FROM drops WHERE id = :d", d=drop)
    assert closed.leader_user_id == user


@pytest.mark.perf
@FLOOD_SHARES_THE_LOOP
async def test_honest_bid_accepted_under_a_replay_flood(pay: PayRig) -> None:
    session, _ = await pay.user()
    body = await pay.pay_notify(await pay.order(session))
    for _ in range(3):
        assert (await pay.hook(body)).status_code == 200
    await _honest_bid_under(pay, lambda: pay.hook(body))


@pytest.mark.perf
@FLOOD_SHARES_THE_LOOP
async def test_honest_bid_accepted_under_a_forged_flood(pay: PayRig) -> None:
    """The baseline the replay flood is held to."""
    forged = b'{"notifyType":"PAYMENT","sign":"forged"}'
    await _honest_bid_under(pay, lambda: pay.hook(forged))


async def test_webhooks_hold_at_most_their_slots(pay: PayRig) -> None:
    """Copies of messages that aren't finished yet go to the database: never more than the slots at once."""
    # unknown orders: 40 open top-ups would pass the balance cap
    bodies = [pay.signed(await pay.payment_fields(uuid.uuid4(), status="SOMETHING")) for _ in range(40)]
    peak = 0
    stop = asyncio.Event()

    async def watch() -> None:
        nonlocal peak
        while not stop.is_set():
            peak = max(peak, pay.engine.pool.checkedout())  # type: ignore[attr-defined]
            await asyncio.sleep(0.002)

    watcher = asyncio.create_task(watch())
    answers = await asyncio.gather(
        *(
            pay.api.client.post(PAYMENT_HOOK, content=b, headers={"content-type": "application/json"})
            for b in bodies * 3
        )
    )
    stop.set()
    await watcher
    assert {a.status_code for a in answers} <= {400, 503}
    assert peak <= SLOTS, peak

"""Review R3 (S-B1, K-1): a bidder's own busy wallet never makes the other bidders of the drop wait."""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any

import pytest
from sqlalchemy import text

from app.core.money import Santim
from app.modules.lifecycle import service as lifecycle
from app.modules.wallet.interface import LedgerType, RefType, spend
from app.shared.db import db_now_ms, tx
from app.shared.errors import ProblemError
from app.shared.ids import uuid7
from tests._bidders import live_drop, register
from tests._payments import PayRig

pytestmark = pytest.mark.slow


async def _bid(pay: PayRig, session: dict[str, Any], drop: uuid.UUID, key: uuid.UUID | None = None) -> Any:
    return await pay.api.client.post(
        f"/v1/drops/{drop}/bids",
        json={"expectedBidNumber": 1, "useFreeToken": False},
        headers=pay.api.write_headers(session, key),
    )


async def _two_bidders(pay: PayRig) -> tuple[list[tuple[dict[str, Any], uuid.UUID]], uuid.UUID]:
    users = [await pay.user(n) for n in range(2)]
    drop = uuid.UUID(str(await live_drop(pay.engine)))
    async with tx(pay.engine) as conn:
        now = await db_now_ms(conn)
        for _, user in users:
            await register(conn, drop, user, 0, now)
    for _, user in users:
        await pay.fund(user, 50_000)
    return users, drop


async def _until_waiting(pay: PayRig, task: asyncio.Task[Any]) -> None:
    """Until the bid waits for the wallet (holding the drop), or has already given up."""
    waiting = (
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE datname = current_database() AND wait_event_type = 'Lock'"
    )
    async with asyncio.timeout(5):
        # another backend's wait is only visible by asking Postgres
        while not task.done() and await pay.count(waiting) == 0:  # noqa: ASYNC110
            await asyncio.sleep(0.002)


async def test_busy_wallet_never_stalls_the_drop(pay: PayRig) -> None:
    ((busy, busy_id), (rival, _)), drop = await _two_bidders(pay)
    key = uuid.uuid4()
    async with tx(pay.engine) as conn:
        await conn.execute(text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": busy_id})
        theirs = asyncio.create_task(_bid(pay, busy, drop, key))
        await _until_waiting(pay, theirs)
        began = time.monotonic()
        accepted = await _bid(pay, rival, drop)
        rival_waited = time.monotonic() - began
        refused = await theirs
    assert accepted.status_code == 201, accepted.text
    assert rival_waited < 1.0  # the plain lock timeout is 2 s
    assert (refused.status_code, refused.json()["code"]) == (503, "INTERNAL")
    assert refused.headers["retry-after"] == "1"
    attempts = "SELECT count(*) FROM bid_attempts WHERE user_id = :u"
    assert await pay.count(attempts, u=busy_id) == 0  # nothing recorded: the same key is judged again
    assert (await _bid(pay, busy, drop, key)).status_code == 201


async def test_final_second_bid_is_not_decided_by_anothers_wallet(pay: PayRig) -> None:
    ((busy, busy_id), (rival, rival_id)), drop = await _two_bidders(pay)
    async with tx(pay.engine) as conn:
        await conn.execute(text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": busy_id})
        await pay.as_superuser(
            "UPDATE drops SET deadline_at = date_trunc('milliseconds', clock_timestamp()) "
            "+ interval '700 milliseconds' WHERE id = :d",
            d=drop,
        )
        theirs = asyncio.create_task(_bid(pay, busy, drop))
        await _until_waiting(pay, theirs)
        accepted = await _bid(pay, rival, drop)
        assert (await theirs).status_code == 503
    assert accepted.status_code == 201, accepted.text  # sent in time: never TOO_LATE
    await pay.as_superuser(
        "UPDATE drops SET deadline_at = date_trunc('milliseconds', clock_timestamp()) WHERE id = :d", d=drop
    )
    await asyncio.sleep(0.05)
    await lifecycle.close_due(pay.engine, drop)
    closed = await pay.one("SELECT status, leader_user_id FROM drops WHERE id = :d", d=drop)
    assert closed.status != "LIVE"
    assert closed.leader_user_id == rival_id


@pytest.mark.parametrize("has_wallet", [True, False])
async def test_short_wait_ends_with_the_wallet_lock(pay: PayRig, has_wallet: bool) -> None:
    """The 50 ms is for that one lock: the rest of the transaction keeps its own timeout."""
    _, user = await pay.user()
    if has_wallet:
        await pay.fund(user, 5000)
    bid = uuid7()
    async with pay.engine.connect() as conn:
        await conn.begin()
        await conn.execute(text("SET LOCAL lock_timeout = '1234ms'"))
        try:
            await spend(
                conn, user, Santim(200), LedgerType.BID_DEBIT, RefType.BID, bid, f"bid:{bid}",
                await db_now_ms(conn), savepoint=False, fresh_key=True, lock_wait_ms=50,
            )  # fmt: skip
        except ProblemError as exc:
            assert not has_wallet
            assert exc.code == "INSUFFICIENT_FUNDS"  # raised before anything was written
        left = (await conn.execute(text("SELECT current_setting('lock_timeout')"))).scalar_one()
        await conn.rollback()
    assert left == "1234ms"

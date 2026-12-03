"""B07: a cancel racing bids, and refunding transactions racing each other (plan D14: users in id order).

- Bids that commit before the cancel takes the drop's row are refunded by it; bids after it are NOT_LIVE and
  charge nothing. Whatever the interleaving, the money comes back exactly.
- Three cancels over the same users, at once (a LIVE, a SCHEDULED and a LIVE drop): each locks the users'
  wallets in user-id order, so they queue instead of deadlocking. (Until B25a the middle one was the funding
  gate's postpone, which refunded entry fees too; the gate is gone, O6.)
- Two engines start one drop at once: one starts it, the other finds it no longer SCHEDULED; no entry fee is
  refunded (B25a: no funding gate, however few joined).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.invariants.interface import check_all
from app.modules.lifecycle.interface import (
    CommandContext,
    apply_command,
    lock,
    run_action,
    write_command_audit,
)
from app.shared.db import LIFECYCLE_LOCK_TIMEOUT_MS, create_engine, db_now_ms, snapshot, tx
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import Bidder, make_bidders, post_bid
from tests._db import ADMIN_A, ADMIN_B, DbUrls, set_test_flags
from tests._drops import insert_drop, insert_product
from tests._keys import KeySet

pytestmark = pytest.mark.slow

ENTRY = 1000
FUNDS = 20_000


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    engine = create_engine(clean_db.app, pool_size=40, max_overflow=0)
    api, lifespan = await start_api(
        engine,
        telebirr_keys,
        clean_db,
        redis_url,
        rate_limit_bid_interval_ms=1,
        rate_limit_bid_user_count=100_000,
        rate_limit_registrations_count=100_000,
    )
    try:
        yield api
    finally:
        await stop_api(api, lifespan)
        await engine.dispose()


async def _drop_with(rig: ApiRig, bidders: list[Bidder], *, live: bool, **kwargs: object) -> uuid.UUID:
    """A drop the bidders joined through the API (paid entry); LIVE (engine start) if `live`."""
    async with tx(rig.engine) as conn:
        drop, _ = await insert_drop(conn, await insert_product(conn), entry_fee_santim=ENTRY, **kwargs)  # type: ignore[arg-type]
    for b in bidders:
        resp = await rig.client.post(f"/v1/drops/{drop}/registrations", headers=b.headers())
        assert resp.status_code == 201, resp.text
    if live:
        async with tx(rig.engine) as conn:
            await conn.execute(
                text(
                    "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) - interval "
                    "'1 ms' WHERE id = :d"
                ),
                {"d": drop},
            )
        assert (await run_action(rig.engine, "start", drop)).detail == "STARTED"
    return drop


async def _balances(engine: AsyncEngine, users: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT user_id, balance_santim FROM wallets WHERE user_id = ANY(:u)"), {"u": users}
        )
        return {r.user_id: int(r.balance_santim) for r in rows}


async def _cancel(engine: AsyncEngine, drop: uuid.UUID) -> None:
    """The approved cancel's transaction, as the admin route runs it (the approval itself is not the "
    "point)."""
    async with tx(engine, lock_timeout_ms=LIFECYCLE_LOCK_TIMEOUT_MS) as conn:
        locked = await lock(conn, drop)
        now = await db_now_ms(conn)
        ctx = CommandContext(uuid.uuid4(), ADMIN_A, ADMIN_B, "cancelled by the test", "approved by the test")
        result = await apply_command(conn, "cancel", locked, now, ctx)
        await write_command_audit(
            conn, drop, ctx, result
        )  # the route's audit row, last (B11: it dates the cancel)


async def test_cancel_vs_bids(rig: ApiRig) -> None:
    bidders = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 20, balance_santim=FUNDS)
    drop = await _drop_with(rig, bidders, live=True)
    users = [b.user_id for b in bidders]

    async def bid(b: Bidder) -> int:
        return (await post_bid(rig.client, b, drop, 1)).status_code

    results = await asyncio.gather(
        *(bid(b) for b in bidders[:10]), _cancel(rig.engine, drop), *(bid(b) for b in bidders[10:])
    )
    codes = [r for r in results if r is not None]
    async with rig.engine.connect() as conn:
        accepted = (
            await conn.execute(text("SELECT count(*) FROM bids WHERE drop_id = :d"), {"d": drop})
        ).scalar_one()
        refunded = (
            await conn.execute(
                text(
                    "SELECT count(*) FROM bids b JOIN ledger_entries r ON r.reverses_entry_id = "
                    "b.ledger_entry_id "
                    "WHERE b.drop_id = :d AND r.type = 'DROP_CANCEL_REFUND'"
                ),
                {"d": drop},
            )
        ).scalar_one()
        status = (
            await conn.execute(text("SELECT status FROM drops WHERE id = :d"), {"d": drop})
        ).scalar_one()
    assert status == "CANCELLED"
    assert codes.count(201) == accepted == refunded  # every bid that got in before the cancel was refunded
    assert set(codes) <= {201, 409}
    assert await _balances(rig.engine, users) == dict.fromkeys(users, FUNDS)
    late = await post_bid(rig.client, bidders[0], drop, 2)
    assert (late.status_code, late.json()["code"]) == (409, "NOT_LIVE")
    async with snapshot(rig.engine) as conn:
        assert await check_all(conn) == []


async def test_overlapping_cancels_no_deadlock(rig: ApiRig) -> None:
    """Also racing them (concurrency review): the same users bid in a fourth drop and join a fifth, each
    holding one wallet at a time, so the refunds' user-id order can't form a cycle with them."""
    bidders = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 20, balance_santim=FUNDS)
    users = [b.user_id for b in bidders]
    one = await _drop_with(rig, bidders, live=True)
    two = await _drop_with(rig, list(reversed(bidders)), live=False)  # joined in the other order
    three = await _drop_with(rig, bidders[::-1], live=True)
    four = await _drop_with(rig, bidders, live=True)  # stays LIVE: bids race the refunds
    five = await _drop_with(rig, [], live=False)  # stays SCHEDULED: joins race the refunds
    for i, b in enumerate(bidders):  # bids in both live drops
        assert (await post_bid(rig.client, b, one, 1)).status_code == 201
        assert (await post_bid(rig.client, bidders[-1 - i], three, 1)).status_code == 201
    racing = [post_bid(rig.client, b, four, 1) for b in bidders] + [
        rig.client.post(f"/v1/drops/{five}/registrations", headers=b.headers()) for b in bidders
    ]
    _, raced = await asyncio.gather(
        asyncio.gather(_cancel(rig.engine, one), _cancel(rig.engine, two), _cancel(rig.engine, three)),
        asyncio.gather(*racing),
    )
    codes = [r.status_code for r in raced]
    assert set(codes) <= {201, 503}, codes  # 503: a lock wait ran out (no deadlock, nothing written)
    assert codes.count(201) >= len(bidders)  # most got through while the refunds ran
    async with rig.engine.connect() as conn:
        statuses = [
            r.status
            for r in await conn.execute(
                text("SELECT status FROM drops WHERE id = ANY(:d) ORDER BY id"), {"d": [one, two, three]}
            )
        ]
    assert statuses == ["CANCELLED"] * 3
    async with rig.engine.connect() as conn:  # what the users still spend: drop four's and five's fees only
        spent = {
            r.user_id: int(r.spent)
            for r in await conn.execute(
                text(
                    "SELECT user_id, -sum(amount_santim) AS spent FROM ledger_entries WHERE ref_id = ANY(:d) "
                    "OR ref_id IN (SELECT id FROM bids WHERE drop_id = :four) GROUP BY user_id"
                ),
                {"d": [four, five], "four": four},
            )
        }
    assert await _balances(rig.engine, users) == {u: FUNDS - spent.get(u, 0) for u in users}
    async with snapshot(rig.engine) as conn:
        assert await check_all(conn) == []


async def test_two_engines_starting_one_drop_start_once(rig: ApiRig, clean_db: DbUrls) -> None:
    """B25a: two engines' start actions, sent at once on their own pools, for a due drop that 3 of the 10
    asked joined: one starts it, the other finds it LIVE (whether or not they overlapped: `mark_live` is
    guarded by the status under the row lock); nothing is refunded and every entry fee stays paid (O6)."""
    bidders = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 3, balance_santim=FUNDS)
    users = [b.user_id for b in bidders]
    other = create_engine(clean_db.app, pool_size=4, max_overflow=0)  # the second engine's own pool
    drops = []
    try:
        for _ in range(5):
            drop = await _drop_with(
                rig, bidders, live=False, min_registrations=10, start_in=timedelta(seconds=-1)
            )
            drops.append(drop)
            outcomes = await asyncio.gather(
                run_action(rig.engine, "start", drop), run_action(other, "start", drop)
            )
            assert sorted((o.result, o.detail) for o in outcomes) == [
                ("DONE", "STARTED"),
                ("NOTHING", "not SCHEDULED"),
            ]
        async with rig.engine.connect() as conn:
            refunds = (
                await conn.execute(
                    text("SELECT count(*) FROM ledger_entries WHERE type = 'ENTRY_FEE_REFUND'")
                )
            ).scalar_one()
            started = (
                await conn.execute(
                    text(
                        "SELECT count(*) FROM audit_log WHERE action = 'drop.started' AND entity_id = ANY(:d)"
                    ),
                    {"d": drops},
                )
            ).scalar_one()
        assert (refunds, started) == (0, len(drops))  # one start per drop, no refund
        assert await _balances(rig.engine, users) == dict.fromkeys(users, FUNDS - len(drops) * ENTRY)
        async with snapshot(rig.engine) as conn:
            assert await check_all(conn) == []
    finally:
        await other.dispose()

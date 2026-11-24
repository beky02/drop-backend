"""B06 bids under concurrency: the lock order, no `user_limits` lock (B04 decision 4), same-key races, one
token for two bids, many bidders at once, and rejections recorded without the drop lock.

Races are forced where it matters: a "holder" connection takes the row the race is about, the bids are seen
waiting in `pg_locks`, then the holder lets go. The API gets its own pool (30); holders and probes use
another.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.limits import addis_day_key, addis_month_key
from app.modules.bids import metrics
from app.modules.bids import repo as bids_repo
from app.modules.invariants.interface import check_all
from app.shared.db import LOCK_TIMEOUT_SQLSTATE, create_engine, db_now_ms, snapshot, sqlstate_of, tx
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import grant_tokens, live_drop, make_bidders, post_bid, register
from tests._db import DbUrls, set_test_flags
from tests._keys import KeySet

pytestmark = pytest.mark.slow


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True, FREE_TOKENS_ENABLED=True)
    engine = create_engine(clean_db.app, pool_size=30, max_overflow=0)
    api, lifespan = await start_api(
        engine,
        telebirr_keys,
        clean_db,
        redis_url,
        rate_limit_bid_interval_ms=1,
        rate_limit_bid_user_count=10_000,
    )
    try:
        yield api
    finally:
        await stop_api(api, lifespan)
        await engine.dispose()


@pytest.fixture
async def side(clean_db: DbUrls) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(clean_db.app, pool_size=4, max_overflow=0)
    yield engine
    await engine.dispose()


async def _waiters(side: AsyncEngine) -> int:
    async with side.connect() as probe:
        return int(
            (
                await probe.execute(
                    text(
                        "SELECT count(*) FROM pg_locks WHERE NOT granted "
                        "AND locktype IN ('tuple', 'transactionid', 'relation')"
                    )
                )
            ).scalar_one()
        )


async def _wait_for_waiters(side: AsyncEngine, n: int) -> None:
    for _ in range(300):
        if await _waiters(side) >= n:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"expected {n} waiting lock requests, saw {await _waiters(side)}")


async def _locked(side: AsyncEngine, sql: str, params: dict[str, Any]) -> bool:
    """Is the row `sql` selects locked by someone else? (`FOR UPDATE NOWAIT` from a side connection.)"""
    try:
        async with side.begin() as conn:
            await conn.execute(text(f"{sql} FOR UPDATE NOWAIT"), params)
    except DBAPIError as err:
        assert sqlstate_of(err) == LOCK_TIMEOUT_SQLSTATE
        return True
    return False


# ------------------------------------------------------------------ lock order
async def test_bids_take_locks_in_order(rig: ApiRig, side: AsyncEngine) -> None:
    """drop → registration → wallet → spend_counters, day before month (CLAUDE.md rule 3). Hold each in turn:
    the bid waits on it while already holding every earlier lock, and none after it. The wallet is the
    exception (B09c, R13 = A): the bid never waits for it while holding the drop, so a held wallet is a 503
    with every lock let go; the counter rounds show the wallet is taken after the registration."""
    drop = await live_drop(rig.engine)
    (a,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1)
    async with tx(rig.engine) as conn:  # the counter rows exist, so the bid's upsert locks them
        now = await db_now_ms(conn)
        for period in (addis_day_key(now), addis_month_key(now)):
            await conn.execute(
                text("INSERT INTO spend_counters (user_id, period, spent_santim) VALUES (:u, :p, 0)"),
                {"u": a.user_id, "p": period},
            )
    rows = {
        "drop": ("SELECT 1 FROM drops WHERE id = :d", {"d": drop}),
        "registration": (
            "SELECT 1 FROM registrations WHERE drop_id = :d AND user_id = :u",
            {"d": drop, "u": a.user_id},
        ),
        "wallet": ("SELECT 1 FROM wallets WHERE user_id = :u", {"u": a.user_id}),
        "day": ("SELECT 1 FROM spend_counters WHERE user_id = :u AND period LIKE 'D:%'", {"u": a.user_id}),
        "month": ("SELECT 1 FROM spend_counters WHERE user_id = :u AND period LIKE 'M:%'", {"u": a.user_id}),
    }
    order = list(rows)
    bid_number = 1
    for i, held in enumerate(order[1:], start=1):
        async with side.connect() as holder:
            await holder.begin()
            sql, params = rows[held]
            await holder.execute(text(f"{sql} FOR UPDATE"), params)
            seen: list[metrics.BidTimings] = []
            metrics.add_observer(seen.append)
            try:
                task = asyncio.create_task(post_bid(rig.client, a, drop, bid_number))
                if held == "wallet":
                    # NOWAIT, two more tries, then 503. B13a: the three BUSY tries prove it, not a time bound:
                    # a bid that waited for the wallet would also answer 503, after the 2 s lock timeout
                    resp = await asyncio.wait_for(task, 5.0)
            finally:
                metrics.remove_observer(seen.append)
            if held == "wallet":
                assert (resp.status_code, resp.json()["code"]) == (503, "INTERNAL"), resp.text
                assert [t.outcome for t in seen].count("BUSY") == 3, [t.outcome for t in seen]
                for earlier in order[:i]:
                    sql_e, params_e = rows[earlier]
                    assert not await _locked(side, sql_e, params_e), f"{earlier} still held after the 503"
                await holder.rollback()
                continue
            await _wait_for_waiters(side, 1)
            for earlier in order[:i]:  # the bid holds every lock before the one it waits for
                sql_e, params_e = rows[earlier]
                assert await _locked(side, sql_e, params_e), f"{earlier} not held while waiting on {held}"
            for later in order[i + 1 :]:  # and none after it
                sql_l, params_l = rows[later]
                assert not await _locked(side, sql_l, params_l), f"{later} held before {held}"
            await holder.rollback()
        resp = await task
        assert resp.status_code == 201, resp.text
        # outbid so the next round can bid again
        (other,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1)
        assert (await post_bid(rig.client, other, drop, 1)).status_code == 201
        bid_number += 1


async def test_bid_not_blocked_by_user_limits_lock(rig: ApiRig, side: AsyncEngine) -> None:
    drop = await live_drop(rig.engine)
    (a,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1)
    async with tx(rig.engine) as conn:
        await conn.execute(text("INSERT INTO user_limits (user_id) VALUES (:u)"), {"u": a.user_id})
    async with side.connect() as holder:
        await holder.begin()
        await holder.execute(
            text("SELECT 1 FROM user_limits WHERE user_id = :u FOR UPDATE"), {"u": a.user_id}
        )
        resp = await asyncio.wait_for(post_bid(rig.client, a, drop, 1), 1.5)  # under the 2 s lock_timeout
        assert resp.status_code == 201, resp.text
        await holder.rollback()


# ------------------------------------------------------------------ same key, one token, many bidders
async def _hold_drops(holder: AsyncConnection, drops: list[uuid.UUID]) -> None:
    await holder.begin()
    for d in drops:
        await holder.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": d})


async def test_same_key_concurrent_one_bid(rig: ApiRig, side: AsyncEngine) -> None:
    drop = await live_drop(rig.engine)
    (a,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1)
    key = uuid.uuid4()
    async with side.connect() as holder:
        await _hold_drops(holder, [drop])
        tasks = [asyncio.create_task(post_bid(rig.client, a, drop, 1, key=key)) for _ in range(2)]
        await _wait_for_waiters(side, 2)  # both passed the replay check: neither saw a stored answer
        await holder.rollback()
    first, second = await asyncio.gather(*tasks)
    assert first.status_code == second.status_code == 201 and first.json() == second.json()
    async with rig.engine.connect() as conn:
        n_bids = (await conn.execute(text("SELECT count(*) FROM bids"))).scalar_one()
        n_debits = (
            await conn.execute(text("SELECT count(*) FROM ledger_entries WHERE type = 'BID_DEBIT'"))
        ).scalar_one()
        n_attempts = (await conn.execute(text("SELECT count(*) FROM bid_attempts"))).scalar_one()
    assert (n_bids, n_debits, n_attempts) == (1, 1, 1)


async def test_same_key_after_being_outbid_still_one_bid(rig: ApiRig, side: AsyncEngine) -> None:
    """A duplicate that looked before the original committed (forced: `find` misses) reaches the lock after
    someone outbid the original. As bid #2 it is accepted inside its transaction, but its attempt insert hits
    the unique key: the transaction rolls back (no second charge) and the stored answer decides (another body
    → 422). As the same request (#1, now FEE_CHANGED) its rejection defers to the stored 201."""
    drop = await live_drop(rig.engine)
    a, b = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2)
    key = uuid.uuid4()
    original = await post_bid(rig.client, a, drop, 1, key=key)
    assert original.status_code == 201
    assert (await post_bid(rig.client, b, drop, 1)).status_code == 201

    real_find = bids_repo.find

    async def find_misses(conn: AsyncConnection, user_id: uuid.UUID, k: str) -> Any:
        now, _ = await real_find(conn, user_id, k)
        return now, None  # as if the original hadn't committed when the duplicate looked

    bids_repo_find = "app.modules.bids.repo.find"
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(bids_repo_find, find_misses)
        duplicate = await post_bid(rig.client, a, drop, 2, key=key)
    assert duplicate.status_code == 422  # a different body (bid #2) under the same key
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(bids_repo_find, find_misses)
        same = await post_bid(rig.client, a, drop, 1, key=key)  # the same request: #1 is now FEE_CHANGED
    assert same.status_code == 201 and same.json() == original.json()
    async with rig.engine.connect() as conn:
        mine = (
            await conn.execute(text("SELECT count(*) FROM bids WHERE user_id = :u"), {"u": a.user_id})
        ).scalar_one()
        debits = (
            await conn.execute(
                text("SELECT count(*) FROM ledger_entries WHERE type = 'BID_DEBIT' AND user_id = :u"),
                {"u": a.user_id},
            )
        ).scalar_one()
        wallet = (
            await conn.execute(
                text("SELECT balance_santim FROM wallets WHERE user_id = :u"), {"u": a.user_id}
            )
        ).scalar_one()
        spent = (
            await conn.execute(
                text("SELECT max(spent_santim) FROM spend_counters WHERE user_id = :u"), {"u": a.user_id}
            )
        ).scalar_one()
    assert (mine, debits, wallet, spent) == (1, 1, 50_000 - 200, 200)  # charged once, for one bid
    async with snapshot(rig.engine) as conn:
        assert await check_all(conn) == []


async def test_same_key_two_drops_concurrent_one_bid(rig: ApiRig, side: AsyncEngine) -> None:
    d1, d2 = await live_drop(rig.engine), await live_drop(rig.engine)
    (a,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, d1, 1)
    async with tx(rig.engine) as conn:
        await register(conn, d2, a.user_id, 0, await db_now_ms(conn))
    key = uuid.uuid4()
    async with side.connect() as holder:
        await _hold_drops(holder, [d1, d2])
        tasks = [asyncio.create_task(post_bid(rig.client, a, d, 1, key=key)) for d in (d1, d2)]
        await _wait_for_waiters(side, 2)
        await holder.rollback()
    codes = sorted(r.status_code for r in await asyncio.gather(*tasks))
    assert codes == [201, 422]
    async with rig.engine.connect() as conn:
        n_debits = (
            await conn.execute(text("SELECT count(*) FROM ledger_entries WHERE type = 'BID_DEBIT'"))
        ).scalar_one()
    assert n_debits == 1


async def test_two_token_bids_one_token(rig: ApiRig, side: AsyncEngine) -> None:
    """Two token bids at once with one token: one uses it, the other pays from the balance (never both the
    token, never neither). This shows the outcome, not `SKIP LOCKED` itself: a plain `FOR UPDATE` would end
    the same way after a wait."""
    d1, d2 = await live_drop(rig.engine), await live_drop(rig.engine)
    (a,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, d1, 1)
    async with tx(rig.engine) as conn:
        await register(conn, d2, a.user_id, 0, await db_now_ms(conn))
    await grant_tokens(rig.engine, a.user_id, 1)
    async with side.connect() as holder:
        await _hold_drops(holder, [d1, d2])
        tasks = [asyncio.create_task(post_bid(rig.client, a, d, 1, use_free_token=True)) for d in (d1, d2)]
        await _wait_for_waiters(side, 2)
        await holder.rollback()
    responses = await asyncio.gather(*tasks)
    assert [r.status_code for r in responses] == [201, 201]
    assert sorted(r.json()["paidWith"] for r in responses) == ["BALANCE", "FREE_TOKEN"]


async def test_many_bidders_one_drop_seq_contiguous(rig: ApiRig, readonly_engine: AsyncEngine) -> None:
    drop = await live_drop(rig.engine, entry_fee_santim=1000)
    bidders = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 100, entry_fee_santim=1000)
    responses = await asyncio.gather(*(post_bid(rig.client, b, drop, 1) for b in bidders))
    assert [r.status_code for r in responses] == [201] * 100
    seqs = sorted(r.json()["seq"] for r in responses)
    assert seqs == list(range(1, 101))
    async with snapshot(readonly_engine) as conn:
        assert await check_all(conn) == []


# ------------------------------------------------------------------ rejections: their own small transaction
async def test_rejection_recorded_after_drop_lock_released(
    rig: ApiRig, side: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    drop = await live_drop(rig.engine)
    (spectator,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1)
    seen: list[bool] = []
    real = bids_repo.insert_rejected

    async def probing(conn: AsyncConnection, **kwargs: Any) -> bool:
        seen.append(await _locked(side, "SELECT 1 FROM drops WHERE id = :d", {"d": drop}))
        return await real(conn, **kwargs)

    monkeypatch.setattr("app.modules.bids.repo.insert_rejected", probing)
    resp = await post_bid(rig.client, spectator, drop, 1)
    assert resp.json()["code"] == "NOT_REGISTERED"
    assert seen == [False]  # the drop row was free while the attempt was written


# ------------------------------------------------------------------ the clock is read under the drop lock
async def test_bid_waiting_on_drop_lock_past_deadline_is_too_late(rig: ApiRig, side: AsyncEngine) -> None:
    """ADR-002 pinned (concurrency review M1): a bid that waits on the drop row across the deadline is decided
    on the clock read after the lock (TOO_LATE), never on one read before it (it would be accepted)."""
    drop = await live_drop(rig.engine)
    (a,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1)
    async with side.connect() as holder:
        await holder.begin()
        await holder.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
        sent = time.monotonic()
        task = asyncio.create_task(post_bid(rig.client, a, drop, 1))
        await _wait_for_waiters(side, 1)
        # B13a (review M-b): the deadline comes near only once the bid waits on the row (not yet committed).
        # The bid waits about 0.3 s against its 2 s lock_timeout (it waited 1.1 s), and a clock read before
        # the lock would come before this deadline existed, so it would always be accepted (the bug caught)
        await holder.execute(
            text(
                "UPDATE drops SET deadline_at = date_trunc('milliseconds', clock_timestamp()) "
                "+ interval '50 milliseconds' WHERE id = :d"
            ),
            {"d": drop},
        )
        await asyncio.sleep(0.3)  # past it while the bid waits (a sleep never ends early)
        await holder.commit()  # the holder does not close: the bid sees the near deadline once it has the row
    resp = await task
    print(f"\nB13a: the bid answered {(time.monotonic() - sent) * 1000:.0f} ms after it was sent")  # noqa: T201
    assert resp.status_code == 409 and resp.json()["code"] == "TOO_LATE", resp.text
    assert resp.json()["lateByMs"] >= 100


async def test_break_committed_during_the_lock_wait_is_seen(rig: ApiRig, side: AsyncEngine) -> None:
    """Money/concurrency review M2: `user_limits` is read under the drop lock, so a break committed while the
    bid waited for the row stops it (ON_BREAK), as the spec asks."""
    drop = await live_drop(rig.engine)
    (a,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1)
    async with side.connect() as holder:
        await holder.begin()
        await holder.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
        task = asyncio.create_task(post_bid(rig.client, a, drop, 1))
        await _wait_for_waiters(side, 1)
        resp = await rig.client.post("/v1/me/break", json={"duration": "24h"}, headers=a.headers())
        assert resp.status_code == 200, resp.text
        await holder.rollback()
    assert (await task).json()["code"] == "ON_BREAK"

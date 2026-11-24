"""B07 lock waits (B05 concurrency review L3, plan D15): the engine's lifecycle transactions wait up to 5 s
for the drop's row, longer than a join's 2 s, and a lock timeout (55P03) is retried, never half-done.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.lifecycle import service as lifecycle_service
from app.modules.lifecycle.interface import run_action
from app.shared.db import create_engine
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import live_drop, make_bidders
from tests._db import DbUrls, set_test_flags
from tests._drops import insert_drop, insert_product
from tests._engine import running_engine, wait_until
from tests._keys import KeySet

pytestmark = pytest.mark.slow


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    engine = create_engine(clean_db.app, pool_size=10, max_overflow=0)
    api, lifespan = await start_api(engine, telebirr_keys, clean_db, redis_url)
    try:
        yield api
    finally:
        await stop_api(api, lifespan)
        await engine.dispose()


@pytest.fixture
async def side(clean_db: DbUrls) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(clean_db.app, pool_size=3, max_overflow=0)
    yield engine
    await engine.dispose()


async def _waiting(side: AsyncEngine, n: int) -> bool:
    async with side.connect() as conn:
        waiting = (
            await conn.execute(
                text(
                    "SELECT count(*) FROM pg_locks WHERE NOT granted AND locktype IN ('tuple', "
                    "'transactionid')"
                )
            )
        ).scalar_one()
    return int(waiting) >= n


async def test_start_is_not_held_by_a_join_on_a_busy_wallet(rig: ApiRig, side: AsyncEngine) -> None:
    """A join that passed its time check holds the drop `FOR SHARE` while it waits on the user's wallet. Since
    B09c that wait is a true 50 ms (it was up to the 2 s `lock_timeout` per wait), so the join answers 503 and
    the start at `start_at` has nothing to queue behind. The start's own FOR UPDATE wait behind a join under a
    chain of writers is measured in `test_join_wallet_wait.py`."""
    async with rig.engine.begin() as conn:
        drop, start_at = await insert_drop(
            conn, await insert_product(conn), start_in=timedelta(milliseconds=1200), min_registrations=0
        )
    (user,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1, balance_santim=5000)
    async with side.connect() as holder:
        await holder.begin()
        await holder.execute(text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": user.user_id})
        began = time.perf_counter()
        resp = await rig.client.post(f"/v1/drops/{drop}/registrations", headers=user.headers())
        join_took = time.perf_counter() - began

        async def started() -> bool:
            async with side.connect() as conn:
                return bool(
                    (await conn.execute(text("SELECT clock_timestamp() >= :s"), {"s": start_at})).scalar()
                )

        await wait_until(started, within=10, what="start_at")  # ~1.2 s of it planned
        began = time.perf_counter()
        outcome = await run_action(rig.engine, "start", drop)
        waited = time.perf_counter() - began
        await holder.rollback()
    assert (resp.status_code, resp.json()["code"]) == (503, "INTERNAL")  # the join's own 50 ms ran out
    assert resp.headers["retry-after"] == "1"
    print(f"\nB13a: the join {join_took * 1000:.0f} ms, the start {waited * 1000:.0f} ms")  # noqa: T201
    # B13a: 1 s, not 0.5 s: the join took 104-222 ms under coverage. Any bound under the 2 s lock_timeout
    # tells the designs apart: a join that waited for the wallet can't answer before it.
    assert join_took < 1.0  # not the 2 s lock_timeout
    assert (outcome.result, outcome.detail) == ("DONE", "STARTED"), outcome
    assert waited < 1.0  # 47-111 ms under coverage
    async with rig.engine.connect() as conn:
        assert (
            await conn.execute(text("SELECT count(*) FROM registrations WHERE drop_id = :d"), {"d": drop})
        ).scalar_one() == 0


async def test_lock_timeout_is_retried(
    rig: ApiRig, side: AsyncEngine, clean_db: DbUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A close that can't get the row in time is BUSY: nothing written, and a later tick closes the drop."""
    monkeypatch.setattr(lifecycle_service, "LIFECYCLE_LOCK_TIMEOUT_MS", 300)
    drop = await live_drop(rig.engine, deadline_in=timedelta(seconds=-1))
    async with side.connect() as holder:
        await holder.begin()
        await holder.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
        busy = await run_action(rig.engine, "close", drop)
        assert (busy.result, busy.detail) == ("BUSY", "lock timeout")
        async with running_engine(clean_db) as eng:
            await asyncio.sleep(1.0)  # a few ticks, each BUSY
            assert any(o.result == "BUSY" for o in eng.leader.outcomes)
            async with rig.engine.connect() as conn:
                assert (
                    await conn.execute(text("SELECT status FROM drops WHERE id = :d"), {"d": drop})
                ).scalar_one() == "LIVE"
            await holder.rollback()  # the row is free again

            async def closed() -> bool:
                async with rig.engine.connect() as conn:
                    status = (
                        await conn.execute(text("SELECT status FROM drops WHERE id = :d"), {"d": drop})
                    ).scalar_one()
                return bool(status == "NO_WINNER")

            await wait_until(closed, within=5, what="the retry")
    async with rig.engine.connect() as conn:
        closes = (
            await conn.execute(
                text("SELECT count(*) FROM outbox WHERE topic = :t AND payload->>'type' = 'closed'"),
                {"t": f"drop.{drop}"},
            )
        ).scalar_one()
    assert closes == 1

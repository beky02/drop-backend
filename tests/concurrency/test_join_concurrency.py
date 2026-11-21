"""B05 join under concurrency (criteria 3 and 4; B04 decision 4).

Races are forced where it matters: a "holder" connection takes the lock the race is about, the requests are
seen waiting in `pg_locks`, then the holder lets go. The API gets its own pool (30), and the holder and the
probe use another engine, so a held lock can never starve the pool the requests need.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.modules.invariants.interface import check_all
from app.shared.db import create_engine, snapshot
from tests._api import ApiRig, start_api
from tests._db import DbUrls
from tests._keys import KeySet

pytestmark = [pytest.mark.slow, pytest.mark.usefixtures("paid_flags_on")]
FEE = 1000
_REG_COUNT = "(payload->>'registeredCount')::int"


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet) -> AsyncIterator[ApiRig]:
    engine = create_engine(clean_db.app, pool_size=30, max_overflow=0)
    api, lifespan = await start_api(engine, telebirr_keys, clean_db)
    try:
        yield api
    finally:
        await api.client.aclose()
        await api.telebirr.adapter.aclose()
        await lifespan.__aexit__(None, None, None)
        await engine.dispose()


@pytest.fixture
async def side(clean_db: DbUrls) -> AsyncIterator[AsyncEngine]:
    """Holder and probe connections, apart from the API's pool."""
    engine = create_engine(clean_db.app, pool_size=3, max_overflow=0)
    yield engine
    await engine.dispose()


async def _join(api: ApiRig, session: dict[str, Any], drop: uuid.UUID, key: uuid.UUID | None = None) -> Any:
    return await api.client.post(f"/v1/drops/{drop}/registrations", headers=api.write_headers(session, key))


async def _wait_for_lock_waiters(side: AsyncEngine, n: int) -> None:
    waiting = 0
    for _ in range(200):
        async with side.connect() as probe:
            waiting = (
                await probe.execute(
                    text(
                        "SELECT count(*) FROM pg_locks WHERE NOT granted "
                        "AND locktype IN ('tuple', 'transactionid', 'relation')"
                    )
                )
            ).scalar_one()
        if waiting >= n:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"only {waiting} requests were waiting on the lock, expected {n}")


async def _count(engine: AsyncEngine, sql: str, **params: Any) -> int:
    async with snapshot(engine) as conn:
        return int((await conn.execute(text(sql), params)).scalar_one())


async def _sessions(api: ApiRig, n: int, *, fund: int = 5000) -> list[dict[str, Any]]:
    out = []
    for i in range(n):
        s = await api.consented_session(f"2519{77_000_000 + i:08d}")
        await api.fund(s, fund)
        out.append(s)
    return out


# ------------------------------------------------------------------ criterion 3
async def test_same_key_concurrent_one_entry(rig: ApiRig, side: AsyncEngine) -> None:
    """Two retries with one key, forced to overlap on the registration insert: both 201, one debit."""
    (session,) = await _sessions(rig, 1)
    user = await rig.user_id(session)
    drop = await rig.scheduled_drop(entry_fee_santim=FEE)
    key = uuid.uuid4()
    async with side.connect() as holder:
        await holder.execute(
            text("INSERT INTO registrations (drop_id, user_id) VALUES (:d, :u)"), {"d": drop, "u": user}
        )
        tasks = [asyncio.create_task(_join(rig, session, drop, key)) for _ in range(2)]
        await _wait_for_lock_waiters(side, 2)
        await holder.rollback()
        first, second = await asyncio.gather(*tasks)
    assert first.status_code == second.status_code == 201, (first.text, second.text)
    assert first.json() == second.json()
    debits = await _count(
        rig.engine,
        "SELECT count(*) FROM ledger_entries WHERE user_id = :u AND type = 'ENTRY_FEE_DEBIT'",
        u=user,
    )
    assert debits == 1


async def test_many_keys_one_user_one_registration(rig: ApiRig) -> None:
    (session,) = await _sessions(rig, 1)
    user = await rig.user_id(session)
    drop = await rig.scheduled_drop(entry_fee_santim=FEE)
    results = await asyncio.gather(*(_join(rig, session, drop) for _ in range(10)))
    assert sorted(r.status_code for r in results) == [200] * 9 + [201]
    assert await _count(rig.engine, "SELECT count(*) FROM registrations WHERE user_id = :u", u=user) == 1
    assert await _count(rig.engine, "SELECT balance_santim FROM wallets WHERE user_id = :u", u=user) == 4000


async def test_many_users_join_paid_drop(rig: ApiRig, readonly_engine: AsyncEngine) -> None:
    sessions = await _sessions(rig, 100)
    drop = await rig.scheduled_drop(entry_fee_santim=FEE)
    results = await asyncio.gather(*(_join(rig, s, drop) for s in sessions))
    failed = [r.text for r in results if r.status_code != 201]
    assert not failed, failed[:3]
    assert {r.json()["balanceAfterSantim"] for r in results} == {4000}
    assert await _count(rig.engine, "SELECT count(*) FROM registrations WHERE drop_id = :d", d=drop) == 100
    debits = await _count(rig.engine, "SELECT count(*) FROM ledger_entries WHERE type = 'ENTRY_FEE_DEBIT'")
    assert debits == 100
    # The REST count is exact after commit. The `registered` events are not: joins that commit together each
    # count only what was committed before them (plan risk 1; the B08 snapshot is authoritative).
    detail = await rig.client.get(f"/v1/drops/{drop}")
    assert detail.json()["registeredCount"] == 100
    topic = f"drop.{drop}"
    events = await _count(rig.engine, "SELECT count(*) FROM outbox WHERE topic = :t", t=topic)
    low = await _count(rig.engine, f"SELECT min({_REG_COUNT}) FROM outbox WHERE topic = :t", t=topic)
    high = await _count(rig.engine, f"SELECT max({_REG_COUNT}) FROM outbox WHERE topic = :t", t=topic)
    assert events == 100 and 1 <= low <= high <= 100
    async with snapshot(readonly_engine) as conn:
        assert await check_all(conn) == []


# ------------------------------------------------------------------ criterion 4
async def _engine_start(conn: AsyncConnection, drop: uuid.UUID) -> datetime:
    """What B07's start does: under the drop's FOR UPDATE, LIVE + started_at + first deadline."""
    started: datetime = (
        await conn.execute(
            text(
                "UPDATE drops SET status = 'LIVE', "
                "started_at = date_trunc('milliseconds', clock_timestamp()), "
                "deadline_at = date_trunc('milliseconds', clock_timestamp()) + interval '300 seconds' "
                "WHERE id = :d RETURNING started_at"
            ),
            {"d": drop},
        )
    ).scalar_one()
    return started


async def test_join_waits_for_start_lock_then_join_closed(rig: ApiRig, side: AsyncEngine) -> None:
    (session,) = await _sessions(rig, 1)
    user = await rig.user_id(session)
    drop = await rig.scheduled_drop(entry_fee_santim=FEE)
    async with side.connect() as engine_conn:
        await engine_conn.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
        task = asyncio.create_task(_join(rig, session, drop))
        await _wait_for_lock_waiters(side, 1)
        await _engine_start(engine_conn, drop)
        await engine_conn.commit()
        resp = await task
    assert (resp.status_code, resp.json()["code"]) == (409, "JOIN_CLOSED")
    assert await _count(rig.engine, "SELECT count(*) FROM registrations WHERE user_id = :u", u=user) == 0
    assert await _count(rig.engine, "SELECT balance_santim FROM wallets WHERE user_id = :u", u=user) == 5000


async def test_start_lock_rolled_back_clock_still_decides(rig: ApiRig, side: AsyncEngine) -> None:
    """The engine's start rolls back, but `start_at` passed while the join waited: the DB clock read after
    the lock says closed."""
    (session,) = await _sessions(rig, 1)
    drop = await rig.scheduled_drop(entry_fee_santim=FEE)
    async with side.begin() as conn:
        start: datetime = (
            await conn.execute(
                text(
                    "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) "
                    "+ interval '400 ms' WHERE id = :d RETURNING start_at"
                ),
                {"d": drop},
            )
        ).scalar_one()
    async with side.connect() as engine_conn:
        await engine_conn.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
        task = asyncio.create_task(_join(rig, session, drop))
        await _wait_for_lock_waiters(side, 1)
        for _ in range(100):  # until start_at has passed on the DB clock (well under lock_timeout)
            if (await engine_conn.execute(text("SELECT clock_timestamp()"))).scalar_one() > start:
                break
            await asyncio.sleep(0.05)
        await engine_conn.rollback()  # the drop stays SCHEDULED
        resp = await task
    assert (resp.status_code, resp.json()["code"]) == (409, "JOIN_CLOSED")


async def test_joins_racing_start_never_register_after_it(rig: ApiRig, side: AsyncEngine) -> None:
    """A stream of 50 joins (one every 10 ms) across the real `start_at`, with the engine starting the drop at
    `start_at` like B07 will. Joins before it may commit, joins after it are JOIN_CLOSED, no registration is
    ever later than the start, and the stream doesn't starve the engine's FOR UPDATE (the unlocked pre-check
    turns late joins away without touching the drop lock)."""
    sessions = await _sessions(rig, 50)
    drop = await rig.scheduled_drop(entry_fee_santim=FEE)
    async with side.begin() as conn:
        start_at: datetime = (
            await conn.execute(
                text(
                    "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) "
                    "+ interval '250 ms' WHERE id = :d RETURNING start_at"
                ),
                {"d": drop},
            )
        ).scalar_one()

    async def engine_start() -> datetime:
        async with side.connect() as clock:
            for _ in range(200):  # the engine's scheduler: wake at start_at (DB clock)
                if (await clock.execute(text("SELECT clock_timestamp()"))).scalar_one() >= start_at:
                    break
                await asyncio.sleep(0.005)
        async with side.begin() as engine_conn:
            await engine_conn.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
            return await _engine_start(engine_conn, drop)

    start_task = asyncio.create_task(engine_start())
    tasks: list[asyncio.Task[Any]] = []
    for s in sessions:
        tasks.append(asyncio.create_task(_join(rig, s, drop)))
        await asyncio.sleep(0.01)
    started_at = await start_task
    results = await asyncio.gather(*tasks)
    assert started_at - start_at < timedelta(milliseconds=500), "the start waited behind the join stream"
    codes = [r.status_code if r.status_code == 201 else r.json()["code"] for r in results]
    assert set(codes) <= {201, "JOIN_CLOSED"}, codes
    joined = codes.count(201)
    assert 0 < joined < 50, f"no race: {joined} joined"
    async with snapshot(rig.engine) as conn:
        regs = (
            await conn.execute(
                text("SELECT registered_at FROM registrations WHERE drop_id = :d"), {"d": drop}
            )
        ).all()
        debits = (
            await conn.execute(text("SELECT count(*) FROM ledger_entries WHERE type = 'ENTRY_FEE_DEBIT'"))
        ).scalar_one()
    assert len(regs) == joined == debits
    assert all(r < start_at and r < started_at for (r,) in regs)


async def test_late_joins_never_queue_on_the_drop_lock(rig: ApiRig, side: AsyncEngine) -> None:
    """`start_at` has passed and the engine holds the drop row (mid-start). Late join attempts are turned away
    by the unlocked pre-check at once: they never queue behind the engine's FOR UPDATE, and so never hold a
    share lock the engine (or the next one) must wait for. Without the pre-check each would wait for the
    engine's commit, then take a share lock just to answer JOIN_CLOSED."""
    sessions = await _sessions(rig, 20, fund=5000)
    drop = await rig.scheduled_drop(entry_fee_santim=FEE)
    async with side.begin() as conn:
        await conn.execute(
            text(
                "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) "
                "- interval '1 second' WHERE id = :d"
            ),
            {"d": drop},
        )
    async with side.connect() as engine_conn:
        await engine_conn.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
        t0 = time.monotonic()
        results = await asyncio.wait_for(
            asyncio.gather(*(_join(rig, s, drop) for s in sessions)), timeout=1.0
        )
        elapsed = time.monotonic() - t0
        await engine_conn.rollback()
    assert {r.json()["code"] for r in results} == {"JOIN_CLOSED"}
    assert elapsed < 1.0  # all 20 answered while the engine still held the lock


# ------------------------------------------------------------------ B04 decision 4
async def test_join_not_blocked_by_user_limits_lock(rig: ApiRig, side: AsyncEngine) -> None:
    """A limits change in flight (holding `user_limits FOR UPDATE`) doesn't stall a join: no lock there."""
    (session,) = await _sessions(rig, 1)
    user = await rig.user_id(session)
    drop = await rig.scheduled_drop(entry_fee_santim=FEE)
    async with side.connect() as holder:
        await holder.execute(
            text("INSERT INTO user_limits (user_id) VALUES (:u) ON CONFLICT (user_id) DO NOTHING"),
            {"u": user},
        )
        await holder.commit()
        await holder.execute(text("SELECT 1 FROM user_limits WHERE user_id = :u FOR UPDATE"), {"u": user})
        resp = await asyncio.wait_for(_join(rig, session, drop), timeout=1.5)  # under lock_timeout (2 s)
        assert resp.status_code == 201, resp.text
        await holder.rollback()


# ------------------------------------------------------------------ admin idempotency
async def test_admin_create_same_key_concurrent(rig: ApiRig) -> None:
    body, key = await rig.drop_body(), uuid.uuid4()
    results = await asyncio.gather(
        *(
            rig.client.post("/v1/admin/drops", json=body, headers=rig.admin_headers("OPS", key))
            for _ in range(5)
        )
    )
    assert [r.status_code for r in results] == [201] * 5
    assert len({r.json()["id"] for r in results}) == 1
    assert await _count(rig.engine, "SELECT count(*) FROM drops") == 1

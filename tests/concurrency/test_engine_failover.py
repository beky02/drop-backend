"""B07 criteria 2 and 3: an engine killed mid-drop is replaced and the overdue drop is closed by the sweeper
with `closed_at = deadline_at`; two engines at once still award each drop exactly once.

Criterion 2 and the standby test run real engine processes (`python -m app.entrypoints.engine`) and kill them
with SIGKILL: no shutdown code runs, the OS closes their sockets and Postgres ends their sessions (and the
leader lock with them). Criterion 3 runs two engines in this process with leadership bypassed, so both act.
"""

from __future__ import annotations

import asyncio
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.clock import to_ms
from app.modules.invariants.interface import check_all
from app.shared.db import create_engine, db_now_ms, snapshot, tx
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import live_drop, make_bidders, post_bid, register
from tests._db import DbUrls, set_test_flags
from tests._drops import insert_drop, insert_product
from tests._engine import EngineProcess, engine_id_of, running_engine, spawn_engine, wait_until
from tests._keys import KeySet

pytestmark = pytest.mark.slow

LOGS = Path(__file__).resolve().parents[2] / "build" / "engine-logs"


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    engine = create_engine(clean_db.app, pool_size=20, max_overflow=0)
    api, lifespan = await start_api(
        engine,
        telebirr_keys,
        clean_db,
        redis_url,
        rate_limit_bid_interval_ms=1,
        rate_limit_bid_user_count=100_000,
    )
    try:
        yield api
    finally:
        await stop_api(api, lifespan)
        await engine.dispose()


@pytest.fixture
def processes() -> Iterator[list[EngineProcess]]:
    """Every engine process a test starts; all of them are gone when it ends, pass or fail."""
    started: list[EngineProcess] = []
    yield started
    for process in started:
        process.kill()


async def _row(engine: AsyncEngine, drop: uuid.UUID) -> Any:
    async with engine.connect() as conn:
        return (await conn.execute(text("SELECT * FROM drops WHERE id = :d"), {"d": drop})).one()


async def _status_is(engine: AsyncEngine, drop: uuid.UUID, status: str) -> bool:
    return str((await _row(engine, drop)).status) == status


async def _db_now_ms(engine: AsyncEngine) -> int:
    async with engine.connect() as conn:
        return to_ms(await db_now_ms(conn))


# ------------------------------------------------------------------ criterion 2
async def test_kill_engine_mid_drop_restart_sweeps_overdue(
    rig: ApiRig, clean_db: DbUrls, redis_url: str, processes: list[EngineProcess]
) -> None:
    async with tx(rig.engine) as conn:
        drop, _ = await insert_drop(
            conn,
            await insert_product(conn),
            start_in=timedelta(seconds=2),
            phases=((0, 4),),
            entry_fee_santim=0,
            min_registrations=2,
        )
    a, b = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2)
    first = spawn_engine(clean_db, redis_url, LOGS)
    processes.append(first)
    first_id = await engine_id_of(first)
    await wait_until(
        lambda: _status_is(rig.engine, drop, "LIVE"), within=20, what="engine #1 to start the drop"
    )
    assert (await post_bid(rig.client, a, drop, 1)).status_code == 201
    assert (await post_bid(rig.client, b, drop, 1)).status_code == 201
    first.kill()  # mid-drop: the deadline is ~4 s away
    deadline = (await _row(rig.engine, drop)).deadline_at

    async def overdue() -> bool:
        return await _db_now_ms(rig.engine) > to_ms(deadline) + 1500

    await wait_until(overdue, within=30, what="the deadline to pass with no engine")  # ~5.5 s of it planned
    assert (await _row(rig.engine, drop)).status == "LIVE"  # nobody closed it
    second = spawn_engine(clean_db, redis_url, LOGS)
    processes.append(second)
    second_id = await engine_id_of(second)
    await wait_until(
        lambda: _status_is(rig.engine, drop, "AWARDED"), within=20, what="the sweep after restart"
    )
    row = await _row(rig.engine, drop)
    async with rig.engine.connect() as conn:
        last = (
            await conn.execute(
                text(
                    "SELECT id, user_id, deadline_after FROM bids WHERE drop_id = :d ORDER BY seq DESC "
                    "LIMIT 1"
                ),
                {"d": drop},
            )
        ).one()
        award = (await conn.execute(text("SELECT * FROM awards WHERE drop_id = :d"), {"d": drop})).one()
        closes = (
            await conn.execute(
                text("SELECT count(*) FROM outbox WHERE topic = :t AND payload->>'type' = 'closed'"),
                {"t": f"drop.{drop}"},
            )
        ).scalar_one()
        audit = (
            await conn.execute(
                text("SELECT data FROM audit_log WHERE entity_id = :d AND action = 'drop.closed'"),
                {"d": drop},
            )
        ).one()
        started_by = (
            await conn.execute(
                text("SELECT data FROM audit_log WHERE entity_id = :d AND action = 'drop.started'"),
                {"d": drop},
            )
        ).one()
    assert row.closed_at == row.deadline_at == last.deadline_after  # the criterion: closed_at = deadline_at
    assert (award.winner_user_id, award.winning_bid_id) == (b.user_id, last.id)
    assert closes == 1
    assert started_by.data["engineId"] == str(first_id) and audit.data["engineId"] == str(second_id)
    assert audit.data["driftMs"] >= 1500  # closed late, by the restarted engine's sweep, not on time
    async with snapshot(rig.engine) as conn:
        assert await check_all(conn) == []


async def test_boot_sweep_closes_overdue_drops_at_once(rig: ApiRig, clean_db: DbUrls) -> None:
    """On becoming leader the engine sweeps first: drops already overdue close in its first tick."""
    drops = [await live_drop(rig.engine, deadline_in=timedelta(seconds=-s)) for s in (1, 60, 7200)]
    async with running_engine(
        clean_db, engine_tick_s=5.0
    ) as eng:  # a long tick: only the boot sweep can do it

        async def closed() -> bool:
            return all([await _status_is(rig.engine, d, "NO_WINNER") for d in drops])

        await wait_until(closed, within=4, what="the boot sweep")
        assert eng.leader.ticks == 1
    for d in drops:
        row = await _row(rig.engine, d)
        assert row.closed_at == row.deadline_at


# ------------------------------------------------------------------ criterion 3
async def test_two_engines_one_award_per_drop(rig: ApiRig, clean_db: DbUrls) -> None:
    drops = [
        await live_drop(rig.engine, phases=((0, 1),), deadline_in=timedelta(milliseconds=3000 + 50 * i))
        for i in range(50)
    ]
    bidders = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 3)
    async with tx(rig.engine) as conn:
        now = await db_now_ms(conn)
        for drop in drops:
            for b in bidders:
                await register(conn, drop, b.user_id, 0, now)
    for i, drop in enumerate(drops):
        if i % 5:  # 40 with bids, 10 without
            assert (await post_bid(rig.client, bidders[i % 3], drop, 1)).status_code == 201
    async with running_engine(clean_db) as one, running_engine(clean_db) as two:

        async def all_closed() -> bool:
            async with rig.engine.connect() as conn:
                live = (
                    await conn.execute(
                        text("SELECT count(*) FROM drops WHERE id = ANY(:d) AND status = 'LIVE'"),
                        {"d": drops},
                    )
                ).scalar_one()
            return int(live) == 0

        await wait_until(all_closed, within=30, what="every close")
    outcomes = [o for o in one.leader.outcomes + two.leader.outcomes if o.action == "close"]
    done = Counter(o.drop_id for o in outcomes if o.result == "DONE")
    assert set(done) == set(drops) and set(done.values()) == {1}  # each drop closed by exactly one engine
    lost = [o for o in outcomes if o.result == "NOTHING"]
    assert lost, "the two engines never raced for a close"  # the other engine found it closed under the lock
    async with rig.engine.connect() as conn:
        awards = Counter(
            r.drop_id
            for r in await conn.execute(
                text("SELECT drop_id FROM awards WHERE drop_id = ANY(:d)"), {"d": drops}
            )
        )
        closed_events = Counter(
            r.topic
            for r in await conn.execute(
                text("SELECT topic FROM outbox WHERE payload->>'type' = 'closed' AND topic = ANY(:t)"),
                {"t": [f"drop.{d}" for d in drops]},
            )
        )
        audits = Counter(
            r.entity_id
            for r in await conn.execute(
                text("SELECT entity_id FROM audit_log WHERE action = 'drop.closed' AND entity_id = ANY(:d)"),
                {"d": drops},
            )
        )
        bad_close = (
            await conn.execute(
                text(
                    "SELECT count(*) FROM drops WHERE id = ANY(:d) AND closed_at IS DISTINCT FROM deadline_at"
                ),
                {"d": drops},
            )
        ).scalar_one()
    with_bids = {d for i, d in enumerate(drops) if i % 5}
    assert set(awards) == with_bids and set(awards.values()) == {1}  # exactly one award per drop
    assert len(closed_events) == 50 and set(closed_events.values()) == {1}
    assert len(audits) == 50 and set(audits.values()) == {1}
    assert bad_close == 0
    async with snapshot(rig.engine) as conn:
        assert await check_all(conn) == []


async def test_standby_takes_over_when_leader_dies(
    rig: ApiRig, clean_db: DbUrls, redis_url: str, processes: list[EngineProcess]
) -> None:
    admin = create_async_engine(clean_db.admin)
    holders = text(
        "SELECT pid FROM pg_locks WHERE locktype = 'advisory' AND classid = 0 AND objid = 42 AND objsubid = "
        "1 "
        "AND granted"
    )

    async def holder_count() -> int:
        async with admin.connect() as conn:
            return len(list(await conn.execute(holders)))

    try:
        a = spawn_engine(clean_db, redis_url, LOGS)
        b = spawn_engine(clean_db, redis_url, LOGS)
        processes.extend([a, b])
        ids = {await engine_id_of(a): a, await engine_id_of(b): b}

        async def one_leader() -> bool:
            return (
                sum(p.logged("engine_leader_acquired") for p in ids.values()) == 1
                and await holder_count() == 1
            )

        await wait_until(one_leader, within=20, what="one leader")
        await asyncio.sleep(1.0)  # the standby keeps polling; still one leader
        assert sum(p.logged("engine_leader_acquired") for p in ids.values()) == 1
        leader = next(p for p in ids.values() if p.logged("engine_leader_acquired"))
        standby = next(p for p in ids.values() if p is not leader)
        leader.kill()
        await wait_until(
            lambda: _logged(standby, "engine_leader_acquired"), within=15, what="the standby to take over"
        )
        drop = await live_drop(rig.engine, deadline_in=timedelta(seconds=-1))
        await wait_until(lambda: _status_is(rig.engine, drop, "NO_WINNER"), within=10, what="the new leader")
        async with rig.engine.connect() as conn:
            audit = (
                await conn.execute(
                    text("SELECT data FROM audit_log WHERE entity_id = :d AND action = 'drop.closed'"),
                    {"d": drop},
                )
            ).one()
        assert audit.data["engineId"] == str(standby.engine_id)
    finally:
        await admin.dispose()


async def _logged(process: EngineProcess, event: str) -> bool:
    return process.logged(event)

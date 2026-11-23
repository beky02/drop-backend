"""B07 criterion 1: close latency (deadline → `closed` in the outbox) p95 < 1 s over 100 test drops.

The engine runs in-process (real ticks, timers and relay). Latency per drop = the `at` of its `drop.closed`
audit row − its `deadline_at`. The audit row is the close transaction's last write, taken after the global
audit lock, so the number includes that lock's queue (a burst) and stops just short of the commit; the
`closed` outbox row is written earlier in the same transaction (concurrency review). Half the drops get bids
first, through the API, so the closes include awards; the bids leave the deadlines where they are (1 s reset,
far earlier than the deadline). Numbers go to `build/close_latency.json` for the report.
"""

from __future__ import annotations

import json
import random
import statistics
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import to_ms
from app.modules.invariants.interface import check_all
from app.shared.db import create_engine, db_now_ms, snapshot, tx
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import live_drop, make_bidders, post_bid, register
from tests._db import DbUrls, set_test_flags
from tests._engine import running_engine, wait_until
from tests._keys import KeySet

pytestmark = [pytest.mark.slow, pytest.mark.perf]  # B13: make perf, without coverage
CRITERION_P95_MS = 1000  # B07 criterion 1
BURST_GUARD_MS = 3000  # a regression guard; the number goes into the report

BUILD = Path(__file__).resolve().parents[2] / "build"
DROPS = 100
ONE_SECOND_RESET = ((0, 1),)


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


async def _drops_with_bids(rig: ApiRig, deadlines_s: list[float]) -> tuple[list[uuid.UUID], set[uuid.UUID]]:
    """LIVE drops with these deadlines (seconds from now); every other one gets one or two bids."""
    drops = [
        await live_drop(rig.engine, phases=ONE_SECOND_RESET, deadline_in=timedelta(seconds=s))
        for s in deadlines_s
    ]
    with_bids = set(drops[::2])
    bidders = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 4)
    async with tx(rig.engine) as conn:
        now = await db_now_ms(conn)
        for drop in with_bids:
            for b in bidders:
                await register(conn, drop, b.user_id, 0, now)
    rng = random.Random(1)  # noqa: S311 - test data
    for i, drop in enumerate(sorted(with_bids)):
        first, second = bidders[i % 4], bidders[(i + 1) % 4]
        assert (await post_bid(rig.client, first, drop, 1)).status_code == 201
        if rng.random() < 0.5:
            assert (await post_bid(rig.client, second, drop, 1)).status_code == 201
    return drops, with_bids


async def _latencies(engine: AsyncEngine, drops: list[uuid.UUID]) -> list[int]:
    async with engine.connect() as conn:
        rows = list(
            await conn.execute(
                text(
                    "SELECT d.id, a.at, d.deadline_at, d.closed_at FROM drops d "
                    "JOIN outbox o ON o.topic = 'drop.' || d.id AND o.payload->>'type' = 'closed' "
                    "JOIN audit_log a ON a.entity = 'drop' AND a.entity_id = d.id "
                    "AND a.action = 'drop.closed' "
                    "WHERE d.id = ANY(:d)"
                ),
                {"d": drops},
            )
        )
    assert len(rows) == len(drops) == len({r.id for r in rows})  # one `closed` event and close audit per drop
    assert all(r.closed_at == r.deadline_at for r in rows)  # TDD §5.3
    return sorted(to_ms(r.at) - to_ms(r.deadline_at) for r in rows)


async def _check_closed(engine: AsyncEngine, drops: list[uuid.UUID], with_bids: set[uuid.UUID]) -> None:
    async with engine.connect() as conn:
        status = {
            r.id: r.status
            for r in await conn.execute(text("SELECT id, status FROM drops WHERE id = ANY(:d)"), {"d": drops})
        }
        awards = {
            r.drop_id
            for r in await conn.execute(
                text("SELECT drop_id FROM awards WHERE drop_id = ANY(:d)"), {"d": drops}
            )
        }
    assert {d for d, s in status.items() if s == "AWARDED"} == awards == with_bids
    assert {d for d, s in status.items() if s == "NO_WINNER"} == set(drops) - with_bids
    async with snapshot(engine) as conn:
        assert await check_all(conn) == []


def _summary(lat: list[int]) -> dict[str, Any]:
    return {
        "drops": len(lat),
        "p50_ms": statistics.median(lat),
        "p95_ms": lat[int(0.95 * (len(lat) - 1))],
        "p99_ms": lat[int(0.99 * (len(lat) - 1))],
        "max_ms": lat[-1],
    }


async def _all_closed(engine: AsyncEngine, drops: list[uuid.UUID]) -> bool:
    async with engine.connect() as conn:
        live = (
            await conn.execute(
                text("SELECT count(*) FROM drops WHERE id = ANY(:d) AND status = 'LIVE'"), {"d": drops}
            )
        ).scalar_one()
    return int(live) == 0


def _write(name: str, data: dict[str, Any]) -> None:
    BUILD.mkdir(exist_ok=True)
    path = BUILD / "close_latency.json"
    current = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    current[name] = data
    path.write_text(json.dumps(current, indent=1), encoding="utf-8")


async def test_close_latency_p95_under_1s_over_100_drops(
    rig: ApiRig, clean_db: DbUrls, redis_url: str
) -> None:
    rng = random.Random(7)  # noqa: S311 - test data
    deadlines = [round(5 + rng.uniform(0, 10), 3) for _ in range(DROPS)]  # spread over 10 s, in ms
    drops, with_bids = await _drops_with_bids(rig, deadlines)
    async with running_engine(clean_db, redis_url, engine_tick_s=1.0):  # the production tick
        await wait_until(lambda: _all_closed(rig.engine, drops), within=40, what="every close")
    latencies = await _latencies(rig.engine, drops)
    summary = _summary(latencies)
    _write("spread", summary)
    assert summary["p95_ms"] < CRITERION_P95_MS, summary  # the criterion
    assert latencies[0] >= 0  # never before the deadline
    await _check_closed(rig.engine, drops, with_bids)


async def test_close_latency_burst_reported(rig: ApiRig, clean_db: DbUrls, redis_url: str) -> None:
    """100 drops sharing one deadline: their closes queue on the pool and on the global audit lock."""
    drops, with_bids = await _drops_with_bids(rig, [8.0] * DROPS)
    async with running_engine(clean_db, redis_url, engine_tick_s=1.0):
        await wait_until(lambda: _all_closed(rig.engine, drops), within=40, what="every close")
    latencies = await _latencies(rig.engine, drops)
    summary = _summary(latencies)
    _write("burst_same_deadline", summary)
    assert summary["p95_ms"] < BURST_GUARD_MS, summary
    await _check_closed(rig.engine, drops, with_bids)

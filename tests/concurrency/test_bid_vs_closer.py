"""B06 criterion 2: bids against the close (TDD §5.3), rerun in B07 against the engine's own closer
(`lifecycle.close_due` / `close_in`, which replaced B06's stub `tests/_closer.py`).

A bid and the close take the same `FOR UPDATE` on the drop and both read the DB clock after it, so whichever
gets the row first decides: an accepted bid is always before the deadline it saw and before `closed_at`, and
nothing is accepted once the drop is closed.

The stochastic test aims each burst so its first request reaches the drop lock at T−5 ms. The in-process HTTP
path, authentication and pre-checks take tens of ms before the lock when 20 requests share one event loop, and
that varies, so the lead is measured in a warm-up and then steered round by round from where the previous
burst's first decision landed (the DB clock is measured against the local one first). Noise puts rounds on
both sides of T; the test requires both outcomes, so a mistimed run fails instead of passing vacuously. Two
deterministic tests pin each order.
"""

from __future__ import annotations

import asyncio
import json
import random
import time
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import to_ms
from app.modules.invariants.interface import check_all
from app.modules.lifecycle.interface import close_due, close_in
from app.shared.db import create_engine, db_now_ms, snapshot, tx
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import Bidder, live_drop, make_bidders, post_bid, register, snapshot_counts
from tests._db import DbUrls, set_test_flags
from tests._keys import KeySet

pytestmark = pytest.mark.slow

BUILD = Path(__file__).resolve().parents[2] / "build"
BIDDERS = 20
ROUNDS = 20
# each round's deadline, set when its drop is made (B13a: was 600; setup + lead took up to 164 ms of it)
RACE_MS = 1000
ONE_SECOND_RESET = ((0, 1),)  # a 1 s reset, so an extended round closes soon after


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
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
    """The closer and the probes, apart from the API's pool."""
    engine = create_engine(clean_db.app, pool_size=3, max_overflow=0)
    yield engine
    await engine.dispose()


async def _db_offset_ms(engine: AsyncEngine) -> float:
    """DB clock − local clock, from the lowest-RTT sample of ten."""
    best: tuple[float, float] | None = None
    async with engine.connect() as conn:
        for _ in range(10):
            t0 = time.time()
            db = await db_now_ms(conn)
            t1 = time.time()
            rtt, offset = t1 - t0, to_ms(db) - (t0 + t1) * 500
            if best is None or rtt < best[0]:
                best = (rtt, offset)
    assert best is not None
    return best[1]


async def _burst_latency_ms(rig: ApiRig, offset: float, bidders: list[Bidder]) -> float:
    """Median, over 3 warm-up bursts on a far deadline, of local send → the burst's first decision on the DB
    clock. 20 requests on one event loop reach the lock later than one alone."""
    samples = []
    for _ in range(3):
        drop = await live_drop(rig.engine)
        await _register_all(rig.engine, drop, bidders)
        sent = time.time() * 1000 + offset  # on the DB clock
        responses = await asyncio.gather(*(post_bid(rig.client, b, drop, 1) for b in bidders))
        assert all(r.status_code == 201 for r in responses), [r.text for r in responses]
        first = min(to_ms(datetime.fromisoformat(r.json()["acceptedAt"])) for r in responses)
        samples.append(first - sent)
    samples.sort()
    return samples[1]


async def _sleep_until(local_ms: float) -> None:
    delay = local_ms / 1000 - time.time()
    if delay > 0:
        await asyncio.sleep(delay)


async def _register_all(engine: AsyncEngine, drop: uuid.UUID, bidders: list[Bidder]) -> None:
    async with tx(engine) as conn:
        now = await db_now_ms(conn)
        for b in bidders:
            await register(conn, drop, b.user_id, 0, now)


async def _wait_for_lock_waiters(side: AsyncEngine, n: int) -> None:
    waiting = 0
    for _ in range(300):
        async with side.connect() as probe:
            waiting = (
                await probe.execute(
                    text(
                        "SELECT count(*) FROM pg_locks WHERE NOT granted "
                        "AND locktype IN ('tuple', 'transactionid')"
                    )
                )
            ).scalar_one()
        if waiting >= n:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"only {waiting} bids were waiting on the drop row, expected {n}")


async def _check_round(
    rig: ApiRig, drop: uuid.UUID, start_deadline: Any, responses: list[httpx.Response]
) -> None:
    async with rig.engine.connect() as conn:
        d = (
            await conn.execute(
                text("SELECT status, deadline_at, closed_at FROM drops WHERE id = :d"), {"d": drop}
            )
        ).one()
        bids = list(
            await conn.execute(
                text("SELECT seq, accepted_at, deadline_after FROM bids WHERE drop_id = :d ORDER BY seq"),
                {"d": drop},
            )
        )
    assert d.status == ("AWARDED" if bids else "NO_WINNER")  # B07: CLOSED is never stored (plan D7)
    accepted = [r for r in responses if r.status_code == 201]
    assert len(accepted) == len(bids)
    for r in responses:
        assert r.status_code in (201, 409), r.text
        if r.status_code == 409:
            code = r.json()["code"]
            assert code in ("TOO_LATE", "NOT_LIVE"), code
            if code == "TOO_LATE":
                assert r.json()["lateByMs"] >= 0
    deadline_seen = start_deadline
    for bid in bids:
        assert bid.accepted_at < deadline_seen  # accepted only before the deadline it saw
        assert bid.accepted_at < d.closed_at  # never "accepted" after "closed"
        assert bid.deadline_after >= deadline_seen  # and a bid never shortens the clock
        deadline_seen = bid.deadline_after
    assert d.closed_at == d.deadline_at == deadline_seen  # closed exactly at the last deadline


async def test_bids_at_t_minus_5ms_race_the_closer(rig: ApiRig, side: AsyncEngine) -> None:
    bidders = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, BIDDERS)
    offset = await _db_offset_ms(rig.engine)
    lead = await _burst_latency_ms(rig, offset, bidders) + 5  # send this long before T to land at T−5 ms
    rng = random.Random(6)  # noqa: S311 - test timing jitter, not security
    outcomes: list[str] = []
    landed: list[int] = []
    budget_used: list[float] = []  # B13a: of RACE_MS, what setup and the lead took (the race's margin)
    for _ in range(ROUNDS):
        drop = await live_drop(
            rig.engine,
            phases=ONE_SECOND_RESET,
            deadline_in=timedelta(milliseconds=RACE_MS),
            started_ago=timedelta(seconds=1),
        )
        await _register_all(rig.engine, drop, bidders)
        async with rig.engine.connect() as conn:
            t = (
                await conn.execute(text("SELECT deadline_at FROM drops WHERE id = :d"), {"d": drop})
            ).scalar_one()
        t_ms = to_ms(t)
        fire = t_ms - offset - lead + rng.uniform(-3, 3)  # local time

        async def burst(fire_at: float = fire, drop_id: uuid.UUID = drop) -> list[httpx.Response]:
            await _sleep_until(fire_at)
            return list(await asyncio.gather(*(post_bid(rig.client, b, drop_id, 1) for b in bidders)))

        async def closer(t_local: float = t_ms - offset, drop_id: uuid.UUID = drop) -> bool:
            await _sleep_until(t_local)
            first = await close_due(side, drop_id)
            result = first
            while not result.closed:  # a bid moved the deadline: wait for it (1 s reset), then close
                assert result.deadline_at is not None
                await _sleep_until(to_ms(result.deadline_at) - offset + 20)
                result = await close_due(side, drop_id)
            return first.closed

        # the deadline was set RACE_MS before T: setup so far, plus the lead still to come, must fit in it
        budget_used.append(round(time.time() * 1000 - (t_ms - offset - RACE_MS) + lead, 1))
        responses, closed_at_t = await asyncio.gather(burst(), closer())
        await _check_round(rig, drop, t, responses)
        n_accepted = sum(r.status_code == 201 for r in responses)
        # the closer closed at T exactly when no bid got in before it: never both, never neither
        assert closed_at_t == (n_accepted == 0), (closed_at_t, n_accepted)
        outcomes.append("extended" if n_accepted else "closed_at_T")
        async with rig.engine.connect() as conn:
            first = (
                await conn.execute(
                    text("SELECT min(decided_at) FROM bid_attempts WHERE drop_id = :d"), {"d": drop}
                )
            ).scalar_one()
        error = to_ms(first) - (t_ms - 5)  # > 0: the burst landed later than T−5 ms
        landed.append(to_ms(first) - t_ms)
        lead = min(max(lead + 0.7 * error, 0.0), 500.0)
    BUILD.mkdir(exist_ok=True)
    (BUILD / "bid_race.json").write_text(
        json.dumps(
            {"rounds": outcomes, "first_decision_minus_T_ms": landed, "budget_used_ms": budget_used}, indent=1
        ),
        encoding="utf-8",
    )
    assert {"closed_at_T", "extended"} <= set(outcomes), (outcomes, landed)  # both orders were exercised
    async with snapshot(rig.engine) as conn:
        assert await check_all(conn) == []


async def test_closer_holds_lock_bids_wait_then_not_live(rig: ApiRig, side: AsyncEngine) -> None:
    drop = await live_drop(rig.engine)
    bidders = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 5)
    before = await snapshot_counts(rig.engine, without=("attempts",))
    async with side.connect() as holder:
        await holder.begin()
        await holder.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
        sent = time.time()
        tasks = [asyncio.create_task(post_bid(rig.client, b, drop, 1)) for b in bidders]
        await _wait_for_lock_waiters(side, len(bidders))
        # B13a (review M-b): the deadline comes near only once the bids wait on the row: they wait about
        # 0.25 s against their 2 s lock_timeout (0.4 s before, after a deadline set before the setup)
        await holder.execute(
            text(
                "UPDATE drops SET deadline_at = date_trunc('milliseconds', clock_timestamp()) "
                "+ interval '50 milliseconds' WHERE id = :d"
            ),
            {"d": drop},
        )
        await asyncio.sleep(0.2)  # past it while the bids wait (a sleep never ends early)
        result = await close_in(holder, drop)
        assert result.closed and result.status == "NO_WINNER"
        await holder.commit()
    responses = await asyncio.gather(*tasks)
    print(f"\nB13a: the bids answered {(time.time() - sent) * 1000:.0f} ms after they were sent")  # noqa: T201
    assert [r.json()["code"] for r in responses] == ["NOT_LIVE"] * len(bidders)
    after = await snapshot_counts(rig.engine, without=("attempts", "drops"))
    changed = {"outbox": before["outbox"] + 2, "audit": before["audit"] + 1}  # B07: the close's events, audit
    assert after == {k: v for k, v in before.items() if k != "drops"} | changed  # nothing charged, no bid


async def test_bid_commits_first_closer_reschedules(rig: ApiRig, side: AsyncEngine) -> None:
    drop = await live_drop(rig.engine, deadline_in=timedelta(milliseconds=500))
    (a,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1)
    resp = await post_bid(rig.client, a, drop, 1)
    assert resp.status_code == 201
    await asyncio.sleep(0.6)  # past the old deadline
    result = await close_due(side, drop)
    assert not result.closed and result.status == "LIVE"
    assert result.deadline_at is not None
    assert result.deadline_at.isoformat().replace("+00:00", "Z")[:23] == resp.json()["deadlineAt"][:23]

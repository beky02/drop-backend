"""B20a: the live join's races (ADR-019, O31; plan D1): the join against the close at 0:00, the join's lock
mode against the bids, a join burst with bids, and a busy wallet or user row while the join holds the drop.

No wall-clock race: 0:00 is reached by moving `deadline_at` into the past under a held drop lock (the clock
decides on the database either way), and every wait is a sleep-paced poll of `pg_locks`, never a time bound.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.modules.invariants.interface import check_all
from app.modules.lifecycle.interface import close_in
from app.modules.registrations import service as reg_service
from app.shared.db import LOCK_TIMEOUT_SQLSTATE, create_engine, snapshot, sqlstate_of
from app.shared.errors import ProblemError
from app.shared.idempotency import request_hash
from tests._api import ApiRig, start_api
from tests._bidders import Bidder, live_drop, make_bidders, post_bid, snapshot_counts
from tests._db import DbUrls
from tests._keys import KeySet

pytestmark = [pytest.mark.slow, pytest.mark.usefixtures("paid_flags_on")]
FEE = 1000
_DEADLINE_PASSED = (
    "UPDATE drops SET deadline_at = date_trunc('milliseconds', clock_timestamp()) - interval '1 minute' "
    "WHERE id = :d"
)


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet) -> AsyncIterator[ApiRig]:
    engine = create_engine(clean_db.app, pool_size=60, max_overflow=0)
    api, lifespan = await start_api(
        engine, telebirr_keys, clean_db, rate_limit_bid_interval_ms=1, rate_limit_bid_user_count=10_000
    )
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
    engine = create_engine(clean_db.app, pool_size=4, max_overflow=0)
    yield engine
    await engine.dispose()


async def _users(rig: ApiRig, n: int, drop: uuid.UUID | None = None, **kwargs: Any) -> list[Bidder]:
    return await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, n, **kwargs)


async def _join(rig: ApiRig, user: Bidder, drop: uuid.UUID) -> httpx.Response:
    return await rig.client.post(f"/v1/drops/{drop}/registrations", headers=user.headers())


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
    raise AssertionError(f"only {waiting} requests were waiting on a row lock, expected {n}")


async def _footprint(engine: AsyncEngine, drop: uuid.UUID) -> tuple[int, int]:
    """(registrations of the drop, entry fees booked)."""
    async with snapshot(engine) as conn:
        regs = await conn.execute(text("SELECT count(*) FROM registrations WHERE drop_id = :d"), {"d": drop})
        fees = await conn.execute(text("SELECT count(*) FROM ledger_entries WHERE type = 'ENTRY_FEE_DEBIT'"))
        return int(regs.scalar_one()), int(fees.scalar_one())


# ------------------------------------------------------------------ criterion 4: the join against the close
@pytest.mark.parametrize("closed", [True, False], ids=["lost_to_the_close", "met_0_00_before_the_close"])
async def test_join_waiting_behind_the_close_is_join_closed(
    rig: ApiRig, side: AsyncEngine, closed: bool
) -> None:
    """The join peeked while the clock still ran (so it asked `FOR UPDATE`) and queued behind the close. Once
    it holds the row it decides again: the drop is over (the close committed), or LIVE with 0:00 passed (the
    closer not run yet): JOIN_CLOSED either way, nothing charged (O31)."""
    drop = await live_drop(rig.engine, entry_fee_santim=FEE)
    (user,) = await _users(rig, 1, balance_santim=5000)
    async with side.connect() as closer:
        await closer.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
        task = asyncio.create_task(_join(rig, user, drop))
        await _wait_for_lock_waiters(side, 1)
        await closer.execute(text(_DEADLINE_PASSED), {"d": drop})
        if closed:
            outcome = await close_in(closer, drop)
            assert outcome.closed, outcome
        await closer.commit()
        resp = await task
    assert (resp.status_code, resp.json()["code"]) == (409, "JOIN_CLOSED"), resp.text
    assert await _footprint(rig.engine, drop) == (0, 0)


async def test_joins_racing_the_close_register_before_it_or_are_refused(
    rig: ApiRig, side: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    """30 joins at once against a close that takes the drop among them. Each join commits before the close
    (registered no later than the close's clock) or is JOIN_CLOSED with nothing charged; nothing waits out a
    lock timeout (no 503), and the invariants hold."""
    drop = await live_drop(rig.engine, entry_fee_santim=FEE)
    users = await _users(rig, 30, balance_santim=5000)

    async def close() -> datetime:
        async with side.begin() as conn:
            await conn.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
            at: datetime = (await conn.execute(text("SELECT clock_timestamp()"))).scalar_one()
            await conn.execute(text(_DEADLINE_PASSED), {"d": drop})
            assert (await close_in(conn, drop)).closed
            return at

    tasks = []
    closing: asyncio.Task[datetime] | None = None
    for i, user in enumerate(users):
        tasks.append(asyncio.create_task(_join(rig, user, drop)))
        if i == 10:
            closing = asyncio.create_task(close())
        await asyncio.sleep(0.002)
    assert closing is not None
    results = await asyncio.gather(*tasks)
    closed_at_clock = await closing
    codes = [r.status_code if r.status_code == 201 else r.json()["code"] for r in results]
    assert set(codes) <= {201, "JOIN_CLOSED"}, codes
    joined = codes.count(201)
    async with snapshot(rig.engine) as conn:
        regs = (
            await conn.execute(
                text("SELECT registered_at FROM registrations WHERE drop_id = :d"), {"d": drop}
            )
        ).all()
    assert await _footprint(rig.engine, drop) == (joined, joined)
    assert all(r <= closed_at_clock for (r,) in regs)  # every join that landed did before the close
    async with snapshot(readonly_engine) as conn:
        assert await check_all(conn) == []


# ------------------------------------------------------------------ criterion 5: the join against the bids
async def _join_paused_after_its_lock(
    rig: ApiRig, monkeypatch: pytest.MonkeyPatch, user: Bidder, drop: uuid.UUID
) -> tuple[asyncio.Task[httpx.Response], asyncio.Event, asyncio.Event]:
    """A join paused inside `assert_can_play`, after its drop lock and its clock, before the INSERT."""
    from app.modules.limits.interface import assert_can_play as real

    reached, gate = asyncio.Event(), asyncio.Event()

    async def paused(conn: AsyncConnection, user_id: uuid.UUID, now: datetime) -> None:
        reached.set()
        await gate.wait()
        await real(conn, user_id, now)

    monkeypatch.setattr(reg_service, "assert_can_play", paused)
    task = asyncio.create_task(_join(rig, user, drop))
    for _ in range(300):
        if reached.is_set():
            break
        await asyncio.sleep(0.01)
    assert reached.is_set(), "the join never reached its play check"
    return task, reached, gate


async def _share_nowait(side: AsyncEngine, drop: uuid.UUID) -> bool:
    """True if a `FOR SHARE NOWAIT` on the drop is granted now (the join holds it shared, or not at all)."""
    async with side.connect() as probe:
        try:
            await probe.execute(text("SELECT 1 FROM drops WHERE id = :d FOR SHARE NOWAIT"), {"d": drop})
        except DBAPIError as exc:
            assert sqlstate_of(exc) == LOCK_TIMEOUT_SQLSTATE, exc
            return False
        finally:
            await probe.rollback()
    return True


async def test_live_join_holds_the_drop_exclusively(
    rig: ApiRig, side: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D1: a live join holds the drop `FOR UPDATE`, so it queues with the bids and the close in turn and no
    share lock can be granted beside it (the starvation of the B26a review needs share lockers)."""
    drop = await live_drop(rig.engine, entry_fee_santim=FEE)
    (user,) = await _users(rig, 1, balance_santim=5000)
    task, _, gate = await _join_paused_after_its_lock(rig, monkeypatch, user, drop)
    try:
        assert await _share_nowait(side, drop) is False
    finally:
        gate.set()
    assert (await task).status_code == 201


async def test_pre_start_join_shares_the_drop(
    rig: ApiRig, side: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D1: before the start time joins keep `FOR SHARE` (B05): many share the row at once."""
    drop = await rig.scheduled_drop(entry_fee_santim=FEE)
    (user,) = await _users(rig, 1, balance_santim=5000)
    task, _, gate = await _join_paused_after_its_lock(rig, monkeypatch, user, drop)
    try:
        assert await _share_nowait(side, drop) is True
    finally:
        gate.set()
    assert (await task).status_code == 201


async def test_join_burst_with_bids_every_request_decided(rig: ApiRig, readonly_engine: AsyncEngine) -> None:
    """40 late joins and 10 bids at once on one live drop: every join lands, every bid is decided (none waits
    out its 2 s lock timeout behind the joins), and the invariants hold."""
    drop = await live_drop(rig.engine, entry_fee_santim=FEE)
    bidders = await _users(rig, 10, drop, entry_fee_santim=FEE)
    joiners = await _users(rig, 40, balance_santim=5000, prefix="Late")
    requests = [_join(rig, u, drop) for u in joiners[:20]]
    requests += [post_bid(rig.client, b, drop, 1) for b in bidders]
    requests += [_join(rig, u, drop) for u in joiners[20:]]
    results = await asyncio.gather(*requests)
    codes = [r.status_code for r in results]
    assert codes == [201] * 50, [r.text for r in results if r.status_code != 201]
    assert await _footprint(rig.engine, drop) == (50, 50)
    async with snapshot(readonly_engine) as conn:
        assert await check_all(conn) == []


# ------------------------------------------------------------------ criterion 6: never wait while holding it
def _hash(drop: uuid.UUID) -> bytes:
    return request_hash("POST", f"/drops/{drop}/registrations", None)


async def _drop_free(side: AsyncEngine, drop: uuid.UUID) -> bool:
    """True if nobody holds the drop row: a `FOR UPDATE NOWAIT` is granted."""
    async with side.connect() as probe:
        try:
            await probe.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE NOWAIT"), {"d": drop})
        except DBAPIError:
            return False
        finally:
            await probe.rollback()
    return True


_HOLD = {  # another spend of the user in flight; a rename of the user (B16e) in flight
    "wallets": "SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE",
    "users": "SELECT 1 FROM users WHERE id = :u FOR UPDATE",
}


@pytest.mark.parametrize("held", ["wallets", "users"])
async def test_live_join_busy_retries_then_503_nothing_written(
    rig: ApiRig, side: AsyncEngine, held: str
) -> None:
    """The user's wallet (another spend in flight) or the user's row (a rename's `FOR UPDATE`) is held: the
    live join never waits for it while it holds the drop. Each try rolls back (the drop is free before each
    pause), two retries, then 503 + Retry-After, nothing charged or stored."""
    drop = await live_drop(rig.engine, entry_fee_santim=FEE)
    (user,) = await _users(rig, 1, balance_santim=5000)
    free_at_retry: list[bool] = []

    async def may_retry() -> bool:
        free_at_retry.append(await _drop_free(side, drop))
        return True

    before = await snapshot_counts(rig.engine)
    async with side.connect() as holder:
        await holder.execute(text(_HOLD[held]), {"u": user.user_id})
        with pytest.raises(ProblemError) as busy:
            await reg_service.join(
                rig.engine, user.user_id, drop, str(uuid.uuid4()), _hash(drop), may_retry=may_retry
            )
        await holder.rollback()
    assert (busy.value.status, busy.value.retry_after) == (503, 1)
    assert free_at_retry == [True, True]  # two retries, and the drop was let go before each
    assert await snapshot_counts(rig.engine) == before


async def test_live_join_wallet_freed_between_tries_joins_once(rig: ApiRig, side: AsyncEngine) -> None:
    drop = await live_drop(rig.engine, entry_fee_santim=FEE)
    (user,) = await _users(rig, 1, balance_santim=5000)
    async with side.connect() as holder:
        await holder.execute(text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": user.user_id})

        async def may_retry() -> bool:
            await holder.rollback()  # the other spend commits: the next try finds the wallet free
            return True

        result = await reg_service.join(
            rig.engine, user.user_id, drop, str(uuid.uuid4()), _hash(drop), may_retry=may_retry
        )
    assert result.status_code == 201
    assert result.body["balanceAfterSantim"] == 4000
    assert await _footprint(rig.engine, drop) == (1, 1)


async def test_live_join_retry_limited_is_503_at_once(rig: ApiRig, side: AsyncEngine) -> None:
    """B09l's rule for a busy try: a refused `may_retry` (the per-user join limit) answers the 503 at once."""
    drop = await live_drop(rig.engine, entry_fee_santim=FEE)
    (user,) = await _users(rig, 1, balance_santim=5000)
    asked: list[int] = []

    async def may_retry() -> bool:
        asked.append(1)
        return False

    async with side.connect() as holder:
        await holder.execute(text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": user.user_id})
        with pytest.raises(ProblemError) as busy:
            await reg_service.join(
                rig.engine, user.user_id, drop, str(uuid.uuid4()), _hash(drop), may_retry=may_retry
            )
        await holder.rollback()
    assert busy.value.status == 503
    assert asked == [1]
    assert await _footprint(rig.engine, drop) == (0, 0)


async def test_pre_start_join_still_waits_for_a_renaming_user(rig: ApiRig, side: AsyncEngine) -> None:
    """Before the start time the join's INSERT still waits for the user's row (B16e: a rename holds no drop a
    join needs), so the two take turns and both succeed, as before B20a."""
    drop = await rig.scheduled_drop(entry_fee_santim=FEE)
    (user,) = await _users(rig, 1, balance_santim=5000)
    async with side.connect() as renamer:
        await renamer.execute(text("SELECT 1 FROM users WHERE id = :u FOR UPDATE"), {"u": user.user_id})
        task = asyncio.create_task(_join(rig, user, drop))
        await _wait_for_lock_waiters(side, 1)
        await renamer.rollback()
        resp = await task
    assert resp.status_code == 201, resp.text

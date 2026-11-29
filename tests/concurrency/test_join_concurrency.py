"""B05 join under concurrency (criteria 3 and 4; B04 decision 4).

Races are forced where it matters: a "holder" connection takes the lock the race is about, the requests are
seen waiting in `pg_locks`, then the holder lets go. The API gets its own pool (30), and the holder and the
probe use another engine, so a held lock can never starve the pool the requests need.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from structlog.testing import capture_logs

from app.modules.invariants.interface import check_all
from app.modules.lifecycle.interface import start_drop
from app.modules.registrations import repo as registrations_repo
from app.modules.registrations.service import entry_key
from app.shared.db import create_engine, snapshot
from app.shared.idempotency import IDEMPOTENCY_LOCK_NS, KEY_IN_PROGRESS
from tests._api import ApiRig, start_api
from tests._db import DbUrls
from tests._drops import move_status
from tests._keys import KeySet
from tools.admin_token import DEV_ADMIN_ID

pytestmark = [pytest.mark.slow, pytest.mark.usefixtures("paid_flags_on")]
FEE = 1000
# B13a H2: a paid join waits at most 50 ms for its wallet (a `statement_timeout`, B09c). Under a loaded
# `make verify` one of 100 concurrent joins can run out of it with no other writer at all, and answers 503 +
# `Retry-After: 1` with nothing stored. A client tries again with the same key, as the contract says.
JOIN_TRIES = 3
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


async def _join_as_a_client(
    api: ApiRig,
    session: dict[str, Any],
    drop: uuid.UUID,
    busy: list[str],
    *,
    alone: bool = True,
    on_busy: Callable[[], None] | None = None,
) -> Any:
    """The join as a client following the contract sends it: a 503 is sent again after its `Retry-After`,
    with the same key. B13a (review M-c): first, nothing of the 503'd request may be left. `alone`: it is the
    user's only join, so no registration and no entry fee either."""
    key = uuid.uuid4()
    for _ in range(JOIN_TRIES):
        resp = await _join(api, session, drop, key)
        if resp.status_code != 503:
            return resp
        assert (resp.json()["code"], resp.headers["retry-after"]) == ("INTERNAL", "1"), resp.text
        await _left_nothing(api, session, drop, key, alone=alone)
        busy.append(resp.text)
        if on_busy is not None:
            on_busy()
        await asyncio.sleep(int(resp.headers["retry-after"]))
    return resp


async def _left_nothing(
    api: ApiRig, session: dict[str, Any], drop: uuid.UUID, key: uuid.UUID, *, alone: bool
) -> None:
    user = await api.user_id(session)
    keys = "SELECT count(*) FROM idempotency_keys WHERE user_id = :u AND key = :k"
    assert await _count(api.engine, keys, u=user, k=str(key)) == 0, "a 503'd join left its key"
    if alone:
        regs = "SELECT count(*) FROM registrations WHERE drop_id = :d AND user_id = :u"
        fees = "SELECT count(*) FROM ledger_entries WHERE user_id = :u AND idempotency_key = :k"
        left = (
            await _count(api.engine, regs, d=drop, u=user),
            await _count(api.engine, fees, u=user, k=entry_key(drop)),
        )
        assert left == (0, 0), "a 503'd join left its registration or its fee"


async def _wait_for_lock_waiters(side: AsyncEngine, n: int) -> None:
    waiting = 0
    for _ in range(200):
        async with side.connect() as probe:
            waiting = (
                await probe.execute(
                    text(
                        "SELECT count(*) FROM pg_locks WHERE NOT granted "
                        "AND locktype IN ('tuple', 'transactionid', 'relation', 'advisory')"
                    )
                )
            ).scalar_one()
        if waiting >= n:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"only {waiting} requests were waiting on the lock, expected {n}")


async def _hold_key(conn: AsyncConnection, scope: str, owner: uuid.UUID, key: uuid.UUID) -> None:
    """Take the same advisory lock `app.shared.idempotency.lock_key` takes, so retries queue behind it."""
    await conn.execute(
        text("SELECT pg_advisory_xact_lock(:ns, hashtext(:k))"),
        {"ns": IDEMPOTENCY_LOCK_NS, "k": f"{scope}:{owner}:{str(key).lower()}"},
    )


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
    """Two requests with one key, the first held on the registration insert. B09l (the gate comes first): the
    second answers 503 at once instead of queuing on the key lock; sent again after its `Retry-After`, it
    replays the first one's 201. One debit."""
    (session,) = await _sessions(rig, 1)
    user = await rig.user_id(session)
    drop = await rig.scheduled_drop(entry_fee_santim=FEE)
    key = uuid.uuid4()
    async with side.connect() as holder:
        await holder.execute(
            text("INSERT INTO registrations (drop_id, user_id) VALUES (:d, :u)"), {"d": drop, "u": user}
        )
        first_task = asyncio.create_task(_join(rig, session, drop, key))
        await _wait_for_lock_waiters(side, 1)  # the first one waits on the insert, holding the gate
        second = await _join(rig, session, drop, key)
        await holder.rollback()
        first = await first_task
    assert (second.status_code, second.json()["code"]) == (503, "INTERNAL"), second.text
    assert second.headers["retry-after"] == "1"
    assert "another join" in second.json()["detail"]
    assert first.status_code == 201, first.text
    await asyncio.sleep(int(second.headers["retry-after"]))
    again = await _join(rig, session, drop, key)
    assert again.status_code == 201, again.text
    assert again.json() == first.json()  # the stored answer
    debits = await _count(
        rig.engine,
        "SELECT count(*) FROM ledger_entries WHERE user_id = :u AND type = 'ENTRY_FEE_DEBIT'",
        u=user,
    )
    assert debits == 1


async def test_same_key_retries_when_already_registered_both_replay(rig: ApiRig, side: AsyncEngine) -> None:
    """Concurrency review M1: the user is already registered and two retries with one key arrive together.
    Never 200 + 422. Forced: the key lock is held, so the first waits on it holding the gate (B09l), and the
    second answers 503 at once. Sent again after its `Retry-After`, it replays the first one's 200."""
    (session,) = await _sessions(rig, 1)
    user = await rig.user_id(session)
    drop = await rig.scheduled_drop(entry_fee_santim=FEE)
    assert (await _join(rig, session, drop)).status_code == 201
    key = uuid.uuid4()
    async with side.begin() as holder:
        await _hold_key(holder, "user", user, key)
        first_task = asyncio.create_task(_join(rig, session, drop, key))
        await _wait_for_lock_waiters(side, 1)
        second = await _join(rig, session, drop, key)
    first = await first_task
    assert (second.status_code, second.json()["code"]) == (503, "INTERNAL"), second.text
    assert first.status_code == 200, first.text
    await asyncio.sleep(int(second.headers["retry-after"]))
    again = await _join(rig, session, drop, key)
    assert again.status_code == 200, again.text
    assert again.json() == first.json()


async def test_same_key_leave_retries_both_204(rig: ApiRig, side: AsyncEngine) -> None:
    (session,) = await _sessions(rig, 1)
    user = await rig.user_id(session)
    drop = await rig.scheduled_drop(entry_fee_santim=0)
    assert (await _join(rig, session, drop)).status_code == 201
    key = uuid.uuid4()
    async with side.begin() as holder:
        await _hold_key(holder, "user", user, key)
        tasks = [
            asyncio.create_task(
                rig.client.delete(f"/v1/drops/{drop}/registrations", headers=rig.write_headers(session, key))
            )
            for _ in range(2)
        ]
        await _wait_for_lock_waiters(side, 2)
    results = await asyncio.gather(*tasks)
    assert [r.status_code for r in results] == [204, 204], [r.text for r in results]
    events = await _count(rig.engine, "SELECT count(*) FROM outbox WHERE topic = :t", t=f"drop.{drop}")
    assert events == 2  # the join and one leave


async def test_many_keys_one_user_one_registration(rig: ApiRig) -> None:
    """Ten keys of one user at once. B09l (D1 = A): while one of them runs, the others answer 503 at once with
    nothing stored, or 200 once it has committed. Each 503'd key is then sent again after its `Retry-After`,
    one at a time, as a client would: 200. One registration, one fee."""
    (session,) = await _sessions(rig, 1)
    user = await rig.user_id(session)
    drop = await rig.scheduled_drop(entry_fee_santim=FEE)
    keys = [uuid.uuid4() for _ in range(10)]
    first = await asyncio.gather(*(_join(rig, session, drop, key) for key in keys))
    again: list[uuid.UUID] = []
    for key, resp in zip(keys, first, strict=True):
        if resp.status_code == 503:
            assert (resp.json()["code"], resp.headers["retry-after"]) == ("INTERNAL", "1"), resp.text
            await _left_nothing(rig, session, drop, key, alone=False)
            again.append(key)
    print(f"\nB09l: {len(again)} of 10 keys answered 503 at once")  # noqa: T201
    results = [r for r in first if r.status_code != 503]
    for key in again:  # one at a time, each up to JOIN_TRIES after its Retry-After (B13a M-d: under load the
        resp = first[keys.index(key)]  # first one's own 50 ms wallet wait can run out too)
        for _ in range(JOIN_TRIES):
            if resp.status_code != 503:
                break
            await asyncio.sleep(int(resp.headers["retry-after"]))
            resp = await _join(rig, session, drop, key)
            if resp.status_code == 503:
                assert (resp.json()["code"], resp.headers["retry-after"]) == ("INTERNAL", "1"), resp.text
                await _left_nothing(rig, session, drop, key, alone=False)
        results.append(resp)
    assert sorted(r.status_code for r in results) == [200] * 9 + [201], [r.text for r in results]
    assert await _count(rig.engine, "SELECT count(*) FROM registrations WHERE user_id = :u", u=user) == 1
    assert await _count(rig.engine, "SELECT balance_santim FROM wallets WHERE user_id = :u", u=user) == 4000
    debits = await _count(
        rig.engine,
        "SELECT count(*) FROM ledger_entries WHERE user_id = :u AND type = 'ENTRY_FEE_DEBIT'",
        u=user,
    )
    counters = await _count(
        rig.engine, "SELECT sum(spent_santim) FROM spend_counters WHERE user_id = :u", u=user
    )
    assert (debits, counters) == (1, 2 * FEE)  # one debit; the day and the month counter each charged once


async def test_second_join_of_a_user_to_a_drop_is_503_at_once(rig: ApiRig, side: AsyncEngine) -> None:
    """B09l (D1 = A): while one join of a user to a drop runs (here the test holds its gate and its key lock),
    another join of that user to that drop, with the same key or another, answers 503 + `Retry-After` at once.
    It never waits for the key lock or for the drop, which the test also holds `FOR UPDATE`, as the engine's
    start would. Another user, or another drop, is unaffected."""
    first, other = await _sessions(rig, 2)
    user = await rig.user_id(first)
    drop = await rig.scheduled_drop(entry_fee_santim=FEE)
    second_drop = await rig.scheduled_drop(entry_fee_santim=FEE)
    key = uuid.uuid4()
    async with side.connect() as gate:
        await gate.begin()
        assert await registrations_repo.try_lock_join(gate, drop, user)
        await _hold_key(gate, "user", user, key)  # as the running join does: the gate, then its key
        async with side.connect() as start:
            await start.begin()
            await start.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
            with capture_logs() as logs:
                resp = await _join(rig, first, drop, key)  # the same key
                other_key = await _join(rig, first, drop)
            await start.rollback()
        for answer in (resp, other_key):
            assert (answer.status_code, answer.json()["code"]) == (503, "INTERNAL"), answer.text
            assert answer.headers["retry-after"] == "1"
            assert "another join" in answer.json()["detail"]
        assert [e for e in logs if e.get("event") == "db_busy"] == []  # not a lock wait's 503
        await _left_nothing(rig, first, drop, key, alone=True)
        assert (await _join(rig, other, drop)).status_code == 201  # another user, the same drop
        assert (await _join(rig, first, second_drop)).status_code == 201  # the same user, another drop
        assert (await _join(rig, first, drop, key)).status_code == 503  # the gate is still held
        await gate.rollback()
    assert (await _join(rig, first, drop, key)).status_code == 201  # nothing was stored: judged again


async def test_many_users_join_paid_drop(rig: ApiRig, readonly_engine: AsyncEngine) -> None:
    sessions = await _sessions(rig, 100)
    drop = await rig.scheduled_drop(entry_fee_santim=FEE)
    held = await rig.user_id(sessions[0])
    busy: list[str] = []
    locked, released = asyncio.Event(), asyncio.Event()

    async def hold_a_wallet() -> None:
        """B13a (review M-c): a wallet held until a join has answered 503, so the retry runs every time."""
        async with rig.engine.begin() as conn:
            await conn.execute(text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": held})
            locked.set()
            await asyncio.wait_for(released.wait(), timeout=30)

    holder = asyncio.create_task(hold_a_wallet())
    await locked.wait()
    with capture_logs() as logs:
        results = await asyncio.gather(
            *(_join_as_a_client(rig, s, drop, busy, on_busy=released.set) for s in sessions)
        )
    await holder
    print(f"\nB13a H2: {len(busy)} busy-wallet 503s, each tried again")  # noqa: T201
    assert busy, "the held wallet never made a join answer 503"
    # a 503 from a lock wait (the 2 s lock_timeout, logged as db_busy) would mean something held the drop
    assert [e for e in logs if e.get("event") == "db_busy"] == []
    failed = [r.text for r in results if r.status_code != 201]
    assert not failed, failed[:3]
    assert {r.json()["balanceAfterSantim"] for r in results} == {4000}
    assert await _count(rig.engine, "SELECT count(*) FROM registrations WHERE drop_id = :d", d=drop) == 100
    debits = await _count(rig.engine, "SELECT count(*) FROM ledger_entries WHERE type = 'ENTRY_FEE_DEBIT'")
    assert debits == 100
    counter_rows = await _count(
        rig.engine, "SELECT count(*) FROM spend_counters WHERE spent_santim = :f", f=FEE
    )
    counted = await _count(rig.engine, "SELECT sum(spent_santim) FROM spend_counters")
    assert (counter_rows, counted) == (200, 200 * FEE)  # a day and a month row per user, each charged once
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
    """B07's real start (`lifecycle.start_drop`: under the drop's FOR UPDATE, LIVE + started_at + the first
    deadline + the genesis hash), in the caller's transaction, which may already hold the row. These tests are
    about the lock, not the schedule: the funding gate is marked as passed and a `start_at` still ahead is
    brought to now, so the start is due."""
    await conn.execute(
        text(
            "UPDATE drops SET start_at = least(start_at, date_trunc('milliseconds', clock_timestamp())), "
            "funding_checked_at = coalesce(funding_checked_at, date_trunc('milliseconds', "
            "clock_timestamp())) "
            "WHERE id = :d"
        ),
        {"d": drop},
    )
    outcome = await start_drop(conn, drop)
    assert outcome.detail == "STARTED", outcome
    started: datetime = (
        await conn.execute(text("SELECT started_at FROM drops WHERE id = :d"), {"d": drop})
    ).scalar_one()
    return started


async def test_join_waits_for_the_start_then_joins_live(rig: ApiRig, side: AsyncEngine) -> None:
    """B20a: a join that peeked before the start time (so it asks `FOR SHARE`) and got its lock only after the
    engine's start committed sees the drop LIVE before its deadline: it joins as a live join (the share lock
    still conflicts with every bid's and the close's `FOR UPDATE`), registered after the start."""
    (session,) = await _sessions(rig, 1)
    user = await rig.user_id(session)
    drop = await rig.scheduled_drop(entry_fee_santim=FEE)
    async with side.connect() as engine_conn:
        await engine_conn.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
        task = asyncio.create_task(_join(rig, session, drop))
        await _wait_for_lock_waiters(side, 1)
        started_at = await _engine_start(engine_conn, drop)
        await engine_conn.commit()
        resp = await task
    assert resp.status_code == 201, resp.text
    registered = "SELECT registered_at FROM registrations WHERE drop_id = :d AND user_id = :u"
    async with snapshot(rig.engine) as conn:
        registered_at = (await conn.execute(text(registered), {"d": drop, "u": user})).scalar_one()
    assert registered_at >= started_at
    assert await _count(rig.engine, "SELECT balance_santim FROM wallets WHERE user_id = :u", u=user) == 4000


async def test_start_rolled_back_past_start_at_the_join_still_joins(rig: ApiRig, side: AsyncEngine) -> None:
    """B20a: `start_at` has passed and the engine's start holds the drop, then rolls back: the drop stays
    SCHEDULED, and a join that queued behind it (`FOR UPDATE`, from the start time on) still joins. Before
    B20a it was JOIN_CLOSED: joining closed at the start."""
    (session,) = await _sessions(rig, 1)
    drop = await rig.scheduled_drop(entry_fee_santim=FEE)
    async with side.begin() as conn:
        await conn.execute(
            text(
                "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) "
                "- interval '1 minute' WHERE id = :d"
            ),
            {"d": drop},
        )
    async with side.connect() as engine_conn:
        await engine_conn.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
        task = asyncio.create_task(_join(rig, session, drop))
        await _wait_for_lock_waiters(side, 1)
        await engine_conn.rollback()  # the drop stays SCHEDULED
        resp = await task
    assert resp.status_code == 201, resp.text


async def test_join_between_check_and_insert_holds_off_the_start(
    rig: ApiRig, side: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The window FOR SHARE exists for (concurrency review M2): a join has passed its time check but not yet
    inserted when the engine starts the drop. The insert's foreign-key check alone would not stop the engine
    then. With FOR SHARE the engine waits, and once it holds the row it sees the registration. Deterministic:
    the join is paused inside `assert_can_play`, right between the check and the insert."""
    from app.modules.limits.interface import assert_can_play as real
    from app.modules.registrations import service as reg_service

    (session,) = await _sessions(rig, 1)
    drop = await rig.scheduled_drop(entry_fee_santim=FEE)
    reached, gate = asyncio.Event(), asyncio.Event()

    async def paused(conn: AsyncConnection, user_id: uuid.UUID, now: datetime) -> None:
        reached.set()
        await gate.wait()
        await real(conn, user_id, now)

    monkeypatch.setattr(reg_service, "assert_can_play", paused)
    join_task = asyncio.create_task(_join(rig, session, drop))
    await asyncio.wait_for(reached.wait(), timeout=2)

    async def engine_start() -> tuple[datetime, int]:
        async with side.begin() as engine_conn:
            await engine_conn.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
            seen = await engine_conn.execute(
                text("SELECT count(*) FROM registrations WHERE drop_id = :d"), {"d": drop}
            )
            seen_count = int(seen.scalar_one())
            return await _engine_start(engine_conn, drop), seen_count

    engine_task = asyncio.create_task(engine_start())
    try:
        await _wait_for_lock_waiters(side, 1)  # the engine is queued behind the paused join's share lock
    finally:
        gate.set()  # always let the join finish, so a failure here can't hang the teardown
    resp = await join_task
    _, seen_by_engine = await engine_task
    assert resp.status_code == 201, resp.text
    assert seen_by_engine == 1


async def test_joins_racing_the_start_land_before_it_or_live(rig: ApiRig, side: AsyncEngine) -> None:
    """A stream of 50 joins (one every 10 ms) across the real `start_at`, with the engine starting the drop at
    `start_at` like B07 does. B20a: joining stays open, so every join lands, either before the start (the
    engine, once it holds the row, sees exactly those) or after it as a live join; and the stream doesn't
    starve the engine's `FOR UPDATE`, because the joins from the start time on take `FOR UPDATE` too and queue
    in turn (before B20a the unlocked pre-check turned them away)."""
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

    async def engine_start() -> tuple[datetime, int]:
        async with side.connect() as clock:
            for _ in range(200):  # the engine's scheduler: wake at start_at (DB clock)
                if (await clock.execute(text("SELECT clock_timestamp()"))).scalar_one() >= start_at:
                    break
                await asyncio.sleep(0.005)
        async with side.begin() as engine_conn:
            await engine_conn.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
            # concurrency review M2: what the engine sees once it holds the row is the final set of joins
            seen = await engine_conn.execute(
                text("SELECT count(*) FROM registrations WHERE drop_id = :d"), {"d": drop}
            )
            seen_count = int(seen.scalar_one())
            return await _engine_start(engine_conn, drop), seen_count

    start_task = asyncio.create_task(engine_start())
    tasks: list[asyncio.Task[Any]] = []
    busy: list[str] = []  # B13a (review M-d): a busy wallet's 503 under load is sent again, as in H2
    for s in sessions:
        tasks.append(asyncio.create_task(_join_as_a_client(rig, s, drop, busy)))
        await asyncio.sleep(0.01)
    started_at, seen_by_engine = await start_task
    results = await asyncio.gather(*tasks)
    print(f"\nB13a: the start {(started_at - start_at).total_seconds() * 1000:.0f} ms after start_at")  # noqa: T201
    assert started_at - start_at < timedelta(milliseconds=500), "the start waited behind the join stream"
    codes = [r.status_code if r.status_code == 201 else r.json()["code"] for r in results]
    assert codes == [201] * 50, codes  # B20a: joining doesn't close at the start
    assert 0 < seen_by_engine < 50, f"no race: the engine saw {seen_by_engine} joins"
    async with snapshot(rig.engine) as conn:
        regs = (
            await conn.execute(
                text("SELECT registered_at FROM registrations WHERE drop_id = :d"), {"d": drop}
            )
        ).all()
        debits = (
            await conn.execute(text("SELECT count(*) FROM ledger_entries WHERE type = 'ENTRY_FEE_DEBIT'"))
        ).scalar_one()
    first_ms = (min(r for (r,) in regs) - (start_at - timedelta(milliseconds=250))).total_seconds() * 1000
    print(f"\nB13a: the first join registered {first_ms:.0f} ms into the 250 ms before start_at")  # noqa: T201
    assert len(regs) == debits == 50
    # the engine, once it held the row, saw exactly the joins registered before its start; the rest are live
    assert sum(1 for (r,) in regs if r < started_at) == seen_by_engine


@pytest.mark.parametrize("state", ["past_deadline", "paused"])
async def test_closed_joins_never_queue_on_the_drop_lock(rig: ApiRig, side: AsyncEngine, state: str) -> None:
    """B20a: a LIVE drop past its deadline (the closer not run yet) or a PAUSED one, with the drop row held (a
    bid or the close mid-flight). Join attempts are turned away by the unlocked pre-check at once: they never
    queue behind that `FOR UPDATE`, so a burst at 0:00 can't sit in front of the close (before B20a, the same
    at the start)."""
    sessions = await _sessions(rig, 20, fund=5000)
    drop = await rig.scheduled_drop(entry_fee_santim=FEE)
    async with side.begin() as conn:
        await move_status(conn, drop, "LIVE")
        await conn.execute(
            text(
                "UPDATE drops SET started_at = date_trunc('milliseconds', clock_timestamp()) "
                "- interval '10 minutes', deadline_at = date_trunc('milliseconds', clock_timestamp()) "
                "- interval '1 minute' WHERE id = :d"
            ),
            {"d": drop},
        )
        if state == "paused":
            await move_status(conn, drop, "PAUSED")
    async with side.connect() as holder:
        await holder.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
        # B13: no time bound. A join that queued behind the held lock would hit the 2 s lock_timeout and
        # answer 503, not JOIN_CLOSED, well inside the 5 s here: the outcome proves it.
        results = await asyncio.wait_for(
            asyncio.gather(*(_join(rig, s, drop) for s in sessions)), timeout=5.0
        )
        await holder.rollback()
    assert {r.json()["code"] for r in results} == {"JOIN_CLOSED"}  # all 20, while the row was held
    assert await _count(rig.engine, "SELECT count(*) FROM registrations WHERE drop_id = :d", d=drop) == 0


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
async def test_admin_create_same_key_concurrent(rig: ApiRig, side: AsyncEngine) -> None:
    """Five retries with one key while it is held (concurrency review L5). Since B21e (`lock_key_nowait`) none
    queues on the key: each answers 503 + `Retry-After` at once and creates nothing; once the holder lets go,
    one creates the drop and the next four replay it."""
    body, key = await rig.drop_body(), uuid.uuid4()

    async def create() -> Any:
        return await rig.client.post("/v1/admin/drops", json=body, headers=rig.admin_headers("OPS", key))

    async with side.begin() as holder:
        await _hold_key(holder, "admin", DEV_ADMIN_ID, key)
        held = await asyncio.gather(*(create() for _ in range(5)))
        assert [(r.status_code, r.json()["detail"]) for r in held] == [(503, KEY_IN_PROGRESS)] * 5
        assert all(r.headers["retry-after"] == "1" for r in held)
        assert await _count(rig.engine, "SELECT count(*) FROM drops") == 0
    results = [await create() for _ in range(5)]
    assert [r.status_code for r in results] == [201] * 5
    assert len({r.json()["id"] for r in results}) == 1
    assert await _count(rig.engine, "SELECT count(*) FROM drops") == 1

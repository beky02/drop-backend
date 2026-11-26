"""B15 (D1 = A): bids keep their order when the database clock steps back.

The step is a fake `clock_timestamp()`: a schema placed before `pg_catalog` in the test engine's
`search_path`. Postgres resolves the function when it prepares a statement, by the session's `search_path`, so
every statement the app prepares on that engine reads the fake (`test_fake_clock_shadows_clock_timestamp`
checks it, through SQLAlchemy's prepared-statement cache). Other engines, and every other test, see the real
clock.

`FakeClock.freeze(at)` makes the clock read exactly `at` until `freeze(None)`; `skew(ms)` makes it run `ms`
behind the real one; `fall()` makes every read 1 ms earlier than the one before. Freezing keeps the numbers
exact however slow the machine is.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.clock import Phase, elapsed_since_start_ms, new_deadline, phase_index, to_ms
from app.core.hashchain import iso_ms
from app.modules.bids.interface import BidTimings, add_observer, remove_observer
from app.modules.bids.service import BidCommand, place_bid
from app.shared.db import create_engine, db_now_ms, tx
from app.shared.idempotency import request_hash
from app.shared.outbox import drop_topic
from tests._bidders import live_drop, register
from tests._drops import DEFAULT_PHASES as DROP_PHASES
from tests._payments import PayRig

pytestmark = pytest.mark.slow  # a database test (B13d D3: tests/meta/test_slow_marks.py)

SCHEMA = "b15clock"
STEP = timedelta(milliseconds=300)
_SETUP = (
    f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE",
    f"CREATE SCHEMA {SCHEMA}",
    f"CREATE TABLE {SCHEMA}.fake (at timestamptz, skew_ms integer NOT NULL, falling boolean NOT NULL)",
    f"INSERT INTO {SCHEMA}.fake VALUES (NULL, 0, false)",
    f"CREATE SEQUENCE {SCHEMA}.tick",
    f"CREATE FUNCTION {SCHEMA}.clock_timestamp() RETURNS timestamptz LANGUAGE sql VOLATILE "
    "SET search_path = pg_catalog, pg_temp AS $$ "
    f"SELECT CASE WHEN f.falling THEN f.at - nextval('{SCHEMA}.tick') * interval '1 millisecond' "
    "ELSE coalesce(f.at, pg_catalog.clock_timestamp() - make_interval(secs => f.skew_ms / 1000.0)) END "
    f"FROM {SCHEMA}.fake f $$",
    f"GRANT USAGE ON SCHEMA {SCHEMA} TO drop_app",
    f"GRANT SELECT ON {SCHEMA}.fake TO drop_app",
    f"GRANT USAGE ON SEQUENCE {SCHEMA}.tick TO drop_app",
    f"GRANT EXECUTE ON FUNCTION {SCHEMA}.clock_timestamp() TO drop_app",
)


@dataclass
class FakeClock:
    admin: AsyncEngine
    engine: AsyncEngine  # the app role, the fake clock first on its search_path

    async def _set(self, at: datetime | None, skew_ms: int) -> None:
        async with self.admin.connect() as conn:
            await conn.execute(
                text(f"UPDATE {SCHEMA}.fake SET at = :at, skew_ms = :s, falling = false"),
                {"at": at, "s": skew_ms},
            )

    async def fall(self) -> None:
        async with self.admin.connect() as conn:
            await conn.execute(
                text(
                    f"UPDATE {SCHEMA}.fake SET at = pg_catalog.clock_timestamp(), skew_ms = 0, falling = true"
                )
            )

    async def freeze(self, at: datetime | None) -> None:
        await self._set(at, 0)

    async def skew(self, ms: int) -> None:
        await self._set(None, ms)


@pytest.fixture
async def clock(pay: PayRig) -> AsyncIterator[FakeClock]:
    admin = create_async_engine(pay.urls.admin, isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        for sql in _SETUP:
            await conn.execute(text(sql))
    engine = create_engine(
        pay.urls.app,
        pool_size=5,
        max_overflow=0,
        server_settings={"search_path": f"{SCHEMA}, pg_catalog, public"},
    )
    try:
        yield FakeClock(admin, engine)
    finally:
        await engine.dispose()
        async with admin.connect() as conn:
            await conn.execute(text(f"DROP SCHEMA {SCHEMA} CASCADE"))
        await admin.dispose()


def _cmd(user: uuid.UUID, drop: uuid.UUID, n: int) -> BidCommand:
    body = {"expectedBidNumber": n, "useFreeToken": False}
    return BidCommand(
        user_id=user,
        drop_id=drop,
        key=str(uuid.uuid4()),
        expected_bid_number=n,
        use_free_token=False,
        request_hash=request_hash("POST", f"/drops/{drop}/bids", body),
    )


async def _bid(engine: AsyncEngine, user: uuid.UUID, drop: uuid.UUID, n: int) -> dict[str, Any]:
    response = await place_bid(engine, _cmd(user, drop, n), may_retry=None)
    assert response.status_code == 201, response.body
    return dict(response.body)


async def _drop_with_bidders(
    pay: PayRig, n: int, *, started_ago: timedelta
) -> tuple[uuid.UUID, list[uuid.UUID]]:
    users = [(await pay.user(i))[1] for i in range(n)]
    drop = uuid.UUID(str(await live_drop(pay.engine, started_ago=started_ago)))
    async with tx(pay.engine) as conn:
        now = await db_now_ms(conn)
        for user in users:
            await register(conn, drop, user, 0, now)
    for user in users:
        await pay.fund(user, 50_000)
    return drop, users


@dataclass(frozen=True)
class StepRun:
    drop: uuid.UUID
    start_deadline: datetime  # the deadline before bid 1
    bodies: list[dict[str, Any]]  # the five 201 bodies
    bids: list[Any]  # the five `bids` rows, by seq


async def _step_back_run(pay: PayRig, clock: FakeClock) -> StepRun:
    """Bid 1 on the real clock. The clock steps back 300 ms and stays there for bids 2–4 (three bidders in
    turn). Then it is right again for bid 5."""
    drop, (a, b, c) = await _drop_with_bidders(pay, 3, started_ago=timedelta(minutes=1))
    start_deadline = (await pay.one("SELECT deadline_at FROM drops WHERE id = :d", d=drop)).deadline_at
    bodies = [await _bid(clock.engine, a, drop, 1)]
    first = await pay.one("SELECT accepted_at FROM bids WHERE drop_id = :d AND seq = 1", d=drop)
    await clock.freeze(first.accepted_at - STEP)
    bodies += [await _bid(clock.engine, b, drop, 1), await _bid(clock.engine, c, drop, 1)]
    bodies.append(await _bid(clock.engine, a, drop, 2))
    await clock.freeze(None)
    bodies.append(await _bid(clock.engine, b, drop, 2))
    bids = await pay.rows(
        "SELECT seq, accepted_at, deadline_after FROM bids WHERE drop_id = :d ORDER BY seq", d=drop
    )
    return StepRun(drop, start_deadline, bodies, bids)


async def test_fake_clock_shadows_clock_timestamp(pay: PayRig, clock: FakeClock) -> None:
    """The rig: one query text, prepared once, follows every change; the rig's engine keeps the real clock."""
    query = text(
        "SELECT date_trunc('milliseconds', clock_timestamp()) AS fake, "
        "pg_catalog.clock_timestamp() AS real_now"
    )
    frozen = datetime(2030, 1, 1, 12, 0, 0, 123_000, tzinfo=UTC)
    async with clock.engine.connect() as conn:
        row = (await conn.execute(query)).one()
        assert timedelta(0) <= row.real_now - row.fake < timedelta(milliseconds=50)
        await clock.freeze(frozen)
        assert (await conn.execute(query)).one().fake == frozen
        assert (await conn.execute(query)).one().fake == frozen
        await clock.skew(300)
        row = (await conn.execute(query)).one()
        assert STEP <= row.real_now - row.fake < STEP + timedelta(milliseconds=50)
        await clock.freeze(frozen)
        async with pay.engine.connect() as plain:
            assert (await plain.execute(query)).one().fake.year != frozen.year
        await clock.freeze(None)


async def test_bids_stay_in_time_order_across_a_step_back(pay: PayRig, clock: FakeClock) -> None:
    run = await _step_back_run(pay, clock)
    times = [bid.accepted_at for bid in run.bids]
    assert [bid.seq for bid in run.bids] == [1, 2, 3, 4, 5]
    assert times == sorted(times)  # non-decreasing
    assert times[1:4] == [times[0]] * 3  # the drop's time stood still: bid 1's millisecond
    assert times[4] > times[0]
    assert [body["acceptedAt"] for body in run.bodies] == [iso_ms(t) for t in times]
    assert await pay.violations() == []  # `bid_hash_chain` recomputes every hash and checks the time order


async def test_first_bid_never_before_the_start(pay: PayRig, clock: FakeClock) -> None:
    drop, (user,) = await _drop_with_bidders(pay, 1, started_ago=timedelta(0))
    started_at = (await pay.one("SELECT started_at FROM drops WHERE id = :d", d=drop)).started_at
    await clock.freeze(started_at - STEP)
    body = await _bid(clock.engine, user, drop, 1)
    assert body["acceptedAt"] == iso_ms(started_at)
    assert await pay.violations() == []


async def test_deadline_and_phase_use_the_bid_time(pay: PayRig, clock: FakeClock) -> None:
    """Guard (unchanged by B15): each bid's deadline and phase are computed at its own `accepted_at`, and
    `deadline_after` never goes down."""
    run = await _step_back_run(pay, clock)
    drop = await pay.one(
        "SELECT started_at, paused_total_ms, max_duration_s FROM drops WHERE id = :d", d=run.drop
    )
    started, paused, max_s = to_ms(drop.started_at), int(drop.paused_total_ms), int(drop.max_duration_s)
    phases = tuple(Phase(f, r) for f, r in DROP_PHASES)
    events = [
        p if isinstance(p, dict) else json.loads(p)
        for (p,) in await pay.rows(
            "SELECT payload FROM outbox WHERE topic = :t AND payload->>'type' = 'bid' ORDER BY id",
            t=drop_topic(run.drop),
        )
    ]
    assert len(events) == len(run.bids) == 5
    previous = to_ms(run.start_deadline)
    for bid, event, body in zip(run.bids, events, run.bodies, strict=True):
        at = to_ms(bid.accepted_at)
        _, expected = new_deadline(started, paused, previous, at, phases, max_s)
        assert to_ms(bid.deadline_after) == expected >= previous
        assert event["phaseIndex"] == phase_index(elapsed_since_start_ms(started, paused, at), phases)
        assert event["bid"]["at"] == body["acceptedAt"] == iso_ms(bid.accepted_at)
        assert event["deadlineAt"] == body["deadlineAt"] == iso_ms(bid.deadline_after)
        previous = expected


async def test_step_back_is_logged_and_counted(pay: PayRig, clock: FakeClock) -> None:
    seen: list[BidTimings] = []
    add_observer(seen.append)
    try:
        with structlog.testing.capture_logs() as logs:
            run = await _step_back_run(pay, clock)
    finally:
        remove_observer(seen.append)
    accepted = [t for t in seen if t.outcome == "ACCEPTED"]
    assert [t.clock_behind_ms for t in accepted] == [0, 300, 300, 300, 0]
    behind = [(e["drop_id"], e["behind_ms"], e["outcome"]) for e in logs if e["event"] == "bids.clock_behind"]
    assert behind == [(str(run.drop), 300, "ACCEPTED")] * 3
    assert await pay.violations() == []


async def _until_waiting(pay: PayRig, n: int, *tasks: asyncio.Task[Any]) -> None:
    """Until `n` backends wait for a lock, or a task has finished (then the test fails on its result)."""
    waiting = (
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE datname = current_database() AND wait_event_type = 'Lock'"
    )
    async with asyncio.timeout(5):
        # another backend's wait is only visible by asking Postgres
        while not any(t.done() for t in tasks) and await pay.count(waiting) < n:  # noqa: ASYNC110
            await asyncio.sleep(0.002)


async def test_a_bid_that_waited_sees_the_bid_it_waited_for(pay: PayRig, clock: FakeClock) -> None:
    """Plan reading 1 (review L1): bid B waits for the drop behind bid A, and the clock falls 1 ms on
    every read, so B reads an earlier clock than A's time. B still takes A's time: the statement that reads
    the last bid starts after the drop lock was granted, so it sees A. (Read in the drop's own `FOR UPDATE`
    statement, the subquery would keep the snapshot from before the wait, miss A, and B would be earlier.)"""
    drop, (a, b) = await _drop_with_bidders(pay, 2, started_ago=timedelta(minutes=1))
    await clock.fall()
    async with tx(pay.engine) as holder:  # holds A's registration: A takes the drop, then waits here
        await holder.execute(
            text("SELECT 1 FROM registrations WHERE drop_id = :d AND user_id = :u FOR UPDATE"),
            {"d": drop, "u": a},
        )
        first = asyncio.create_task(place_bid(clock.engine, _cmd(a, drop, 1), may_retry=None))
        await _until_waiting(pay, 1, first)
        second = asyncio.create_task(place_bid(clock.engine, _cmd(b, drop, 1), may_retry=None))
        await _until_waiting(pay, 2, first, second)
    answers = await asyncio.gather(first, second)
    assert [r.status_code for r in answers] == [201, 201], [r.body for r in answers]
    bids = await pay.rows(
        "SELECT seq, user_id, accepted_at FROM bids WHERE drop_id = :d ORDER BY seq", d=drop
    )
    assert [(bid.seq, bid.user_id) for bid in bids] == [(1, a), (2, b)]
    assert bids[1].accepted_at == bids[0].accepted_at  # B's own clock was earlier: it took A's time


async def test_a_rejection_in_a_step_back_takes_the_drop_time(pay: PayRig, clock: FakeClock) -> None:
    """Review L1: a rejection during a step back is decided at the floored time, counted and logged."""
    drop, (a,) = await _drop_with_bidders(pay, 1, started_ago=timedelta(minutes=1))
    await _bid(clock.engine, a, drop, 1)
    first = await pay.one("SELECT accepted_at FROM bids WHERE drop_id = :d AND seq = 1", d=drop)
    await clock.freeze(first.accepted_at - STEP)
    seen: list[BidTimings] = []
    add_observer(seen.append)
    try:
        with structlog.testing.capture_logs() as logs:
            again = await place_bid(clock.engine, _cmd(a, drop, 2), may_retry=None)
    finally:
        remove_observer(seen.append)
    assert (again.status_code, again.body["code"]) == (409, "ALREADY_LEADING")
    attempt = await pay.one(
        "SELECT decided_at FROM bid_attempts WHERE user_id = :u AND outcome = 'REJECTED'", u=a
    )
    assert attempt.decided_at == first.accepted_at
    assert [(t.outcome, t.clock_behind_ms) for t in seen] == [("REJECTED", 300)]
    behind = [(e["behind_ms"], e["outcome"]) for e in logs if e["event"] == "bids.clock_behind"]
    assert behind == [(300, "REJECTED")]

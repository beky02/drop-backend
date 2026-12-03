"""B15 (D1 = A): bids keep their order when the database clock steps back. B21b: so do a pause and a resume
(the drop's time: never before the last bid, or the pause). B21d: the nightly bid chain takes the deadline in
force across a pause. B21f: the drop's stored time floor (`drops.time_floor_at`), which every start, bid,
pause and resume sets, keeps bids, pauses, live joins and a cancel from going back across a resume. B12d: the
nightly bid chain checks the first bid of a drop the engine started against its start, and recomputes every
`deadline_after` instead of trusting it.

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

from app.core.clock import Phase, elapsed_since_start_ms, from_ms, new_deadline, phase_index, to_ms
from app.core.hashchain import hn, iso_ms
from app.modules.bids.interface import BidTimings, add_observer, remove_observer
from app.modules.bids.service import BidCommand, place_bid
from app.modules.lifecycle.interface import CommandContext, apply_command, run_action, write_command_audit
from app.modules.lifecycle.interface import lock as lock_drop
from app.modules.registrations.service import join
from app.shared.db import create_engine, db_now_ms, tx
from app.shared.errors import ProblemError
from app.shared.idempotency import request_hash
from app.shared.outbox import drop_topic
from tests._bidders import live_drop, register
from tests._drops import DEFAULT_PHASES as DROP_PHASES
from tests._drops import insert_drop, insert_product
from tests._payments import PayRig

pytestmark = pytest.mark.slow  # a database test (B13d D3: tests/meta/test_slow_marks.py)

SCHEMA = "b15clock"
STEP = timedelta(milliseconds=300)
SECOND = timedelta(seconds=1)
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
    response = await place_bid(engine, _cmd(user, drop, n), may_retry=None, ceiling=None)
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
    drop = await pay.one("SELECT started_at, paused_total_ms FROM drops WHERE id = :d", d=run.drop)
    started, paused = to_ms(drop.started_at), int(drop.paused_total_ms)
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
        _, expected = new_deadline(started, paused, previous, at, phases)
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
    every read, so B reads an earlier clock than A's time. B still takes A's time. Since B21f the floor is a
    column of the drop row, read in the drop's own `FOR UPDATE`: after the wait Postgres re-reads the row's
    newest version (A's commit moved the floor), and the expression with it. (B15's subquery in that statement
    would have kept the snapshot from before the wait and missed A.) A stale read here would give the stand-in
    drop's start, so B would take its own, earlier, clock."""
    drop, (a, b) = await _drop_with_bidders(pay, 2, started_ago=timedelta(minutes=1))
    await clock.fall()
    async with tx(pay.engine) as holder:  # holds A's registration: A takes the drop, then waits here
        await holder.execute(
            text("SELECT 1 FROM registrations WHERE drop_id = :d AND user_id = :u FOR UPDATE"),
            {"d": drop, "u": a},
        )
        first = asyncio.create_task(place_bid(clock.engine, _cmd(a, drop, 1), may_retry=None, ceiling=None))
        await _until_waiting(pay, 1, first)
        second = asyncio.create_task(place_bid(clock.engine, _cmd(b, drop, 1), may_retry=None, ceiling=None))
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
            again = await place_bid(clock.engine, _cmd(a, drop, 2), may_retry=None, ceiling=None)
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


# ------------------------------------------------------------- B21b: a pause and a resume on the drop's time
async def _command(clock: FakeClock, drop: uuid.UUID, command: str) -> dict[str, Any]:
    """An approved pause, resume or cancel as the second admin's approval applies it
    (`admin.router._approve`), on the fake clock's engine: the drop locked, the clock read after it, the
    command, its audit row last."""
    ctx = CommandContext(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), "a short break", "ok")
    async with tx(clock.engine) as conn:
        locked = await lock_drop(conn, drop)
        result = await apply_command(conn, command, locked, await db_now_ms(conn), ctx)
        await write_command_audit(conn, drop, ctx, result)
    return result.audit_data


async def _paused_event(pay: PayRig, drop: uuid.UUID) -> dict[str, Any]:
    (payload,) = await pay.rows(
        "SELECT payload FROM outbox WHERE topic = :t AND payload->>'type' = 'paused'", t=drop_topic(drop)
    )
    event = payload.payload
    return dict(event if isinstance(event, dict) else json.loads(event))


async def test_a_pause_in_a_step_back_takes_the_drop_time(pay: PayRig, clock: FakeClock) -> None:
    """Criterion 4 (B26a concurrency NIT 2): after a step back the pause is the last bid's time, not the
    clock's, and `paused` says so with the time left then (criterion 3)."""
    drop, (a,) = await _drop_with_bidders(pay, 1, started_ago=timedelta(minutes=1))
    await _bid(clock.engine, a, drop, 1)
    bid = await pay.one("SELECT accepted_at, deadline_after FROM bids WHERE drop_id = :d", d=drop)
    await clock.freeze(bid.accepted_at - STEP)
    with structlog.testing.capture_logs() as logs:
        audit = await _command(clock, drop, "pause")
    behind = [(e["command"], e["behind_ms"]) for e in logs if e["event"] == "lifecycle.clock_behind"]
    assert behind == [("pause", 300)]  # ADR-002's ops signal, as a bid's
    row = await pay.one("SELECT status, paused_at, deadline_at FROM drops WHERE id = :d", d=drop)
    assert (row.status, row.paused_at, row.deadline_at) == ("PAUSED", bid.accepted_at, bid.deadline_after)
    left = to_ms(bid.deadline_after) - to_ms(bid.accepted_at)  # the reset: 5:00, not 5:00.300
    assert left == 300_000
    event = await _paused_event(pay, drop)
    assert (event["pausedAt"], event["remainingMs"]) == (iso_ms(bid.accepted_at), left)
    assert (audit["pausedAt"], audit["leftMs"]) == (iso_ms(bid.accepted_at), left)


async def test_a_pause_before_any_bid_is_never_before_the_start(pay: PayRig, clock: FakeClock) -> None:
    drop, _ = await _drop_with_bidders(pay, 1, started_ago=timedelta(0))
    started = await pay.one("SELECT started_at, deadline_at FROM drops WHERE id = :d", d=drop)
    await clock.freeze(started.started_at - STEP)
    await _command(clock, drop, "pause")
    row = await pay.one("SELECT paused_at FROM drops WHERE id = :d", d=drop)
    assert row.paused_at == started.started_at
    event = await _paused_event(pay, drop)
    assert event["remainingMs"] == to_ms(started.deadline_at) - to_ms(started.started_at)


async def test_a_resume_after_a_step_back_gives_no_extra_time(pay: PayRig, clock: FakeClock) -> None:
    """Criterion 4: the step crosses a phase boundary. The last bid is 100 ms into phase 1 (reset 3:00); the
    clock steps back 300 ms, into phase 0 (reset 5:00), and the drop is paused there, then resumed 5 s
    later. On the raw clock the resume gave max(3:00.300, 5:00) = 5:00; on the drop's time max(3:00, 3:00)."""
    drop, (a,) = await _drop_with_bidders(pay, 1, started_ago=timedelta(seconds=1200, milliseconds=100))
    async with tx(pay.engine) as conn:  # a deadline the bid's 3:00 reset moves (a bid never shortens it)
        await conn.execute(
            text("UPDATE drops SET deadline_at = started_at + interval '1210 seconds' WHERE id = :d"),
            {"d": drop},
        )
    started = (await pay.one("SELECT started_at FROM drops WHERE id = :d", d=drop)).started_at
    bid_at = started + timedelta(seconds=1200, milliseconds=100)
    await clock.freeze(bid_at)
    await _bid(clock.engine, a, drop, 1)
    bid = await pay.one("SELECT accepted_at, deadline_after FROM bids WHERE drop_id = :d", d=drop)
    assert (bid.accepted_at, bid.deadline_after) == (bid_at, bid_at + timedelta(minutes=3))
    await clock.freeze(bid_at - STEP)
    await _command(clock, drop, "pause")
    resume_at = bid_at + timedelta(seconds=5)
    await clock.freeze(resume_at)
    audit = await _command(clock, drop, "resume")
    row = await pay.one(
        "SELECT status, paused_total_ms, deadline_at, phase_soon_index FROM drops WHERE id = :d", d=drop
    )
    assert (row.status, row.paused_total_ms, audit["pausedMs"]) == ("LIVE", 5000, 5000)
    assert row.deadline_at == resume_at + timedelta(minutes=3)  # the time left at the pause, no more
    assert row.phase_soon_index == 1  # still the bid's phase


async def test_a_resume_while_the_clock_is_behind_the_pause(pay: PayRig, clock: FakeClock) -> None:
    """Concurrency-clock MINOR 2: a resume read while the clock is still behind the pause answers 503 with
    `Retry-After` and changes nothing (resumed at the pause, the next bids, on the last bid's floor, could be
    stamped before it in an earlier phase; on the raw clock it was a `resume_deadline` failure, a 500). Once
    the clock is past the pause, the same resume goes through."""
    drop, (a,) = await _drop_with_bidders(pay, 1, started_ago=timedelta(minutes=1))
    await _bid(clock.engine, a, drop, 1)
    bid = await pay.one("SELECT accepted_at, deadline_after FROM bids WHERE drop_id = :d", d=drop)
    await clock.freeze(bid.accepted_at - STEP)
    await _command(clock, drop, "pause")
    with structlog.testing.capture_logs() as logs, pytest.raises(ProblemError) as refused:
        await _command(clock, drop, "resume")  # the clock still reads 300 ms before the pause
    assert (refused.value.status, refused.value.code.value, refused.value.retry_after) == (503, "INTERNAL", 1)
    assert [(e["command"], e["behind_ms"]) for e in logs if e["event"] == "lifecycle.clock_behind"] == [
        ("resume", 300)
    ]
    row = await pay.one("SELECT status, paused_at, paused_total_ms FROM drops WHERE id = :d", d=drop)
    assert (row.status, row.paused_at, row.paused_total_ms) == ("PAUSED", bid.accepted_at, 0)  # rolled back
    await clock.freeze(bid.accepted_at + timedelta(seconds=2))
    audit = await _command(clock, drop, "resume")
    row = await pay.one("SELECT status, paused_total_ms, deadline_at FROM drops WHERE id = :d", d=drop)
    assert (row.status, row.paused_total_ms, audit["pausedMs"]) == ("LIVE", 2000, 2000)
    assert row.deadline_at == bid.deadline_after + timedelta(seconds=2)  # the 5:00 left, from the resume


async def test_a_pause_that_waited_sees_the_bid_it_waited_for(pay: PayRig, clock: FakeClock) -> None:
    """Concurrency-clock MINOR 1, as `test_a_bid_that_waited_sees_the_bid_it_waited_for`: the pause waits
    for the drop behind bid A, and the clock falls 1 ms on every read, so the pause reads an earlier clock
    than A's time. It still takes A's time: since B21f the floor is read in the lifecycle lock statement,
    which after the wait re-reads the row A's commit changed (a subquery there would have missed A). B21i
    (review MINOR 2): so is its `lastSeq`, which now places its resume."""
    drop, (a,) = await _drop_with_bidders(pay, 1, started_ago=timedelta(minutes=1))
    await clock.fall()
    async with tx(pay.engine) as holder:  # holds A's registration: A takes the drop, then waits here
        await holder.execute(
            text("SELECT 1 FROM registrations WHERE drop_id = :d AND user_id = :u FOR UPDATE"),
            {"d": drop, "u": a},
        )
        bidding = asyncio.create_task(place_bid(clock.engine, _cmd(a, drop, 1), may_retry=None, ceiling=None))
        await _until_waiting(pay, 1, bidding)
        pausing = asyncio.create_task(_command(clock, drop, "pause"))
        await _until_waiting(pay, 2, bidding, pausing)
    answer, paused = await asyncio.gather(bidding, pausing)
    assert answer.status_code == 201, answer.body
    bid = await pay.one("SELECT accepted_at FROM bids WHERE drop_id = :d AND seq = 1", d=drop)
    row = await pay.one("SELECT status, paused_at FROM drops WHERE id = :d", d=drop)
    assert (row.status, row.paused_at) == ("PAUSED", bid.accepted_at)  # its own clock was earlier
    assert paused["lastSeq"] == 1  # the bid it waited for


# ------------------------------------------------------- B21d: the nightly bid chain across a long pause
@dataclass(frozen=True)
class LongPause:
    drop: uuid.UUID
    bidders: list[uuid.UUID]
    resumed_at: datetime
    deadline: datetime  # the resume's: the deadline in force for the next bid


async def _paused_past_its_time(pay: PayRig, clock: FakeClock) -> LongPause:
    """Bid 1 at T (phase 0: reset 5:00, so the clock reads T + 5:00), a pause at T + 1 s (4:59 left), the
    resume at R = T + 10:00, after the 4:59 ran out (deadline R + max(4:59, 5:00)), bid 2 at R + 1 s: after
    bid 1's `deadline_after`, before the resume's. All on the frozen fake clock: no engine runs."""
    drop, users = await _drop_with_bidders(pay, 2, started_ago=timedelta(minutes=1))
    started = (await pay.one("SELECT started_at FROM drops WHERE id = :d", d=drop)).started_at
    bid_at = started + timedelta(minutes=1)
    await clock.freeze(bid_at)
    await _bid(clock.engine, users[0], drop, 1)
    first = await pay.one("SELECT deadline_after FROM bids WHERE drop_id = :d AND seq = 1", d=drop)
    assert first.deadline_after == bid_at + timedelta(minutes=5)
    await clock.freeze(bid_at + timedelta(seconds=1))
    await _command(clock, drop, "pause")
    resumed_at = bid_at + timedelta(minutes=10)
    await clock.freeze(resumed_at)
    audit = await _command(clock, drop, "resume")
    deadline = resumed_at + timedelta(minutes=5)
    assert (audit["pausedMs"], audit["deadlineAt"]) == (599_000, iso_ms(deadline))
    await clock.freeze(resumed_at + timedelta(seconds=1))
    await _bid(clock.engine, users[1], drop, 1)
    second = await pay.one("SELECT accepted_at FROM bids WHERE drop_id = :d AND seq = 2", d=drop)
    assert (
        first.deadline_after < second.accepted_at < deadline
    )  # late for bid 1's clock, in time for the resume's
    return LongPause(drop, users, resumed_at, deadline)


async def test_a_bid_after_a_pause_longer_than_the_time_left_is_in_time(
    pay: PayRig, clock: FakeClock
) -> None:
    """B21d criterion 1 (B21b concurrency-clock MAJOR): the nightly `bid_hash_chain` checks bid 2 against
    the resume's deadline, the one in force when it was accepted, not bid 1's `deadline_after` (a false
    `error`)."""
    await _paused_past_its_time(pay, clock)
    assert await pay.violations() == []


async def _forge_accepted_at(
    pay: PayRig, drop: uuid.UUID, seq: int, at: datetime, *, deadline_after: datetime | None = None
) -> None:
    """Bid `seq` (the last) accepted at `at`, its hash and the drop's head recomputed: only the time is
    wrong. B12d (plan D3): with `deadline_after`, the bid's `deadline_after` and the drop's `deadline_at` set
    to it too, as a forger who knows the rule would (`_deadline_for`): the stored value is then the recomputed
    one, and only the bound can flag the bid."""
    row = await pay.one(
        "SELECT handle, bid_number, prev_hash FROM bids WHERE drop_id = :d AND seq = :s", d=drop, s=seq
    )
    digest = bytes.fromhex(
        hn(bytes(row.prev_hash).hex(), str(drop), seq, row.handle, row.bid_number, iso_ms(at))
    )
    await pay.as_superuser(
        "UPDATE bids SET accepted_at = :at, hash = :h WHERE drop_id = :d AND seq = :s",
        at=at,
        h=digest,
        d=drop,
        s=seq,
    )
    await pay.as_superuser("UPDATE drops SET last_bid_hash = :h WHERE id = :d", h=digest, d=drop)
    if deadline_after is not None:
        await pay.as_superuser(
            "UPDATE bids SET deadline_after = :dl WHERE drop_id = :d AND seq = :s",
            dl=deadline_after,
            d=drop,
            s=seq,
        )
        await pay.as_superuser("UPDATE drops SET deadline_at = :dl WHERE id = :d", dl=deadline_after, d=drop)


async def _deadline_for(pay: PayRig, drop: uuid.UUID, in_force: datetime, at: datetime) -> datetime:
    """B12d: the `deadline_after` the bid path writes for a bid of `drop` at `at` with `in_force` the deadline
    then (`new_deadline` on the drop's start, paused total and phases as they stand)."""
    row = await pay.one("SELECT started_at, paused_total_ms, phases FROM drops WHERE id = :d", d=drop)
    phases = tuple(Phase(int(p["from_s"]), int(p["reset_s"])) for p in row.phases)
    total = int(row.paused_total_ms)
    _, ms = new_deadline(to_ms(row.started_at), total, to_ms(in_force), to_ms(at), phases)
    return from_ms(ms)


@pytest.mark.parametrize(
    ("before_ms", "found"), [(1, []), (0, ["bid_hash_chain"])], ids=["1 ms before it", "at it"]
)
async def test_the_resumes_deadline_is_the_one_in_force(
    pay: PayRig, clock: FakeClock, before_ms: int, found: list[str]
) -> None:
    """B21d criterion 2: bid 2 forged to the resume's deadline (hashes recomputed) is late; 1 ms before it, in
    time. The bound is strict, as the bid's own TOO_LATE check. B12d (plan D3): in time, the forger sets the
    bid's `deadline_after` and the drop's deadline to what the forged time gives (else the stored value, off
    the recomputed one, is flagged on its own)."""
    run = await _paused_past_its_time(pay, clock)
    pay.expect_violations = True
    at = run.deadline - timedelta(milliseconds=before_ms)
    after = await _deadline_for(pay, run.drop, run.deadline, at) if before_ms else None
    await _forge_accepted_at(pay, run.drop, 2, at, deadline_after=after)
    assert await pay.violations() == found


async def test_a_resume_before_the_previous_bid_extends_nothing(pay: PayRig, clock: FakeClock) -> None:
    """B21d criterion 2, the window's lower bound: after bid 2 the deadline in force is bid 2's
    `deadline_after`, whatever the resume before it left. Bid 2's is lowered to R + 2 s (still not below bid
    1's, and not in the hash), so bid 3 at R + 3 s is late; counting the resume before bid 2 would excuse
    it. B12d (plan D3): the lowered value is flagged on its own (it isn't the recomputed one), and bid 3 is
    checked against the recomputed bid 2 deadline, which it meets."""
    run = await _paused_past_its_time(pay, clock)
    await clock.freeze(run.resumed_at + timedelta(seconds=3))
    await _bid(clock.engine, run.bidders[0], run.drop, 2)
    assert await pay.violations() == []
    pay.expect_violations = True
    await pay.as_superuser(
        "UPDATE bids SET deadline_after = :at WHERE drop_id = :d AND seq = 2",
        at=run.resumed_at + timedelta(seconds=2),
        d=run.drop,
    )
    assert await pay.violations() == ["bid_hash_chain"]


# ----------------------------------------- B12d: the first bid from the start, deadline_after recomputed
async def _engine_started(
    pay: PayRig, clock: FakeClock, n: int
) -> tuple[uuid.UUID, list[uuid.UUID], datetime]:
    """B12d: a drop the engine started (`run_action("start")`, which writes its ENGINE `drop.started` row, the
    bid chain's seed) at S on the frozen fake clock, `n` funded bidders registered. Its first deadline is
    S + 5:00 (the first reset)."""
    users = [(await pay.user(i))[1] for i in range(n)]
    async with tx(pay.engine) as conn:
        product = await insert_product(conn)
        drop, start_at = await insert_drop(
            conn, product, entry_fee_santim=0, min_registrations=0, start_in=timedelta(minutes=1)
        )
        now = await db_now_ms(conn)
        for user in users:
            await register(conn, drop, user, 0, now)
    for user in users:
        await pay.fund(user, 50_000)
    started = start_at + SECOND
    await clock.freeze(started)
    outcome = await run_action(clock.engine, "start", drop)
    assert (outcome.result, outcome.detail) == ("DONE", "STARTED")
    return drop, users, started


@pytest.mark.parametrize(
    ("before_ms", "found"), [(1, []), (0, ["bid_hash_chain"])], ids=["1 ms before it", "at it"]
)
async def test_an_engine_started_first_bid_is_checked(
    pay: PayRig, clock: FakeClock, before_ms: int, found: list[str]
) -> None:
    """B12d criterion 1 (B21d concurrency NIT 4): the first bid of a drop the engine started is checked
    against the start's deadline (the `drop.started` row's `startedAt` + the first reset). Bid 1 at S + 1 s is
    clean; forged (re-hashed) to S + 5:00 it is late, which main never checked; 1 ms before it, in time (the
    forger sets its `deadline_after` and the drop's deadline to what that time gives, plan D3)."""
    drop, (user,), started = await _engine_started(pay, clock, 1)
    await clock.freeze(started + SECOND)
    await _bid(clock.engine, user, drop, 1)
    assert await pay.violations() == []
    pay.expect_violations = True
    first_deadline = started + timedelta(minutes=5)
    at = first_deadline - timedelta(milliseconds=before_ms)
    after = await _deadline_for(pay, drop, first_deadline, at) if before_ms else None
    await _forge_accepted_at(pay, drop, 1, at, deadline_after=after)
    assert await pay.violations() == found


@pytest.mark.parametrize(
    ("before_ms", "found"), [(1, []), (0, ["bid_hash_chain"])], ids=["1 ms before it", "at it"]
)
async def test_a_first_bid_after_a_long_pause_before_it(
    pay: PayRig, clock: FakeClock, before_ms: int, found: list[str]
) -> None:
    """B12d criterion 1: paused at S + 10 s (4:50 left), resumed at R = S + 20:00 (`lastSeq` 0; deadline
    R + max(4:50, 5:00)), bid 1 at R + 1 s, long after the start's deadline: in time for the resume's, with
    the 19:50 paused counted in its phase, and clean. Forged to the resume's deadline, late; 1 ms before it,
    in time."""
    drop, (user,), started = await _engine_started(pay, clock, 1)
    resumed_at = started + timedelta(minutes=20)
    assert await _pause_and_resume(clock, drop, started + 10 * SECOND, resumed_at) == [0, 0]
    await clock.freeze(resumed_at + SECOND)
    await _bid(clock.engine, user, drop, 1)
    assert await pay.violations() == []
    pay.expect_violations = True
    resume_deadline = resumed_at + timedelta(minutes=5)
    at = resume_deadline - timedelta(milliseconds=before_ms)
    after = await _deadline_for(pay, drop, resume_deadline, at) if before_ms else None
    await _forge_accepted_at(pay, drop, 1, at, deadline_after=after)
    assert await pay.violations() == found


async def test_a_raised_deadline_after_no_longer_excuses_a_forged_bid(pay: PayRig, clock: FakeClock) -> None:
    """B12d criterion 3 (B21i concurrency MINOR 1): on a drop the engine started, bid 1 at S + 1 s (its
    deadline S + 5:01) and bid 2 at S + 2 s. Bid 2 forged (re-hashed) to S + 6:00, a minute after bid 1's
    deadline; bid 1's `deadline_after` (not in the hash) raised to S + 10:00, and bid 2's and the drop's
    deadline set to what the forged time gives (S + 11:00: nothing goes down). Main trusted bid 1's stored
    value, which excused bid 2; recomputed, bid 2 is late (bid 1's raised value is flagged on its own too,
    plan D3)."""
    drop, (a, b), started = await _engine_started(pay, clock, 2)
    await clock.freeze(started + SECOND)
    await _bid(clock.engine, a, drop, 1)
    await clock.freeze(started + 2 * SECOND)
    await _bid(clock.engine, b, drop, 1)
    assert await pay.violations() == []
    pay.expect_violations = True
    forged = started + timedelta(minutes=6)
    await pay.as_superuser(
        "UPDATE bids SET deadline_after = :dl WHERE drop_id = :d AND seq = 1",
        dl=started + timedelta(minutes=10),
        d=drop,
    )
    await _forge_accepted_at(pay, drop, 2, forged, deadline_after=forged + timedelta(minutes=5))
    assert await pay.violations() == ["bid_hash_chain"]


# ------------------------------------------ B21i: the nightly bid chain places a resume by its `lastSeq`
async def test_a_bid_forged_past_a_following_resume_is_flagged(pay: PayRig, clock: FakeClock) -> None:
    """B21i criterion 1 (B21d report §7). After B21d's long pause (resumed at R1; bid 2 at R1 + 1 s, deadline
    R1 + 5:01), a second pause 1 s after bid 2 is resumed at R2 = R1 + 20:00, long after bid 2's deadline.
    Bid 2 forged (and re-hashed) to R2 + 1 s: by time both resumes lie between bid 1 and bid 2, and R2's
    deadline excused it (main). Both rows carry `lastSeq` 2, so R2 lies after bid 2: bid 2 has R1's deadline,
    and is late."""
    run = await _paused_past_its_time(pay, clock)
    await clock.freeze(run.resumed_at + timedelta(seconds=2))
    pause = await _command(clock, run.drop, "pause")
    second = run.resumed_at + timedelta(minutes=20)
    await clock.freeze(second)
    resume = await _command(clock, run.drop, "resume")
    assert (pause["lastSeq"], resume["lastSeq"], resume["resumedAt"]) == (2, 2, iso_ms(second))
    assert resume["deadlineAt"] == iso_ms(second + timedelta(minutes=5))  # max(4:59 left, phase 0's 5:00)
    assert await pay.violations() == []
    pay.expect_violations = True
    await _forge_accepted_at(pay, run.drop, 2, second + timedelta(seconds=1))  # late for R1's, not R2's
    # B12c (concurrency-clock review MAJOR 1): the forged bid now postdates the resume that set `deadline_at`,
    # so the drop's deadline isn't its last write either: the forgery breaks both rules
    assert await pay.violations() == ["bid_hash_chain", "deadline_not_last_bid"]


async def _pause_and_resume(clock: FakeClock, drop: uuid.UUID, at: datetime, until: datetime) -> list[Any]:
    """Paused at `at`, resumed at `until`: the two audit rows' `lastSeq`."""
    await clock.freeze(at)
    pause = await _command(clock, drop, "pause")
    await clock.freeze(until)
    resume = await _command(clock, drop, "resume")
    return [pause["lastSeq"], resume["lastSeq"]]


async def test_honest_pauses_around_bids_raise_nothing(pay: PayRig, clock: FakeClock) -> None:
    """B21i criterion 2, on rows with `lastSeq`: a pause and resume before the first bid (placed after bid 0);
    two pauses between bids 1 and 2, the second longer than the time left (bid 2 is after bid 1's deadline,
    before the resume's); a pause and its resume in bid 2's own millisecond, and bid 3 in it too. Each resume
    is placed between its two bids, and nothing is flagged."""
    drop, (a, b) = await _drop_with_bidders(pay, 2, started_ago=timedelta(minutes=1))
    started = (await pay.one("SELECT started_at FROM drops WHERE id = :d", d=drop)).started_at
    seqs = await _pause_and_resume(clock, drop, started + 10 * SECOND, started + 40 * SECOND)
    first_at = started + 50 * SECOND
    await clock.freeze(first_at)
    await _bid(clock.engine, a, drop, 1)
    seqs += await _pause_and_resume(clock, drop, first_at + SECOND, first_at + 2 * SECOND)
    resumed_at = first_at + timedelta(minutes=10)
    seqs += await _pause_and_resume(clock, drop, first_at + 3 * SECOND, resumed_at)
    second_at = resumed_at + SECOND
    await clock.freeze(second_at)
    await _bid(clock.engine, b, drop, 1)
    seqs += await _pause_and_resume(clock, drop, second_at, second_at)
    await _bid(clock.engine, a, drop, 2)
    assert seqs == [0, 0, 1, 1, 1, 1, 2, 2]
    bids = await pay.rows(
        "SELECT accepted_at, deadline_after FROM bids WHERE drop_id = :d ORDER BY seq", d=drop
    )
    assert [r.accepted_at for r in bids] == [first_at, second_at, second_at]
    assert bids[0].deadline_after < second_at  # late for bid 1's clock: the resume's deadline is in force
    assert await pay.violations() == []


# ----------------------------------------- B21f: the drop's stored time floor, a step back after a resume
async def _floor(pay: PayRig, drop: uuid.UUID) -> datetime | None:
    floor: datetime | None = (
        await pay.one("SELECT time_floor_at FROM drops WHERE id = :d", d=drop)
    ).time_floor_at
    return floor


async def _events(pay: PayRig, drop: uuid.UUID, kind: str) -> list[dict[str, Any]]:
    rows = await pay.rows(
        "SELECT payload FROM outbox WHERE topic = :t AND payload->>'type' = :k ORDER BY id",
        t=drop_topic(drop),
        k=kind,
    )
    return [dict(p if isinstance(p, dict) else json.loads(p)) for (p,) in rows]


@dataclass(frozen=True)
class Resumed:
    drop: uuid.UUID
    bidders: list[uuid.UUID]
    resumed_at: datetime
    pause_audit: dict[str, Any]
    resume_audit: dict[str, Any]


async def _resumed_on_a_phase_boundary(pay: PayRig, clock: FakeClock) -> Resumed:
    """Bid 1 at S + 20:00, the first moment of phase 1 (reset 3:00; the deadline is set to S + 20:10 first,
    so the bid moves it to S + 23:00). The pause 100 ms later (live time 20:00.100, 2:59.900 left), the resume
    R 200 s after the pause, when those 2:59.900 had run out: its deadline is R + max(2:59.900, 3:00) =
    R + 3:00. At R the live time is 20:00.100 again; 300 ms earlier it would be 19:59.800, in phase 0 (reset
    5:00), and after bid 1's deadline. All on the frozen fake clock: no engine runs."""
    drop, users = await _drop_with_bidders(pay, 2, started_ago=timedelta(seconds=1200))
    async with tx(pay.engine) as conn:  # a deadline the bid's 3:00 reset moves (a bid never shortens it)
        await conn.execute(
            text("UPDATE drops SET deadline_at = started_at + interval '1210 seconds' WHERE id = :d"),
            {"d": drop},
        )
    started = (await pay.one("SELECT started_at FROM drops WHERE id = :d", d=drop)).started_at
    bid_at = started + timedelta(seconds=1200)
    await clock.freeze(bid_at)
    await _bid(clock.engine, users[0], drop, 1)
    paused_at = bid_at + timedelta(milliseconds=100)
    await clock.freeze(paused_at)
    pause_audit = await _command(clock, drop, "pause")
    resumed_at = paused_at + timedelta(seconds=200)
    await clock.freeze(resumed_at)
    resume_audit = await _command(clock, drop, "resume")
    assert resume_audit["deadlineAt"] == iso_ms(resumed_at + timedelta(minutes=3))
    return Resumed(drop, users, resumed_at, pause_audit, resume_audit)


async def test_a_bid_in_a_step_back_after_a_resume_takes_the_resume_time(
    pay: PayRig, clock: FakeClock
) -> None:
    """B21f criterion 1 (ADR-002's "Left", B21b report §8): the clock steps back 300 ms right after the
    resume. On B15's floor (bid 1) the next bid was stamped R − 300 ms: live time 19:59.800, so phase 0's 5:00
    reset (the deadline R + 4:59.700, not R + 3:00), and after bid 1's deadline with the resume after it, so
    the nightly `bid_hash_chain` flagged it. On the drop's stored floor it is the resume's time, in
    phase 1."""
    run = await _resumed_on_a_phase_boundary(pay, clock)
    await clock.freeze(run.resumed_at - STEP)
    with structlog.testing.capture_logs() as logs:
        body = await _bid(clock.engine, run.bidders[1], run.drop, 1)
    assert body["acceptedAt"] == iso_ms(run.resumed_at)
    assert body["deadlineAt"] == iso_ms(run.resumed_at + timedelta(minutes=3))
    event = (await _events(pay, run.drop, "bid"))[-1]
    assert (event["seq"], event["phaseIndex"], event["resetS"]) == (2, 1, 180)  # the true live time's phase
    assert [e["behind_ms"] for e in logs if e["event"] == "bids.clock_behind"] == [300]
    assert await pay.violations() == []
    assert await _floor(pay, run.drop) == run.resumed_at  # last: main has no such column (review NIT 3)


async def test_a_pause_in_a_step_back_after_a_resume_takes_the_resume_time(
    pay: PayRig, clock: FakeClock
) -> None:
    """B21f criterion 1, the pause: on B15's floor it was R − 300 ms, before the resume, and the next resume
    would give those 300 ms as extra time. On the drop's floor it is R, with the resume's 3:00 left."""
    run = await _resumed_on_a_phase_boundary(pay, clock)
    await clock.freeze(run.resumed_at - STEP)
    with structlog.testing.capture_logs() as logs:
        audit = await _command(clock, run.drop, "pause")
    assert [(e["command"], e["behind_ms"]) for e in logs if e["event"] == "lifecycle.clock_behind"] == [
        ("pause", 300)
    ]
    row = await pay.one("SELECT status, paused_at, time_floor_at FROM drops WHERE id = :d", d=run.drop)
    assert (row.status, row.paused_at, row.time_floor_at) == ("PAUSED", run.resumed_at, run.resumed_at)
    assert (audit["pausedAt"], audit["leftMs"], audit["lastSeq"]) == (iso_ms(run.resumed_at), 180_000, 1)
    event = (await _events(pay, run.drop, "paused"))[-1]
    assert (event["pausedAt"], event["remainingMs"]) == (iso_ms(run.resumed_at), 180_000)


async def test_a_live_join_in_a_step_back_after_a_resume_takes_the_resume_time(
    pay: PayRig, clock: FakeClock
) -> None:
    """B21f: a live join (B20a) reads the same floor, so its `registered_at` keeps in step with the drop's
    time (never before the resume)."""
    run = await _resumed_on_a_phase_boundary(pay, clock)
    _, late = await pay.user(2)
    body = {"acknowledgeNonRefundable": True}
    await clock.freeze(run.resumed_at - STEP)
    with structlog.testing.capture_logs() as logs:
        joined = await join(
            clock.engine,
            late,
            run.drop,
            str(uuid.uuid4()),
            request_hash("POST", f"/drops/{run.drop}/registrations", body),
            acknowledge=True,
            may_retry=None,
        )
    assert joined.status_code == 201, joined.body
    registered = await pay.one(
        "SELECT registered_at FROM registrations WHERE drop_id = :d AND user_id = :u", d=run.drop, u=late
    )
    assert registered.registered_at == run.resumed_at
    assert [e["behind_ms"] for e in logs if e["event"] == "registrations.clock_behind"] == [300]
    assert await _floor(pay, run.drop) == run.resumed_at  # a join is not on the bid chain: it sets no floor


async def test_a_live_join_that_waited_sees_the_bid_it_waited_for(pay: PayRig, clock: FakeClock) -> None:
    """B21f review NIT 4, as `test_a_bid_that_waited_sees_the_bid_it_waited_for`: an exclusive live join
    (B20a) waits for the drop behind bid A, and the clock falls 1 ms on every read. The join still registers
    at A's time: the floor comes with its own `FOR UPDATE` of the drop, re-read after the wait (B15 read the
    last bid in `_JOIN_CLOCK`, after the lock)."""
    drop, (a,) = await _drop_with_bidders(pay, 1, started_ago=timedelta(minutes=1))
    _, late = await pay.user(1)
    body = {"acknowledgeNonRefundable": True}
    await clock.fall()
    async with tx(pay.engine) as holder:  # holds A's registration: A takes the drop, then waits here
        await holder.execute(
            text("SELECT 1 FROM registrations WHERE drop_id = :d AND user_id = :u FOR UPDATE"),
            {"d": drop, "u": a},
        )
        bidding = asyncio.create_task(place_bid(clock.engine, _cmd(a, drop, 1), may_retry=None, ceiling=None))
        await _until_waiting(pay, 1, bidding)
        joining = asyncio.create_task(
            join(
                clock.engine,
                late,
                drop,
                str(uuid.uuid4()),
                request_hash("POST", f"/drops/{drop}/registrations", body),
                acknowledge=True,
                may_retry=None,
            )
        )
        await _until_waiting(pay, 2, bidding, joining)
    answer, joined = await asyncio.gather(bidding, joining)
    assert (answer.status_code, joined.status_code) == (201, 201), (answer.body, joined.body)
    bid = await pay.one("SELECT accepted_at FROM bids WHERE drop_id = :d AND seq = 1", d=drop)
    registered = await pay.one(
        "SELECT registered_at FROM registrations WHERE drop_id = :d AND user_id = :u", d=drop, u=late
    )
    assert registered.registered_at == bid.accepted_at  # its own clock was earlier


async def test_every_event_sets_the_drops_time_floor(pay: PayRig, clock: FakeClock) -> None:
    """B21f (plan D1, D4): the engine's start, a bid, a pause and a resume each leave the drop's floor at
    their own time, and the pause and resume audit rows carry the last bid's seq (and the resume its time),
    for B21i's placement of a resume by position."""
    _, user = await pay.user(0)
    await pay.fund(user, 50_000)
    async with tx(pay.engine) as conn:
        product = await insert_product(conn)
        drop, start_at = await insert_drop(
            conn, product, entry_fee_santim=0, min_registrations=0, start_in=timedelta(minutes=1)
        )
        await register(conn, drop, user, 0, await db_now_ms(conn))
    assert await _floor(pay, drop) is None  # NULL until the start
    started = start_at + timedelta(seconds=1)
    await clock.freeze(started)
    outcome = await run_action(clock.engine, "start", drop)
    assert (outcome.result, outcome.detail) == ("DONE", "STARTED")
    assert await _floor(pay, drop) == started
    await clock.freeze(started + timedelta(seconds=1))
    await _bid(clock.engine, user, drop, 1)
    assert await _floor(pay, drop) == started + timedelta(seconds=1)
    await clock.freeze(started + timedelta(seconds=2))
    paused = await _command(clock, drop, "pause")
    assert await _floor(pay, drop) == started + timedelta(seconds=2)
    await clock.freeze(started + timedelta(seconds=5))
    resumed = await _command(clock, drop, "resume")
    assert await _floor(pay, drop) == started + timedelta(seconds=5)
    assert paused["lastSeq"] == resumed["lastSeq"] == 1
    assert resumed["resumedAt"] == iso_ms(started + timedelta(seconds=5))
    assert resumed["pausedMs"] == 3000  # B21d's time of record: `pausedAt` + `pausedMs` = `resumedAt`


async def test_a_cancel_in_a_step_back_takes_the_drop_time(pay: PayRig, clock: FakeClock) -> None:
    """B21f criterion 2, restated (plan D3): a cancel 300 ms behind the last bid decides at the drop's time,
    logs it as a pause does, and writes that time as its audit `cancelledAt`: never before the last bid. It
    writes no floor (the drop has ended). `endedAt` keeps the audit row's own time (plan §0, Follow-ups)."""
    drop, (a,) = await _drop_with_bidders(pay, 1, started_ago=timedelta(minutes=1))
    await _bid(clock.engine, a, drop, 1)
    bid = await pay.one("SELECT accepted_at FROM bids WHERE drop_id = :d AND seq = 1", d=drop)
    await clock.freeze(bid.accepted_at - STEP)
    with structlog.testing.capture_logs() as logs:
        audit = await _command(clock, drop, "cancel")
    assert [(e["command"], e["behind_ms"]) for e in logs if e["event"] == "lifecycle.clock_behind"] == [
        ("cancel", 300)
    ]
    assert audit["cancelledAt"] == iso_ms(bid.accepted_at)
    row = await pay.one("SELECT status, time_floor_at FROM drops WHERE id = :d", d=drop)
    assert (row.status, row.time_floor_at) == ("CANCELLED", bid.accepted_at)
    assert await pay.violations() == []

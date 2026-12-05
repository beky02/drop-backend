"""B34a criterion 4b under concurrency (plan D8, D10): two admins open two different polls at once, with the
overlap forced, as `test_admin_credit_races.py` does. A holder connection opens a third poll without
committing: both requests pass their unlocked check (they can't see it), and their updates wait on the
holder's entry in `polls_one_open`. The holder rolls back; one request's update goes in, the other's waits on
it and meets the index (23505): one 200, one 409 `INVALID_STATE`, exactly one OPEN poll, one `poll.opened`
audit row. No clock is read here: the waits are bounded by the server's 2 s `lock_timeout` and seen in
`pg_locks`."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.shared.db import sqlstate_of
from tests._api import ApiRig
from tests._db import DbUrls
from tests._polls import close_poll, create_poll, end_poll, open_new_poll, open_poll, vote

pytestmark = pytest.mark.slow


async def _waiters(engine: AsyncEngine) -> int:
    async with engine.connect() as probe:
        sql = text("SELECT count(*) FROM pg_locks WHERE NOT granted AND locktype = 'transactionid'")
        return int((await probe.execute(sql)).scalar_one())


async def _until_waiting(engine: AsyncEngine, count: int) -> None:
    for _ in range(200):
        if await _waiters(engine) >= count:
            return
        await asyncio.sleep(0.01)
    pytest.fail("the requests never waited on the holder")


async def _blocked(engine: AsyncEngine) -> int:
    """Backends waiting on any lock (a row lock's second waiter queues on the tuple, the first on the xid)."""
    async with engine.connect() as probe:
        sql = text("SELECT count(DISTINCT pid) FROM pg_locks WHERE NOT granted")
        return int((await probe.execute(sql)).scalar_one())


async def _until_blocked(engine: AsyncEngine, count: int) -> None:
    for _ in range(200):
        if await _blocked(engine) >= count:
            return
        await asyncio.sleep(0.01)
    pytest.fail("the requests never waited on the holder")


async def _vote(engine: AsyncEngine, poll_id: str, option_id: str) -> None:
    async with engine.begin() as conn:
        await vote(conn, poll_id, option_id)


async def _count(engine: AsyncEngine, sql: str, params: dict[str, str] | None = None) -> int:
    async with engine.connect() as conn:
        return int((await conn.execute(text(sql), params or {})).scalar_one())


async def test_two_opens_at_once_leave_one_open(api: ApiRig) -> None:
    held, first, second = [await create_poll(api) for _ in range(3)]
    async with api.engine.connect() as holder:
        trans = await holder.begin()
        await holder.execute(text("UPDATE polls SET status = 'OPEN' WHERE id = :id"), {"id": held["id"]})
        both = [asyncio.create_task(open_poll(api, p["id"])) for p in (first, second)]
        await _until_waiting(api.engine, 2)
        await trans.rollback()
    answers = await asyncio.gather(*both)
    assert sorted(r.status_code for r in answers) == [200, 409], [r.text for r in answers]
    (refused,) = [r for r in answers if r.status_code == 409]
    assert refused.json()["code"] == "INVALID_STATE" and "another poll is open" in refused.json()["detail"]
    async with api.engine.connect() as conn:
        open_ids = (await conn.execute(text("SELECT id FROM polls WHERE status = 'OPEN'"))).scalars().all()
        audited = (
            await conn.execute(text("SELECT count(*) FROM audit_log WHERE action = 'poll.opened'"))
        ).scalar_one()
        keys = (await conn.execute(text("SELECT count(*) FROM admin_idempotency_keys"))).scalar_one()
    (winner,) = [r for r in answers if r.status_code == 200]
    assert [str(i) for i in open_ids] == [winner.json()["id"]]
    assert audited == 1
    assert keys == 4  # three creates and the one open that won: the refusal stored nothing


# ------------------------------------------------------------------ the vote's backstop (concurrency MINOR 6)
@pytest.mark.parametrize("outcome", ["commit", "rollback"])
async def test_a_vote_waits_for_a_close_in_flight(api: ApiRig, outcome: str) -> None:
    """`guard_poll_vote` takes the poll's row `FOR SHARE`: a vote that meets a close still in flight waits for
    it, then sees it (refused, 55000) or, if it rolled back, goes in (B34b's backstop)."""
    poll = await open_new_poll(api)
    option = poll["options"][0]["id"]
    async with api.engine.connect() as holder:
        trans = await holder.begin()
        await holder.execute(text("UPDATE polls SET status = 'CLOSED' WHERE id = :id"), {"id": poll["id"]})
        voting = asyncio.create_task(_vote(api.engine, poll["id"], option))
        await _until_blocked(api.engine, 1)
        await (trans.commit() if outcome == "commit" else trans.rollback())
    if outcome == "commit":
        with pytest.raises(DBAPIError) as refused:
            await voting
        assert sqlstate_of(refused.value) == "55000"
        assert await _count(api.engine, "SELECT count(*) FROM poll_votes") == 0
    else:
        await voting
        assert await _count(api.engine, "SELECT count(*) FROM poll_votes") == 1


async def test_a_close_waits_for_a_vote_in_flight(api: ApiRig) -> None:
    """The other way round: a vote in flight holds the row `FOR SHARE`, so the admin's close waits and then
    counts it."""
    poll = await open_new_poll(api)
    async with api.engine.connect() as holder:
        trans = await holder.begin()
        await vote(holder, poll["id"], poll["options"][1]["id"])
        closing = asyncio.create_task(close_poll(api, poll["id"]))
        await _until_blocked(api.engine, 1)
        await trans.commit()
    closed = await closing
    assert closed.status_code == 200, closed.text
    assert closed.json()["totalVotes"] == 1 and closed.json()["options"][1]["votes"] == 1


async def test_an_open_racing_a_close_of_the_ended_poll_closes_it_once(api: ApiRig, clean_db: DbUrls) -> None:
    """An open (which closes an ended OPEN poll first) and an admin's close of that same poll, at once, with
    the overlap forced on the ended poll's row: whichever goes first closes it, the other sees it closed. One
    `poll.closed` row, the new poll OPEN."""
    ended = await open_new_poll(api)
    await end_poll(clean_db.admin, ended["id"], await api.db_now())
    fresh = await create_poll(api)
    async with api.engine.connect() as holder:
        trans = await holder.begin()
        await holder.execute(text("SELECT 1 FROM polls WHERE id = :id FOR UPDATE"), {"id": ended["id"]})
        opening = asyncio.create_task(open_poll(api, fresh["id"]))
        closing = asyncio.create_task(close_poll(api, ended["id"]))
        await _until_blocked(api.engine, 2)
        await trans.rollback()
    opened, closed = await asyncio.gather(opening, closing)
    assert opened.status_code == 200, opened.text
    assert closed.status_code in (200, 409), closed.text
    assert await _count(api.engine, "SELECT count(*) FROM audit_log WHERE action = 'poll.closed'") == 1
    statuses = await _count(
        api.engine, "SELECT count(*) FROM polls WHERE status = 'CLOSED' AND id = :id", {"id": ended["id"]}
    )
    assert statuses == 1
    assert await _count(api.engine, "SELECT count(*) FROM polls WHERE status = 'OPEN'") == 1

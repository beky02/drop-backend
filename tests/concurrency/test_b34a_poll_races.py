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
from sqlalchemy.ext.asyncio import AsyncEngine

from tests._api import ApiRig
from tests._polls import create_poll, open_poll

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
    pytest.fail("the opens never both waited on the holder's index entry")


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

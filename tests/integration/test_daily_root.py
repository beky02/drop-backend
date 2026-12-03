"""B11 criterion 2: the daily root is reproducible from the per-drop final hashes, and the rules around it
(plan D1, D2): which drops a day holds, when a day is published, that it never changes, that a broken chain
is never anchored. Drops really ran (bids through the API, B07's closer, two admins' cancel); the publisher
is the one the worker runs. It reads the DB clock in production; a test passes the moment it plays (`now`),
and moves only bid-less drops in time (their chain is the genesis alone: moving them breaks nothing hashed).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.hashchain import EMPTY_DAY_ROOT, daily_root, iso_ms
from app.core.limits import addis_date
from app.core.reports import addis_day_bounds
from app.modules.public_log.interface import PUBLISH_DELAY, publish_daily_roots
from app.modules.public_log.service import DAILY_ROOT_LOCK
from app.shared.db import db_now_ms
from tests._api import ApiRig
from tests._bidders import live_drop
from tests._claims import superuser_sql
from tests._db import DbUrls
from tests._keys import KeySet
from tests._public_log import (
    VERIFY_ROOT,
    cancelled_live_drop,
    close,
    head_hash,
    log_rig,
    no_winner_drop,
    postponed_drop,
    ran_drop,
    run_tool,
)

pytestmark = pytest.mark.slow
MS = timedelta(milliseconds=1)


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with log_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


async def _today(rig: ApiRig) -> date:
    async with rig.engine.connect() as conn:
        return addis_date(await db_now_ms(conn))


def _due(day: date) -> datetime:
    """The first moment the day may be published: its end + 5 min, plus 1 ms."""
    return addis_day_bounds(day)[1] + PUBLISH_DELAY + MS


async def _ended_at(clean_db: DbUrls, drop: uuid.UUID, at: datetime) -> None:
    """A closed drop that ended at `at` instead (its start, deadline and award moved with it). `closed_at`
    isn't hashed, so the chain still verifies; this pins a test to a day of its own (a run across Addis
    midnight can't split its drops: review C6). The time floor moves up with the start when the new start is
    later (0020's `drops_time_floor_after_start`: before noon Addis time, noon is still ahead)."""
    params = {"d": drop, "at": at, "s": at - timedelta(seconds=1)}
    await superuser_sql(
        clean_db.admin,
        "UPDATE drops SET started_at = :s, deadline_at = :at, closed_at = :at, "
        "time_floor_at = greatest(time_floor_at, :s) WHERE id = :d AND closed_at IS NOT NULL",
        params,
    )
    await superuser_sql(clean_db.admin, "UPDATE awards SET closed_at = :at WHERE drop_id = :d", params)


def _noon(day: date) -> datetime:
    return addis_day_bounds(day)[0] + timedelta(hours=12)


async def _cancel_day(rig: ApiRig, drop: uuid.UUID) -> date:
    async with rig.engine.connect() as conn:
        at = (
            await conn.execute(
                text("SELECT min(at) FROM audit_log WHERE action = 'drop.cancelled' AND entity_id = :d"),
                {"d": drop},
            )
        ).scalar_one()
    return addis_date(at)


async def _get(rig: ApiRig, day: date) -> dict[str, Any]:
    resp = await rig.client.get(f"/v1/public/hash/daily/{day.isoformat()}")
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


async def _last_csv_hash(rig: ApiRig, drop: str) -> str:
    rows = (await rig.client.get(f"/v1/public/drops/{drop}/log.csv")).text.strip().split("\r\n")
    return rows[-1].split(",")[-1]


async def test_root_reproducible_from_final_hashes(rig: ApiRig, clean_db: DbUrls, tmp_path: Path) -> None:
    awarded = await ran_drop(rig, bidders=3, bids=5)
    no_winner = await no_winner_drop(rig)
    cancelled = await cancelled_live_drop(rig, bids=3)
    postponed, _ = await postponed_drop(rig)
    today = await _cancel_day(rig, cancelled.drop_id)  # the one end time a test can't move (it's audited)
    for drop in (awarded.drop_id, no_winner):
        await _ended_at(clean_db, drop, _noon(today))
    tomorrow_drop = await no_winner_drop(rig)
    await _ended_at(clean_db, tomorrow_drop, addis_day_bounds(today)[1])  # 00:00:00.000 the next day

    run = await publish_daily_roots(rig.engine, now=_due(today))
    assert run.published == (today,) and run.bad_drops == ()
    assert (run.waiting, run.reason) == (today + timedelta(days=1), "the day isn't over")

    body = await _get(rig, today)
    drops = body["drops"]
    assert isinstance(drops, list)
    finals = [d["finalHash"] for d in drops]
    # (a) the root recomputes from the listed final hashes, which are listed in the order hashed
    assert body["rootHash"] == daily_root(finals) and finals == sorted(finals)
    assert {d["dropId"] for d in drops} == {str(awarded.drop_id), str(no_winner), str(cancelled.drop_id)}
    assert str(postponed) not in {d["dropId"] for d in drops} and str(tomorrow_drop) not in str(drops)
    statuses = {d["dropId"]: d["status"] for d in drops}
    assert statuses == {
        str(awarded.drop_id): "AWARDED",
        str(no_winner): "NO_WINNER",
        str(cancelled.drop_id): "CANCELLED",
    }
    # (b) each final hash is that drop's result and the last row of its log
    for d in drops:
        result = (await rig.client.get(f"/v1/drops/{d['dropId']}/result")).json()
        assert d["finalHash"] == result["finalHash"] == await _last_csv_hash(rig, d["dropId"])
        assert d["finalHash"] == await head_hash(rig, uuid.UUID(d["dropId"]))
        assert addis_date(datetime.fromisoformat(d["endedAt"])) == today
    # (c) the standalone checker, and one edited hash
    (tmp_path / "root.json").write_text(json.dumps(body), encoding="utf-8")
    ok = run_tool(VERIFY_ROOT, tmp_path, ["root.json"])
    assert ok.returncode == 0 and ok.stdout.strip() == f"OK 3 drops, root {body['rootHash']}"
    forged = dict(body, drops=[dict(drops[0], finalHash="0" * 64), *drops[1:]])
    (tmp_path / "root.json").write_text(json.dumps(forged), encoding="utf-8")
    bad = run_tool(VERIFY_ROOT, tmp_path, ["root.json"])
    assert bad.returncode == 1 and bad.stdout.startswith("FAIL:")


async def test_midnight_boundary(rig: ApiRig, clean_db: DbUrls) -> None:
    day = await _today(rig) - timedelta(days=3)
    _, end = addis_day_bounds(day)
    before, after = await no_winner_drop(rig), await no_winner_drop(rig)
    await _ended_at(clean_db, before, end - MS)  # 23:59:59.999 Addis = 20:59:59.999 UTC
    await _ended_at(clean_db, after, end)  # 00:00:00.000 the next day = 21:00:00.000 UTC
    assert end.astimezone().utcoffset() is not None and iso_ms(end).endswith("T21:00:00.000Z")
    run = await publish_daily_roots(rig.engine, now=_due(day + timedelta(days=1)))
    assert run.published == (day, day + timedelta(days=1))
    first, second = await _get(rig, day), await _get(rig, day + timedelta(days=1))
    assert [d["dropId"] for d in first["drops"]] == [str(before)]
    assert [d["dropId"] for d in second["drops"]] == [str(after)]


async def test_publish_waits_for_an_overdue_live_drop(rig: ApiRig, clean_db: DbUrls) -> None:
    today = await _today(rig)
    ran = await ran_drop(rig, bidders=2, bids=2, finish=False)  # LIVE, its deadline 10 min away
    first = await no_winner_drop(rig)  # gives the day something that ended
    await _ended_at(clean_db, first, _noon(today))
    async with rig.engine.begin() as conn:  # its deadline before the day's end: it will close into today
        await conn.execute(
            text("UPDATE drops SET deadline_at = least(deadline_at, :cap) WHERE id = :d"),
            {"d": ran.drop_id, "cap": addis_day_bounds(today)[1] - MS},
        )
    run = await publish_daily_roots(rig.engine, now=_due(today))
    assert (run.published, run.waiting, run.reason) == ((), today, "a LIVE drop is due to end in it")
    assert (await rig.client.get(f"/v1/public/hash/daily/{today.isoformat()}")).status_code == 404

    async with rig.engine.begin() as conn:  # the drop's clock runs out now (inside today, even at midnight)
        await conn.execute(
            text(
                "UPDATE drops SET deadline_at = least(date_trunc('milliseconds', clock_timestamp()), :cap) "
                "WHERE id = :d"
            ),
            {"d": ran.drop_id, "cap": addis_day_bounds(today)[1] - MS},
        )
    assert await close(rig, ran.drop_id) == "AWARDED"
    run = await publish_daily_roots(rig.engine, now=_due(today))
    assert run.published == (today,)
    listed = {d["dropId"] for d in (await _get(rig, today))["drops"]}
    assert listed == {str(first), str(ran.drop_id)}


async def test_publish_is_once_and_append_only(rig: ApiRig, clean_db: DbUrls) -> None:
    today = await _today(rig)
    await _ended_at(clean_db, await no_winner_drop(rig), _noon(today))
    assert (await publish_daily_roots(rig.engine, now=_due(today))).published == (today,)
    body = await _get(rig, today)
    again = await publish_daily_roots(rig.engine, now=_due(today) + timedelta(hours=1))
    assert again.published == () and await _get(rig, today) == body
    for sql in (
        "UPDATE daily_roots SET drop_count = 9",
        "DELETE FROM daily_root_drops",
        "DELETE FROM daily_roots",
    ):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with rig.engine.begin() as conn:
                await conn.execute(text(sql))
    from sqlalchemy.ext.asyncio import create_async_engine

    migrator = create_async_engine(clean_db.migrator)
    try:
        for sql in (
            "UPDATE daily_roots SET drop_count = 9",
            "DELETE FROM daily_root_drops",
            "TRUNCATE daily_roots CASCADE",
        ):
            with pytest.raises(DBAPIError, match="append-only"):
                async with migrator.begin() as conn:
                    await conn.execute(text(sql))
    finally:
        await migrator.dispose()


async def test_broken_chain_is_not_published(rig: ApiRig, clean_db: DbUrls) -> None:
    today = await _today(rig)
    ran = await ran_drop(rig, bidders=2, bids=3)
    await _ended_at(clean_db, ran.drop_id, _noon(today))
    await superuser_sql(
        clean_db.admin,
        "UPDATE bids SET handle = 'Forged_1' WHERE drop_id = :d AND seq = 2",
        {"d": ran.drop_id},
    )
    alerts: list[str] = []
    run = await publish_daily_roots(rig.engine, now=_due(today), alert=alerts.append)  # 00:05: a warning only
    assert (run.published, run.waiting, run.bad_drops) == ((), today, (str(ran.drop_id),))
    assert alerts == []
    hourly = addis_day_bounds(today)[1] + timedelta(hours=1) + MS  # the run in the first 5 minutes of an hour
    run = await publish_daily_roots(rig.engine, now=hourly, alert=alerts.append)
    assert alerts == [f"daily root {today.isoformat()} not published: a drop's chain doesn't verify"]
    assert (await rig.client.get(f"/v1/public/hash/daily/{today.isoformat()}")).status_code == 404


async def test_empty_day_root_and_days_in_order(rig: ApiRig, clean_db: DbUrls) -> None:
    day = await _today(rig) - timedelta(days=5)
    a, b = await no_winner_drop(rig), await no_winner_drop(rig)
    await _ended_at(clean_db, a, addis_day_bounds(day)[0] + timedelta(hours=12))
    await _ended_at(clean_db, b, addis_day_bounds(day + timedelta(days=2))[0] + timedelta(hours=1))
    one = await publish_daily_roots(rig.engine, now=_due(day + timedelta(days=2)), max_days=1)  # a short run
    assert one.published == (day,) and one.reason == "the run's day limit"
    rest = await publish_daily_roots(rig.engine, now=_due(day + timedelta(days=2)))
    assert rest.published == (day + timedelta(days=1), day + timedelta(days=2))
    empty = await _get(rig, day + timedelta(days=1))
    assert (empty["rootHash"], empty["drops"]) == (EMPTY_DAY_ROOT, [])


async def test_unpublished_and_bad_dates(rig: ApiRig) -> None:
    today = await _today(rig)
    for day in (today, today + timedelta(days=1), date(2026, 1, 1)):
        resp = await rig.client.get(f"/v1/public/hash/daily/{day.isoformat()}")
        assert (resp.status_code, resp.json()["code"]) == (404, "NOT_FOUND")
    for raw in ("2026-02-30", "20261201", "1700000000", "2026-1-01", "2026-01-01T00:00"):
        resp = await rig.client.get(f"/v1/public/hash/daily/{raw}")
        assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION"), raw


async def test_nothing_ended_nothing_published(rig: ApiRig) -> None:
    await live_drop(rig.engine)
    run = await publish_daily_roots(rig.engine)
    assert (run.published, run.reason) == ((), "no drop has ended yet")


async def test_an_open_transaction_from_the_day_holds_it(rig: ApiRig, clean_db: DbUrls) -> None:
    """Review C1: a cancel, resume or start that read its clock inside the day may commit after 00:05. While a
    transaction of the app role that began before the day's end is open, the day waits."""
    today = await _today(rig)
    await _ended_at(clean_db, await no_winner_drop(rig), _noon(today))
    async with rig.engine.connect() as other:
        await other.execute(text("SELECT 1"))  # a transaction is open on this connection now (before the end)
        run = await publish_daily_roots(rig.engine, now=_due(today))
        assert (run.published, run.reason) == ((), "a transaction from before the day's end is still open")
        await other.commit()
    assert (await publish_daily_roots(rig.engine, now=_due(today))).published == (today,)


async def test_another_run_holds_the_lock(rig: ApiRig, clean_db: DbUrls) -> None:
    today = await _today(rig)
    await _ended_at(clean_db, await no_winner_drop(rig), _noon(today))
    async with rig.engine.begin() as other:
        await other.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": DAILY_ROOT_LOCK})
        run = await publish_daily_roots(rig.engine, now=_due(today))
        assert (run.published, run.reason) == ((), "another run holds the lock")
    assert (await publish_daily_roots(rig.engine, now=_due(today))).published == (today,)


async def test_on_the_db_clock_today_isnt_over(rig: ApiRig) -> None:
    await no_winner_drop(rig)
    run = await publish_daily_roots(
        rig.engine
    )  # the DB clock: the drop's day is today (or yesterday at 00:0x)
    if run.published:  # only when the test runs in the first minutes of an Addis day
        assert run.published == (await _today(rig) - timedelta(days=1),)
    else:
        assert (run.waiting, run.reason) == (await _today(rig), "the day isn't over")


async def test_a_blocked_day_warns_and_alerts_hourly(rig: ApiRig, clean_db: DbUrls) -> None:
    today = await _today(rig)
    await _ended_at(clean_db, await no_winner_drop(rig), _noon(today))
    live = await live_drop(rig.engine)
    async with rig.engine.begin() as conn:
        await conn.execute(
            text("UPDATE drops SET deadline_at = least(deadline_at, :at) WHERE id = :d"),
            {"d": live, "at": addis_day_bounds(today)[1] - MS},
        )
    alerts: list[str] = []
    run = await publish_daily_roots(rig.engine, now=_due(today), alert=alerts.append)
    assert (run.reason, run.blocking, alerts) == ("a LIVE drop is due to end in it", (str(live),), [])
    late = (
        addis_day_bounds(today)[1] + PUBLISH_DELAY + timedelta(hours=1)
    )  # 22:05 UTC: late, but not on the hour
    await publish_daily_roots(rig.engine, now=late, alert=alerts.append)
    assert alerts == []
    on_the_hour = addis_day_bounds(today)[1] + timedelta(hours=2)
    await publish_daily_roots(rig.engine, now=on_the_hour, alert=alerts.append)
    assert alerts == [f"daily root {today.isoformat()} not published: a LIVE drop is due to end in it"]

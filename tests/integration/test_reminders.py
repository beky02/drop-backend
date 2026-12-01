"""B10 criterion 3: reminder jobs fire at the right times for 3 drops in different locales (the SMS sink is
snapshotted). B22c: one reminder, 15 minutes before (D1, O21: no 1-minute push), and none on a break or an
exclusion.

The fan-out takes `now` as an argument (production passes the DB clock once per tick), so the test steps a
virtual clock through each drop's windows instead of waiting 15 minutes; `test_reminders_on_the_db_clock` runs
the real tick on the real clock for the 15-minute reminder.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import to_ms
from app.core.hashchain import iso_ms
from app.modules.auth.interface import load_jwt_keys
from app.modules.drops.interface import lock_for_lifecycle, move_start
from app.modules.notifications.interface import (
    fan_out_reminders,
    postpone_notices,
    reminder_ref,
    send_due,
    tick,
)
from app.shared.db import create_engine, db_now_ms, tx
from app.shared.ids import uuid7
from tests._api import api_settings
from tests._bidders import make_bidders
from tests._claims import superuser_sql
from tests._db import DbUrls
from tests._drops import insert_drop, insert_product, move_status
from tests._keys import KeySet
from tests._notify import (
    assert_snapshot,
    config,
    mock_push,
    notification_rows,
    params_of,
    restrict,
    set_user,
    sink_messages,
    sink_sms,
)

pytestmark = pytest.mark.slow

MIN = timedelta(minutes=1)
PRODUCTS = (("Galaxy A17", "am"), ("LG TV 43", "en"), ("Tecno Spark", "om"))


@pytest.fixture
async def engine(clean_db: DbUrls) -> AsyncIterator[AsyncEngine]:
    eng = create_engine(clean_db.app, pool_size=8, max_overflow=0)
    yield eng
    await eng.dispose()


async def _drop(engine: AsyncEngine, name: str, start: datetime, status: str = "SCHEDULED") -> uuid.UUID:
    async with tx(engine) as conn:
        drop, _ = await insert_drop(
            conn, await insert_product(conn, name=name), status=status, start_at=start, entry_fee_santim=0
        )
    return drop


async def _people(
    engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, drop: uuid.UUID, index: int, locale: str
) -> list[uuid.UUID]:
    """Five registrants with fixed numbers and open ids (the snapshot must not change from run to run):
    0 all switches on, 1 push reminders off, 2 SMS off, 3 SUSPENDED, 4 a REFUNDED registration."""
    settings = api_settings(telebirr_keys, clean_db)
    keys = load_jwt_keys(telebirr_keys.jwt_private, telebirr_keys.jwt_public)
    people = await make_bidders(engine, keys, settings, drop, 5, balance_santim=0, prefix=f"R{index}")
    ids = [p.user_id for p in people]
    for n, user in enumerate(ids):
        await set_user(
            engine,
            user,
            locale=locale,
            msisdn=f"+2519{index:04d}{n:04d}",
            telebirr_open_id=f"open-{index}-{n}",
            reminders_enabled=n != 1,
            sms_reminders=n != 2,
        )
    await set_user(engine, ids[3], status="SUSPENDED")
    await superuser_sql(
        clean_db.admin,
        "UPDATE registrations SET status = 'REFUNDED' WHERE drop_id = :d AND user_id = :u",
        {"d": drop, "u": ids[4]},
    )
    return ids


async def test_reminders_at_the_right_times_snapshot(
    engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet
) -> None:
    async with engine.connect() as conn:
        base = await db_now_ms(conn) + 16 * MIN
    starts = [base + timedelta(seconds=i) for i in range(3)]
    drops = [await _drop(engine, name, start) for (name, _), start in zip(PRODUCTS, starts, strict=True)]
    for i, (drop, (_, locale)) in enumerate(zip(drops, PRODUCTS, strict=True)):
        await _people(engine, clean_db, telebirr_keys, drop, i, locale)
    probes = sorted(
        {
            start + offset
            for start in starts
            for offset in (
                -16 * MIN,
                -15 * MIN - timedelta(seconds=1),
                -15 * MIN,
                -15 * MIN + timedelta(seconds=1),
                -12 * MIN,
                -10 * MIN,
                -61 * timedelta(seconds=1),
                -MIN,
                -59 * timedelta(seconds=1),
                -timedelta(seconds=1),
                timedelta(0),
                MIN,
            )
        }
    )
    sms, push, cfg = sink_sms(), mock_push(), config(push=True)
    first: dict[tuple[uuid.UUID, str], datetime] = {}
    for now in probes:
        await fan_out_reminders(engine, cfg, now=now)
        for row in await notification_rows(engine):
            first.setdefault((row.drop_id, row.kind), now)
        await send_due(engine, sms, push, cfg, now=now)
    for drop, start in zip(drops, starts, strict=True):
        assert first[(drop, "REMINDER_15M")] == start - 15 * MIN  # exactly when its window opens
    rows = await notification_rows(engine)
    assert {r.kind for r in rows} == {"REMINDER_15M"}  # B22c D1: no 1-minute reminder
    assert len(rows) == len({(r.user_id, r.kind, r.channel) for r in rows})  # never twice
    assert {r.status for r in rows} == {"SENT"}
    async with engine.connect() as conn:
        marks = (await conn.execute(text("SELECT count(*) FROM notice_fanouts"))).scalar_one()
    assert marks == 3  # one fan-out per drop
    sent_sms = sorted(sink_messages(), key=lambda m: (m["to"], m["purpose"]))
    sent_push = sorted(
        ({"to": p.open_id, "title": p.title, "body": p.body} for p in push.sent),
        key=lambda m: (m["to"], m["body"]),
    )
    assert_snapshot("b10_reminders_sms.json", sent_sms)
    assert_snapshot("b10_reminders_push.json", sent_push)
    # who got what (the snapshot holds the same; this says why): per drop, SMS to registrants 0 and 1 (2
    # turned SMS off), push to 0 and 2 (1 turned reminders off); 3 is suspended, 4's registration refunded
    assert sorted((m["to"][-4:], m["purpose"]) for m in sent_sms) == sorted(
        [("0000", "REMINDER_15M"), ("0001", "REMINDER_15M")] * 3
    )
    assert sorted(p["to"][-2:] for p in sent_push) == sorted(["-0", "-2"] * 3)
    assert {m["locale"] for m in sent_sms} == {"am", "en"}  # om reads English until there is Oromo copy


async def test_reminders_on_the_db_clock(
    engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet
) -> None:
    async with engine.connect() as conn:
        far = await db_now_ms(conn) + 15 * MIN + timedelta(minutes=5)
    drop = await _drop(engine, "Galaxy A17", far)
    await _people(engine, clean_db, telebirr_keys, drop, 7, "en")
    # B13a: the drop becomes due only now that its people exist (it had 2 s for them), and the tick runs as
    # soon as it is due (it ran every 0.5 s against a 1 s window: under 2x). B22c: the 15-minute window (the
    # 1-minute one is gone), the same mechanism.
    async with tx(engine) as conn:
        start = (
            await conn.execute(
                text(
                    "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) + :m "
                    "+ interval '300 milliseconds' WHERE id = :d RETURNING start_at"
                ),
                {"m": 15 * MIN, "d": drop},
            )
        ).scalar_one()
    due = start - 15 * MIN
    sms, push, cfg = sink_sms(), mock_push(), config(push=True)
    for _ in range(200):  # until the 15-minute reminder is due on the DB clock
        async with engine.connect() as conn:
            if await db_now_ms(conn) >= due:
                break
        await asyncio.sleep(0.01)
    for _ in range(12):  # the worker's tick, at once and then faster (0.5 s instead of 5 s)
        await tick(engine, sms, push, cfg)
        if await notification_rows(engine, kind="REMINDER_15M"):
            break
        await asyncio.sleep(0.5)
    rows = await notification_rows(engine, kind="REMINDER_15M")
    assert rows, "the 15-minute reminder never fired"
    print(f"\nB13a: the reminder {max(r.created_at for r in rows) - due} after it was due")  # noqa: T201
    for row in rows:
        assert due <= row.created_at <= due + timedelta(seconds=1)
    assert await notification_rows(engine, kind="REMINDER_1M") == []  # B22c D1


async def test_late_window_skipped(engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet) -> None:
    async with engine.connect() as conn:
        base = await db_now_ms(conn) + 30 * MIN
    late = await _drop(engine, "Galaxy A17", base)
    too_late = await _drop(engine, "LG TV 43", base - 5 * MIN)
    for i, drop in enumerate((late, too_late)):
        await _people(engine, clean_db, telebirr_keys, drop, 10 + i, "en")
    # the worker was down until now: `late` is still in its 15-minute window, `too_late` is past its own
    await fan_out_reminders(engine, config(), now=base - 10 * MIN - timedelta(seconds=1))
    assert await notification_rows(engine, drop_id=late, kind="REMINDER_15M")
    assert await notification_rows(engine, drop_id=too_late) == []  # never sent late


async def test_postponed_drop_no_reminders(
    engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet
) -> None:
    async with engine.connect() as conn:
        start = await db_now_ms(conn) + 16 * MIN
    drop = await _drop(engine, "Galaxy A17", start)
    await _people(engine, clean_db, telebirr_keys, drop, 20, "am")
    await superuser_sql(clean_db.admin, "UPDATE drops SET status = 'POSTPONED' WHERE id = :d", {"d": drop})
    await fan_out_reminders(engine, config(), now=start - 15 * MIN)
    await fan_out_reminders(engine, config(), now=start - MIN)
    assert await notification_rows(engine) == []


async def test_postponed_drop_gets_a_reminder_for_its_new_start(
    engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet
) -> None:
    """B25 (plan D3, D4): a drop postponed after its 15-minute fan-out gets one again before its new start,
    with its own SMS rows and DROP_STARTING rows (a per-start mark and reference); a re-run writes nothing
    twice. The old start's rows and mark stay. The postpone is the drops writer the admin route uses, under
    the lock."""
    async with engine.connect() as conn:
        first = await db_now_ms(conn) + 16 * MIN
    drop = await _drop(engine, "Galaxy A17", first)
    ids = await _people(engine, clean_db, telebirr_keys, drop, 40, "en")
    await fan_out_reminders(engine, config(), now=first - 15 * MIN)  # the reminder for the first start
    later = first + 2 * 60 * MIN
    async with tx(engine) as conn:
        assert await lock_for_lifecycle(conn, drop) is not None
        assert await move_start(conn, drop, later, await db_now_ms(conn)) == first  # the admin's postpone
    for now in (later - 15 * MIN, later - 14 * MIN, later - 12 * MIN):  # the new window, twice more
        await fan_out_reminders(engine, config(), now=now)

    rows = await notification_rows(engine, drop_id=drop, kind="REMINDER_15M")
    new_ref = reminder_ref(drop, later, moved=True)
    assert new_ref not in (drop, reminder_ref(drop, first, moved=True))
    assert {r.ref_id for r in rows} == {drop, new_ref}  # the first start's rows keep the drop as their ref
    per_start = {
        ref: sorted((r.user_id, r.channel) for r in rows if r.ref_id == ref) for ref in (drop, new_ref)
    }
    assert per_start[drop] == per_start[new_ref]  # the same people, by the same switches, once each
    assert {r.user_id for r in rows if r.ref_id == drop} == set(ids[:3])  # 3 suspended, 4 refunded
    async with engine.connect() as conn:
        marks = (
            (
                await conn.execute(
                    text("SELECT start_at FROM notice_fanouts WHERE drop_id = :d ORDER BY start_at"),
                    {"d": drop},
                )
            )
            .scalars()
            .all()
        )
        starting = (
            await conn.execute(
                text(
                    "SELECT user_id, ref_id, params FROM inbox_notifications "
                    "WHERE drop_id = :d AND type = 'DROP_STARTING' ORDER BY created_at, user_id"
                ),
                {"d": drop},
            )
        ).all()
    assert list(marks) == [first, later]  # one fan-out per start
    by_ref = {ref: [params_of(r)["startAt"] for r in starting if r.ref_id == ref] for ref in (drop, new_ref)}
    assert set(by_ref[drop]) == {iso_ms(first)} and set(by_ref[new_ref]) == {iso_ms(later)}
    assert len(by_ref[drop]) == len(by_ref[new_ref]) == 3  # ACTIVE accounts with an ACTIVE registration


async def _move(engine: AsyncEngine, drop: uuid.UUID, start: datetime, *, tell: bool = False) -> None:
    """The admin's postpone as its approval writes it (the drop moved under its lock; `tell`: the notices)."""
    async with tx(engine) as conn:
        locked = await lock_for_lifecycle(conn, drop)
        assert locked is not None
        now = await db_now_ms(conn)
        await move_start(conn, drop, start, now)
        if tell:
            await postpone_notices(
                conn,
                drop,
                ref_id=uuid7(),
                start_at=start,
                previous_start_at=locked.start_at,
                now=now,
                push_available=False,
            )


async def test_the_old_starts_reminder_is_not_sent_after_a_postpone(
    engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet
) -> None:
    """B25 (security review MINOR 1): a reminder still PENDING for the start the drop had (an SMS outage, say)
    is skipped once an admin moved the start: never "starts in 15 min" for a drop that moved."""
    async with engine.connect() as conn:
        first = await db_now_ms(conn) + 16 * MIN
    drop = await _drop(engine, "Galaxy A17", first)
    await _people(engine, clean_db, telebirr_keys, drop, 50, "en")
    await fan_out_reminders(engine, config(), now=first - 15 * MIN)
    assert {r.status for r in await notification_rows(engine, drop_id=drop)} == {"PENDING"}
    await _move(engine, drop, first + 2 * 60 * MIN)
    sms, push = sink_sms(), mock_push()
    await send_due(engine, sms, push, config(), now=first - 14 * MIN)
    rows = await notification_rows(engine, drop_id=drop)
    assert {(r.status, r.skip_reason) for r in rows} == {("SKIPPED", "DROP_NOT_SCHEDULED")}
    assert sink_messages() == [] and not push.sent


async def test_a_postpone_sms_for_a_start_moved_again_or_a_cancelled_drop_is_not_sent(
    engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet
) -> None:
    """B25 (security review MINOR 2): an admin's postpone SMS goes only while the drop is still SCHEDULED at
    the start it names: after a second postpone only the second one goes; after a cancel none (its notice says
    what came back), never a stale "it isn't refunded"."""
    async with engine.connect() as conn:
        first = await db_now_ms(conn) + 3 * 60 * MIN
    drop = await _drop(engine, "Galaxy A17", first)
    await _people(engine, clean_db, telebirr_keys, drop, 60, "en")
    await _move(engine, drop, first + 60 * MIN, tell=True)
    await _move(engine, drop, first + 2 * 60 * MIN, tell=True)
    sms, push = sink_sms(), mock_push()
    async with engine.connect() as conn:
        now = await db_now_ms(conn)
    await send_due(engine, sms, push, config(push=False), now=now)
    rows = await notification_rows(engine, drop_id=drop, kind="POSTPONED")
    by_start = {(params_of(r)["startAt"], r.status, r.skip_reason) for r in rows}
    assert by_start == {
        (to_ms(first + 60 * MIN), "SKIPPED", "DROP_NOT_SCHEDULED"),
        (to_ms(first + 2 * 60 * MIN), "SENT", None),
    }
    assert len(sink_messages()) == 2  # registrants 0 and 1 (2 turned SMS off, 3 suspended, 4 refunded)

    cancelled = await _drop(engine, "LG TV 43", first)
    await _people(engine, clean_db, telebirr_keys, cancelled, 61, "en")
    await _move(engine, cancelled, first + 60 * MIN, tell=True)
    async with tx(engine) as conn:
        await move_status(conn, cancelled, "CANCELLED")
    async with engine.connect() as conn:
        now = await db_now_ms(conn)  # after the rows were queued: they are due
    await send_due(engine, sms, push, config(push=False), now=now)
    rows = await notification_rows(engine, drop_id=cancelled, kind="POSTPONED")
    assert rows and {(r.status, r.skip_reason) for r in rows} == {("SKIPPED", "DROP_NOT_SCHEDULED")}


async def test_opt_out_after_fan_out_is_respected(
    engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet
) -> None:
    async with engine.connect() as conn:
        start = await db_now_ms(conn) + 16 * MIN
    drop = await _drop(engine, "Galaxy A17", start)
    ids = await _people(engine, clean_db, telebirr_keys, drop, 30, "en")
    now = start - 15 * MIN
    await fan_out_reminders(engine, config(), now=now)
    await set_user(engine, ids[0], sms_reminders=False, locale="am")
    sms, push = sink_sms(), mock_push()
    await send_due(engine, sms, push, config(), now=now)
    row = (await notification_rows(engine, user_id=ids[0], channel="SMS"))[0]
    assert (row.status, row.skip_reason) == ("SKIPPED", "OPTED_OUT")
    [pushed] = [p for p in push.sent if p.open_id == "open-30-0"]
    assert "ደቂቃ" in pushed.body  # rendered in the locale the user has now (am), not the one at fan-out


async def test_a_failing_drop_does_not_stop_the_others(
    engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B22c (concurrency review MINOR 1): one drop's fan-out failing rolls back alone (its mark, its SMS rows,
    its DROP_STARTING), the next drop is still reminded, and the next tick in the window redoes the failed
    one."""
    from app.modules.notifications import inbox

    async with engine.connect() as conn:
        start = await db_now_ms(conn) + 16 * MIN
    broken = await _drop(engine, "Galaxy A17", start)
    fine = await _drop(engine, "LG TV 43", start + timedelta(seconds=1))
    for i, drop in enumerate((broken, fine)):
        await _people(engine, clean_db, telebirr_keys, drop, 50 + i, "en")
    real = inbox.starting_rows

    async def failing(conn: Any, drop_id: uuid.UUID, **kw: Any) -> int:
        if drop_id == broken:
            raise RuntimeError("boom")
        written: int = await real(conn, drop_id, **kw)
        return written

    monkeypatch.setattr(inbox, "starting_rows", failing)
    now = start - 15 * MIN + timedelta(seconds=1)
    await fan_out_reminders(engine, config(), now=now)
    assert await notification_rows(engine, drop_id=broken) == []  # rolled back with its mark
    assert await notification_rows(engine, drop_id=fine)
    monkeypatch.setattr(inbox, "starting_rows", real)
    await fan_out_reminders(engine, config(), now=now + timedelta(seconds=5))
    assert await notification_rows(engine, drop_id=broken)


async def test_a_break_after_the_fan_out_stops_the_reminder(
    engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet
) -> None:
    """B22c: a break or an exclusion taken after the reminder was queued stops it when it is sent."""
    async with engine.connect() as conn:
        start = await db_now_ms(conn) + 16 * MIN
    drop = await _drop(engine, "Galaxy A17", start)
    ids = await _people(engine, clean_db, telebirr_keys, drop, 40, "en")
    now = start - 15 * MIN
    await fan_out_reminders(engine, config(), now=now)
    stopped = {ids[0], ids[2]}  # 0 takes a break, 2 is excluded (both had rows queued)
    await restrict(clean_db.admin, ids[0], "break_until")
    await restrict(clean_db.admin, ids[2], "excluded_until")
    sms, push = sink_sms(), mock_push()
    result = await send_due(engine, sms, push, config(), now=now)
    rows = await notification_rows(engine, drop_id=drop)
    assert {(r.status, r.skip_reason) for r in rows if r.user_id in stopped} == {("SKIPPED", "OPTED_OUT")}
    assert {r.status for r in rows if r.user_id not in stopped} == {"SENT"}
    assert result.skipped == len([r for r in rows if r.user_id in stopped]) == 3  # 0's SMS and push, 2's push
    assert [m["to"] for m in sink_messages()] == ["+251900400001"]  # 1's SMS only (1 turned push off)

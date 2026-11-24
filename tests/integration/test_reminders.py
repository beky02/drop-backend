"""B10 criterion 3: reminder jobs fire at the right times for 3 drops in different locales (the SMS sink is
snapshotted).

The fan-out takes `now` as an argument (production passes the DB clock once per tick), so the test steps a
virtual clock through each drop's windows instead of waiting 15 minutes; `test_reminders_on_the_db_clock` runs
the real tick on the real clock for the 1-minute reminder.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.auth.interface import load_jwt_keys
from app.modules.notifications.interface import fan_out_reminders, send_due, tick
from app.shared.db import create_engine, db_now_ms, tx
from tests._api import api_settings
from tests._bidders import make_bidders
from tests._claims import superuser_sql
from tests._db import DbUrls
from tests._drops import insert_drop, insert_product
from tests._keys import KeySet
from tests._notify import (
    assert_snapshot,
    config,
    mock_push,
    notification_rows,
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
        assert first[(drop, "REMINDER_1M")] == start - MIN
    rows = await notification_rows(engine)
    assert len(rows) == len({(r.user_id, r.kind, r.channel) for r in rows})  # never twice
    assert {r.status for r in rows} == {"SENT"}
    async with engine.connect() as conn:
        marks = (await conn.execute(text("SELECT count(*) FROM notice_fanouts"))).scalar_one()
    assert marks == 6  # one fan-out per drop and reminder
    sent_sms = sorted(sink_messages(), key=lambda m: (m["to"], m["purpose"]))
    sent_push = sorted(
        ({"to": p.open_id, "title": p.title, "body": p.body} for p in push.sent),
        key=lambda m: (m["to"], m["body"]),
    )
    assert_snapshot("b10_reminders_sms.json", sent_sms)
    assert_snapshot("b10_reminders_push.json", sent_push)
    # who got what (the snapshot holds the same; this says why): per drop, SMS to registrants 0 and 1 for the
    # 15-minute reminder only (2 turned SMS off; the 1-minute one is push only), push to 0 and 2 for both
    # (1 turned reminders off); 3 is suspended and 4's registration was refunded
    assert sorted((m["to"][-4:], m["purpose"]) for m in sent_sms) == sorted(
        [("0000", "REMINDER_15M"), ("0001", "REMINDER_15M")] * 3
    )
    assert sorted(p["to"][-2:] for p in sent_push) == sorted(["-0", "-2"] * 6)
    assert {m["locale"] for m in sent_sms} == {"am", "en"}  # om reads English until there is Oromo copy


async def test_reminders_on_the_db_clock(
    engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet
) -> None:
    async with engine.connect() as conn:
        far = await db_now_ms(conn) + MIN + timedelta(minutes=5)
    drop = await _drop(engine, "Galaxy A17", far)
    await _people(engine, clean_db, telebirr_keys, drop, 7, "en")
    # B13a: the drop becomes due only now that its people exist (it had 2 s for them), and the tick runs as
    # soon as it is due (it ran every 0.5 s against a 1 s window: under 2x)
    async with tx(engine) as conn:
        start = (
            await conn.execute(
                text(
                    "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) + :m "
                    "+ interval '300 milliseconds' WHERE id = :d RETURNING start_at"
                ),
                {"m": MIN, "d": drop},
            )
        ).scalar_one()
    sms, push, cfg = sink_sms(), mock_push(), config(push=True)
    for _ in range(200):  # until the 1-minute reminder is due on the DB clock
        async with engine.connect() as conn:
            if await db_now_ms(conn) >= start - MIN:
                break
        await asyncio.sleep(0.01)
    for _ in range(12):  # the worker's tick, at once and then faster (0.5 s instead of 5 s)
        await tick(engine, sms, push, cfg)
        if await notification_rows(engine, kind="REMINDER_1M"):
            break
        await asyncio.sleep(0.5)
    rows = await notification_rows(engine, kind="REMINDER_1M")
    assert rows, "the 1-minute reminder never fired"
    print(f"\nB13a: the reminder {max(r.created_at for r in rows) - (start - MIN)} after it was due")  # noqa: T201
    for row in rows:
        assert start - MIN <= row.created_at <= start - MIN + timedelta(seconds=1)
    assert await notification_rows(engine, kind="REMINDER_15M") == []  # its window had closed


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

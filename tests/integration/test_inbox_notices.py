"""B22a: what the worker writes to the inbox (plan §5 criteria 4–7, 13): OUTBID from the committed bids (the
`inbox_outbid` pass), PRIZE_WAITING / WINNER_ANNOUNCED and DROP_CANCELLED from B10's `drops` events, and the
90-day purge. Rows are read whole: no phone number or mask in any of them. B22c (plan §4 criteria 4, 6, 8):
DROP_STARTING with the 15-minute reminder, and no DROP_STARTING, reminder or OUTBID on a break or an
exclusion.

Bids go through the real API (paid bidding ON). Old rows are made by the superuser with the triggers off,
never by waiting (B13a).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.core.fees import DEFAULT_LADDER_SANTIM
from app.core.hashchain import iso_ms
from app.modules.lifecycle.interface import close_due
from app.modules.notifications.interface import (
    fan_out_reminders,
    handle_drop_events,
    outbid_pass,
    purge_inbox,
)
from app.shared.db import db_now_ms, tx
from app.shared.ids import uuid7
from tests._api import ApiRig
from tests._bidders import Bidder, live_drop, make_bidders, post_bid
from tests._claims import awarded_drop, claims_rig, superuser_sql
from tests._db import DbUrls
from tests._drops import insert_drop, insert_product
from tests._keys import KeySet
from tests._notify import config, notification_rows, restrict, set_user, unrestrict

pytestmark = pytest.mark.slow

COLUMNS = ("id", "user_id", "drop_id", "type", "ref_id", "params", "seq", "created_at", "read_at")


@pytest.fixture
async def rig(
    request: pytest.FixtureRequest, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> AsyncIterator[ApiRig]:
    """`SAFER_PLAY_ENABLED` from an indirect parameter (B20c), else the rig's default (on)."""
    safer_play = bool(getattr(request, "param", True))
    async with claims_rig(clean_db, telebirr_keys, redis_url, safer_play_enabled=safer_play) as api:
        yield api


# B20c plan D2 (the owner, 29 Nov 2026): breaks and exclusions silence the nudges whatever the setting says
BOTH_SETTINGS = pytest.mark.parametrize("rig", [False, True], indirect=True, ids=["safer_off", "safer_on"])


async def _rows(rig: ApiRig, **where: Any) -> list[Any]:
    clauses = " AND ".join(f"{k} = :{k}" for k in where) or "true"
    async with rig.engine.connect() as conn:
        rows = list(
            await conn.execute(
                text(f"SELECT * FROM inbox_notifications WHERE {clauses} ORDER BY created_at, id"), where
            )
        )
    for r in rows:  # rule 11: the row holds what the contract shows, nothing else
        assert set(r._mapping) == set(COLUMNS)
        assert set(r.params) <= {"handle", "amountSantim", "nextFeeSantim", "startAt"}
    return rows


async def _bid(rig: ApiRig, who: Bidder, drop: uuid.UUID, number: int) -> None:
    resp = await post_bid(rig.client, who, drop, number)
    assert resp.status_code == 201, resp.text


async def _events(rig: ApiRig) -> int:
    async with rig.engine.connect() as conn:
        now = await db_now_ms(conn)
    return await handle_drop_events(rig.engine, config(), now=now)


def _one(rows: list[Any], user: uuid.UUID) -> Any:
    [row] = [r for r in rows if r.user_id == user]
    return row


# ---------------------------------------------------------------- OUTBID (plan D2, D7)
async def test_outbid_rows_follow_the_bids(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    a, b, c = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 3)
    await _bid(rig, a, drop, 1)
    await _bid(rig, b, drop, 1)
    first = await outbid_pass(rig.engine)
    assert (first.drops, first.written, first.failed) == (1, 1, 0)
    [row] = await _rows(rig, drop_id=drop)
    assert (row.user_id, row.type, row.ref_id, row.seq, row.read_at) == (a.user_id, "OUTBID", drop, 2, None)
    assert row.params == {"handle": b.handle, "nextFeeSantim": DEFAULT_LADDER_SANTIM[1]}

    await _bid(rig, c, drop, 1)  # c outbids b
    await _bid(rig, a, drop, 2)  # a outbids c
    await outbid_pass(rig.engine)
    rows = await _rows(rig, drop_id=drop)
    assert {r.user_id: r.seq for r in rows} == {a.user_id: 2, b.user_id: 3, c.user_id: 4}
    assert _one(rows, c.user_id).params == {"handle": a.handle, "nextFeeSantim": DEFAULT_LADDER_SANTIM[1]}

    await _bid(rig, b, drop, 2)  # b outbids a again: a's one row moves forward
    await outbid_pass(rig.engine)
    rows = await _rows(rig, drop_id=drop, user_id=a.user_id)
    assert len(rows) == 1
    assert (rows[0].id, rows[0].seq) == (row.id, 5)  # the same row, updated in place
    assert rows[0].params == {"handle": b.handle, "nextFeeSantim": DEFAULT_LADDER_SANTIM[2]}
    assert rows[0].created_at >= row.created_at


async def test_an_outbid_is_unread_again_after_a_read(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    a, b = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2)
    await _bid(rig, a, drop, 1)
    await _bid(rig, b, drop, 1)
    await outbid_pass(rig.engine)
    [row] = await _rows(rig, user_id=a.user_id)
    resp = await rig.client.post(
        "/v1/me/notifications/read", json={"ids": [str(row.id)]}, headers=a.headers()
    )
    assert resp.status_code == 204
    assert (await _rows(rig, user_id=a.user_id))[0].read_at is not None
    await _bid(rig, a, drop, 2)
    await _bid(rig, b, drop, 2)
    await outbid_pass(rig.engine)
    [again] = await _rows(rig, user_id=a.user_id)
    assert (again.id, again.seq, again.read_at) == (row.id, 4, None)
    assert again.created_at >= row.created_at


async def test_the_next_fee_is_null_with_no_bids_left(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine, ladder=(200, 300))
    a, b = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2)
    await _bid(rig, a, drop, 1)
    await _bid(rig, b, drop, 1)
    await _bid(rig, a, drop, 2)  # a's last bid
    await _bid(rig, b, drop, 2)
    await outbid_pass(rig.engine)
    rows = await _rows(rig, drop_id=drop)
    assert _one(rows, a.user_id).params == {"handle": b.handle, "nextFeeSantim": None}
    assert {r.user_id for r in rows} == {a.user_id}  # b leads; b's outbid at 3 was answered at 4


async def test_an_answered_outbid_is_not_written(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    a, b = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2)
    await _bid(rig, a, drop, 1)
    await _bid(rig, b, drop, 1)
    await _bid(rig, a, drop, 2)  # a answered before the pass
    await outbid_pass(rig.engine)
    [row] = await _rows(rig, drop_id=drop)
    assert (row.user_id, row.seq, row.params["handle"]) == (b.user_id, 3, a.handle)


async def test_no_outbid_once_the_drop_ended(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    a, b = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2)
    await _bid(rig, a, drop, 1)
    await _bid(rig, b, drop, 1)
    await rig.two_admins(drop, "cancel", reason="supplier could not deliver the product")
    result = await outbid_pass(rig.engine)
    assert (result.drops, result.written) == (0, 0)
    assert await _rows(rig, type="OUTBID") == []


async def test_a_pass_is_idempotent(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    a, b = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2)
    await _bid(rig, a, drop, 1)
    await _bid(rig, b, drop, 1)
    await outbid_pass(rig.engine)
    before = await _rows(rig)
    again = await outbid_pass(rig.engine)
    assert (again.drops, again.written) == (0, 0)  # nothing new: the drop isn't even read
    assert await _rows(rig) == before
    async with rig.engine.connect() as conn:
        progress = (
            await conn.execute(text("SELECT seq FROM inbox_outbid_progress WHERE drop_id = :d"), {"d": drop})
        ).scalar_one()
    assert progress == 2


async def test_a_pass_reads_a_drop_in_batches(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    a, b = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2)
    for n in (1, 2):
        await _bid(rig, a, drop, n)
        await _bid(rig, b, drop, n)
    await outbid_pass(rig.engine, batch=2)  # seq 1–2: a outbid by b at 2
    assert {(r.user_id, r.seq) for r in await _rows(rig)} == {(a.user_id, 2)}
    await outbid_pass(rig.engine, batch=2)  # seq 3–4 after seq 2: b outbid at 3, answered at 4; a at 4
    assert {(r.user_id, r.seq) for r in await _rows(rig)} == {(a.user_id, 4)}


@BOTH_SETTINGS
async def test_no_outbid_on_a_break_or_an_exclusion(rig: ApiRig, clean_db: DbUrls) -> None:
    """B22c (B22a NIT 9): checked when the row is written; the pass still moves past those bids, and a player
    back from a break gets the next OUTBID. With safer play on and off (B20c plan D2)."""
    drop = await live_drop(rig.engine)
    a, b, c = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 3)
    await _bid(rig, a, drop, 1)
    await _bid(rig, b, drop, 1)  # a outbid
    await _bid(rig, c, drop, 1)  # b outbid
    await restrict(clean_db.admin, a.user_id, "break_until")
    await restrict(clean_db.admin, b.user_id, "excluded_until")
    first = await outbid_pass(rig.engine)
    assert (first.drops, first.written, first.failed) == (1, 0, 0)
    assert await _rows(rig, drop_id=drop) == []
    await unrestrict(clean_db.admin, a.user_id)
    await _bid(rig, a, drop, 2)  # c outbid (and answered at 5, in the same pass: no row, B22a's rule)
    await _bid(rig, c, drop, 2)  # a outbid again, now off the break
    await outbid_pass(rig.engine)
    rows = await _rows(rig, drop_id=drop)
    assert {(r.user_id, r.seq) for r in rows} == {(a.user_id, 5)}  # nothing for seq 1–3


# ---------------------------------------------------------------- DROP_STARTING (B22c)
async def _scheduled(rig: ApiRig, start_in: timedelta = timedelta(minutes=16)) -> tuple[uuid.UUID, datetime]:
    async with tx(rig.engine) as conn:
        start = await db_now_ms(conn) + start_in
        return await insert_drop(conn, await insert_product(conn), start_at=start, entry_fee_santim=0)


async def _remind(rig: ApiRig, at: datetime) -> int:
    return await fan_out_reminders(rig.engine, config(), now=at)


async def test_drop_starting_goes_to_the_players_at_t15(rig: ApiRig, clean_db: DbUrls) -> None:
    drop, start = await _scheduled(rig)
    keen, quiet, refunded, suspended = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 4)
    [outsider] = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1, prefix="Out")
    await set_user(rig.engine, keen.user_id, sms_reminders=True)  # on by default since 0021 (B22e)
    await set_user(rig.engine, quiet.user_id, reminders_enabled=False, sms_reminders=False)
    await set_user(rig.engine, suspended.user_id, status="SUSPENDED")
    await superuser_sql(
        clean_db.admin,
        "UPDATE registrations SET status = 'REFUNDED' WHERE drop_id = :d AND user_id = :u",
        {"d": drop, "u": refunded.user_id},
    )
    await _remind(rig, start - timedelta(minutes=15, seconds=1))  # not yet
    assert await _rows(rig) == []
    await _remind(rig, start - timedelta(minutes=15))
    rows = await _rows(rig, type="DROP_STARTING")
    # every ACTIVE player, whatever their switches (D4: in-app); not the refunded one, a suspended account (as
    # no SMS: security review MINOR 1), nor an outsider
    assert {r.user_id for r in rows} == {keen.user_id, quiet.user_id}
    assert {(r.drop_id, r.ref_id, r.seq, r.read_at) for r in rows} == {(drop, drop, None, None)}
    assert [r.params for r in rows] == [{"startAt": iso_ms(start)}] * 2
    assert outsider.user_id not in {r.user_id for r in await _rows(rig)}
    # the same fan-out: keen's reminder SMS is queued with it, quiet's isn't (D2: the switch)
    sms = await notification_rows(rig.engine, drop_id=drop, kind="REMINDER_15M", channel="SMS")
    assert {r.user_id for r in sms} == {keen.user_id}
    inbox = (await rig.client.get("/v1/me/notifications", headers=keen.headers())).json()
    [item] = inbox["items"]
    assert (item["type"], item["dropId"]) == ("DROP_STARTING", str(drop))
    assert item["params"] == {"startAt": iso_ms(start)}


async def test_drop_starting_once_and_not_for_a_missed_window(rig: ApiRig, clean_db: DbUrls) -> None:
    drop, start = await _scheduled(rig)
    [a] = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1)
    late, late_start = await _scheduled(rig, timedelta(minutes=30))
    [b] = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, late, 1, prefix="Late")
    gone, gone_start = await _scheduled(rig, timedelta(minutes=17))
    [c] = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, gone, 1, prefix="Gone")
    await superuser_sql(clean_db.admin, "UPDATE drops SET status = 'POSTPONED' WHERE id = :d", {"d": gone})
    at = start - timedelta(minutes=15)
    await _remind(rig, at)
    await _remind(rig, at + timedelta(seconds=5))  # the next tick: the fan-out is marked
    await _remind(rig, gone_start - timedelta(minutes=15))  # no longer SCHEDULED
    await _remind(rig, late_start - timedelta(minutes=10))  # the worker was down: its window has closed
    rows = await _rows(rig, type="DROP_STARTING")
    assert [(r.user_id, r.drop_id) for r in rows] == [(a.user_id, drop)]  # once; none for b or c
    assert {b.user_id, c.user_id}.isdisjoint({r.user_id for r in await notification_rows(rig.engine)})


@BOTH_SETTINGS
async def test_no_reminder_on_a_break_or_an_exclusion(rig: ApiRig, clean_db: DbUrls) -> None:
    """B22c: no SMS or push queued and no DROP_STARTING for a player on a break or excluded, whatever
    `SAFER_PLAY_ENABLED` says (B20c plan D2: run with it off and on)."""
    drop, start = await _scheduled(rig)
    free, resting, excluded = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 3)
    for who in (free, resting, excluded):
        await set_user(rig.engine, who.user_id, sms_reminders=True)
    await restrict(clean_db.admin, resting.user_id, "break_until")
    await restrict(clean_db.admin, excluded.user_id, "excluded_until")
    await _remind(rig, start - timedelta(minutes=15))
    assert {r.user_id for r in await notification_rows(rig.engine, drop_id=drop)} == {free.user_id}
    assert {r.user_id for r in await _rows(rig, drop_id=drop)} == {free.user_id}


# ---------------------------------------------------------------- results (plan D8)
async def test_result_notices_go_to_the_players_only(rig: ApiRig) -> None:
    won = await awarded_drop(rig, losers=2)
    [outsider] = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1, prefix="Out")
    hashed = won.winner.handle
    await set_user(rig.engine, won.winner.user_id, handle=f"Renamed_{str(uuid7())[-6:]}")  # after the bid
    await _events(rig)
    rows = await _rows(rig, drop_id=won.drop_id)
    by_user = {r.user_id: (r.type, r.params) for r in rows if r.type != "OUTBID"}
    assert by_user == {
        won.winner.user_id: ("PRIZE_WAITING", {}),
        **{loser.user_id: ("WINNER_ANNOUNCED", {"handle": hashed}) for loser in won.losers},
    }
    assert outsider.user_id not in {r.user_id for r in rows}
    await _events(rig)  # the event is read again until the cursor passes it: nothing twice
    assert len(await _rows(rig, drop_id=won.drop_id)) == len(rows)


async def test_no_winner_writes_no_inbox_row(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine, deadline_in=timedelta(minutes=-1), started_ago=timedelta(minutes=2))
    await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2)
    assert (await close_due(rig.engine, drop)).status == "NO_WINNER"
    await _events(rig)
    assert await _rows(rig) == []


# ---------------------------------------------------------------- cancel (plan D9, request 023)
async def _refunded(rig: ApiRig, who: Bidder, drop: uuid.UUID) -> int:
    resp = await rig.client.get(f"/v1/drops/{drop}/result", headers={"Authorization": f"Bearer {who.token}"})
    assert resp.status_code == 200, resp.text
    value = resp.json()["refundedSantim"]
    assert isinstance(value, int)
    return value


async def test_cancel_notice_carries_the_players_refund(rig: ApiRig) -> None:
    paid = await live_drop(rig.engine, entry_fee_santim=1000)
    a, b, idle = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, paid, 3, entry_fee_santim=1000)
    await _bid(rig, a, paid, 1)
    await _bid(rig, b, paid, 1)
    await _bid(rig, a, paid, 2)
    free = await live_drop(rig.engine)
    [quiet] = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, free, 1, prefix="Free")
    for drop in (paid, free):
        await rig.two_admins(drop, "cancel", reason="supplier could not deliver the product")
    await _events(rig)
    cancelled = await _rows(rig, type="DROP_CANCELLED")
    amounts = {r.user_id: r.params["amountSantim"] for r in cancelled}
    assert amounts == {
        a.user_id: await _refunded(rig, a, paid),
        b.user_id: await _refunded(rig, b, paid),
        idle.user_id: await _refunded(rig, idle, paid),
        quiet.user_id: await _refunded(rig, quiet, free),
    }
    assert amounts[a.user_id] > amounts[b.user_id] > amounts[idle.user_id] == 1000  # entry + their bid fees
    assert amounts[quiet.user_id] == 0  # a free entry with no bids: the notice still goes, with 0
    assert {(r.drop_id, r.ref_id) for r in cancelled if r.user_id == quiet.user_id} == {(free, free)}


# ---------------------------------------------------------------- the 90 days (plan D6)
async def test_the_purge_keeps_90_days(rig: ApiRig, clean_db: DbUrls) -> None:
    running = await live_drop(rig.engine)
    a, b = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, running, 2)
    await _bid(rig, a, running, 1)
    await _bid(rig, b, running, 1)
    await outbid_pass(rig.engine)
    ended, kept = uuid7(), uuid7()
    async with tx(rig.engine) as conn:
        for drop in (ended, kept):
            await conn.execute(
                text(
                    "INSERT INTO inbox_notifications (id, user_id, drop_id, type, ref_id) "
                    "VALUES (:id, :u, :d, 'PRIZE_WAITING', :d)"
                ),
                {"id": uuid7(), "u": a.user_id, "d": drop},
            )
        await conn.execute(
            text("INSERT INTO inbox_outbid_progress (drop_id, seq) VALUES (:d, 0)"), {"d": ended}
        )
    old = "interval '2161 hours'"  # past the 90 days (2160 h)
    await superuser_sql(
        clean_db.admin,
        f"UPDATE inbox_notifications SET created_at = created_at - {old} WHERE drop_id IN (:e, :r)",
        {"e": ended, "r": running},
    )
    await superuser_sql(
        clean_db.admin,
        f"UPDATE inbox_outbid_progress SET updated_at = updated_at - {old} WHERE drop_id IN (:e, :r)",
        {"e": ended, "r": running},
    )
    result = await purge_inbox(rig.engine, batch=1)
    assert (result.notices, result.progress) == (2, 1)  # the running drop's progress stays
    assert {r.drop_id for r in await _rows(rig)} == {kept}
    async with rig.engine.connect() as conn:
        left = await conn.execute(text("SELECT drop_id FROM inbox_outbid_progress"))
        assert {r.drop_id for r in left} == {running}

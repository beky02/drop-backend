"""B10 notifications beyond the reminders: results, refund notices, new-drop alerts (quiet hours, the weekly
cap), the `drops` topic read from the outbox table, and the sender (leases, retries, expiry).

New-drop alerts are marketing (no sends 23:00–07:00 Addis), so these tests pass a daytime `now` (the next
12:00 Addis) instead of the wall clock: they must not depend on when they run."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.core.limits import ADDIS_ABABA
from app.modules.lifecycle.interface import check_funding, close_due
from app.modules.notifications import repo as notify_repo
from app.modules.notifications.interface import handle_drop_events, send_due
from app.shared.db import db_now_ms, tx
from app.shared.outbox import DROPS_TOPIC, enqueue
from app.shared.ports import SmsUnavailable
from tests._api import ApiRig
from tests._bidders import live_drop, make_bidders
from tests._claims import awarded_drop, claims_rig, superuser_sql
from tests._db import DbUrls
from tests._drops import insert_drop, insert_product
from tests._keys import KeySet
from tests._notify import config, mock_push, notification_rows, params_of, set_user, sink_messages, sink_sms

pytestmark = pytest.mark.slow


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with claims_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


async def _now(rig: ApiRig) -> datetime:
    async with rig.engine.connect() as conn:
        return await db_now_ms(conn)


async def _daytime(rig: ApiRig) -> datetime:
    """The next 12:00 in Addis Ababa: outside the quiet hours, whenever the test runs."""
    local = (await _now(rig)).astimezone(ADDIS_ABABA)
    noon = local.replace(hour=12, minute=0, second=0, microsecond=0)
    return (noon if noon > local else noon + timedelta(days=1)).astimezone(UTC)


async def _events(rig: ApiRig, *, push: bool = True, lag_s: int = 300, now: datetime | None = None) -> int:
    return await handle_drop_events(
        rig.engine, config(push=push, lag_s=lag_s), now=now or await _daytime(rig)
    )


def _kinds(rows: list[Any]) -> set[tuple[uuid.UUID, str, str]]:
    return {(r.user_id, r.kind, r.channel) for r in rows}


# ---------------------------------------------------------------- results (plan D7)
async def test_result_notices_winner_and_losers(rig: ApiRig) -> None:
    won = await awarded_drop(rig, losers=2)
    keen, quiet = won.losers
    await set_user(rig.engine, won.winner.user_id, reminders_enabled=False, sms_reminders=False)
    await set_user(rig.engine, keen.user_id, sms_reminders=True)
    await set_user(rig.engine, quiet.user_id, reminders_enabled=False, sms_reminders=False)
    await _events(rig)
    rows = await notification_rows(rig.engine, drop_id=won.drop_id)
    assert _kinds(rows) == {
        (won.winner.user_id, "RESULT_WON", "PUSH"),  # a win always goes out
        (won.winner.user_id, "RESULT_WON", "SMS"),
        (keen.user_id, "RESULT_LOST", "PUSH"),
        (keen.user_id, "RESULT_LOST", "SMS"),
    }
    lost = next(r for r in rows if r.kind == "RESULT_LOST")
    assert params_of(lost) == {"product": "Galaxy A17", "winnerHandle": won.winner.handle}
    assert await _events(rig) == 0  # the event is read again until the cursor passes it: no second fan-out
    assert len(await notification_rows(rig.engine, drop_id=won.drop_id)) == 4


async def test_no_winner_notice(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine, deadline_in=timedelta(milliseconds=300))
    [member] = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1)
    await asyncio.sleep(0.4)
    assert (await close_due(rig.engine, drop)).status == "NO_WINNER"
    await _events(rig)
    assert _kinds(await notification_rows(rig.engine, drop_id=drop)) == {
        (member.user_id, "NO_WINNER", "PUSH")
    }


# ---------------------------------------------------------------- refunds: the amount is the ledger's
async def _ledger_refunds(rig: ApiRig, user_id: uuid.UUID) -> int:
    async with rig.engine.connect() as conn:
        return int(
            (
                await conn.execute(
                    text(
                        "SELECT coalesce(sum(amount_santim), 0) FROM ledger_entries WHERE user_id = :u "
                        "AND type IN ('ENTRY_FEE_REFUND','DROP_CANCEL_REFUND')"
                    ),
                    {"u": user_id},
                )
            ).scalar_one()
        )


async def test_postponed_refund_notice_amount_equals_ledger(rig: ApiRig) -> None:
    async with tx(rig.engine) as conn:
        drop, _ = await insert_drop(
            conn,
            await insert_product(conn),
            start_in=timedelta(minutes=20),
            entry_fee_santim=1000,
            min_registrations=5,
        )
    [paid] = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1, entry_fee_santim=1000)
    async with tx(rig.engine) as conn:
        assert (await check_funding(conn, drop)).detail == "POSTPONED"
    await _events(rig)
    rows = await notification_rows(rig.engine, drop_id=drop)
    assert _kinds(rows) == {(paid.user_id, "POSTPONED", "PUSH"), (paid.user_id, "POSTPONED", "SMS")}
    assert (
        {params_of(r)["refundSantim"] for r in rows} == {await _ledger_refunds(rig, paid.user_id)} == {1000}
    )


async def test_cancelled_refund_notice_amount_equals_ledger(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine, entry_fee_santim=1000)
    people = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2, entry_fee_santim=1000)
    from tests._bidders import post_bid

    assert (await post_bid(rig.client, people[0], drop, 1)).status_code == 201
    assert (await post_bid(rig.client, people[1], drop, 1)).status_code == 201
    assert (await post_bid(rig.client, people[0], drop, 2)).status_code == 201
    await rig.two_admins(drop, "cancel", reason="supplier could not deliver the product")
    await _events(rig)
    rows = await notification_rows(rig.engine, drop_id=drop, channel="SMS")
    amounts = {r.user_id: params_of(r)["refundSantim"] for r in rows}
    assert amounts == {p.user_id: await _ledger_refunds(rig, p.user_id) for p in people}
    assert amounts[people[0].user_id] > amounts[people[1].user_id] > 1000  # entry + their bid fees


async def test_free_drop_postponed_notice_by_prefs(rig: ApiRig) -> None:
    async with tx(rig.engine) as conn:
        drop, _ = await insert_drop(
            conn,
            await insert_product(conn),
            start_in=timedelta(minutes=20),
            entry_fee_santim=0,
            min_registrations=5,
        )
    a, b = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2)
    await set_user(rig.engine, b.user_id, reminders_enabled=False)
    async with tx(rig.engine) as conn:
        await check_funding(conn, drop)
    await _events(rig)
    assert _kinds(await notification_rows(rig.engine, drop_id=drop)) == {(a.user_id, "POSTPONED", "PUSH")}


async def test_join_and_limit_near_send_nothing(rig: ApiRig) -> None:
    """Plan D8: joined and limit near are in-app (the join's answer, the `you` event)."""
    async with tx(rig.engine) as conn:
        drop, _ = await insert_drop(conn, await insert_product(conn), start_in=timedelta(hours=3))
    await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2, entry_fee_santim=1000)
    await _events(rig)
    assert await notification_rows(rig.engine) == []


# ---------------------------------------------------------------- the outbox, not the channel
async def _published(rig: ApiRig, start_in: timedelta = timedelta(days=3), **kw: Any) -> uuid.UUID:
    async with tx(rig.engine) as conn:
        drop, start = await insert_drop(conn, await insert_product(conn, **kw), start_in=start_in)
        await enqueue(
            conn, DROPS_TOPIC, {"type": "drop.published", "dropId": str(drop), "startAt": start.isoformat()}
        )
    return drop


async def _fans(rig: ApiRig, n: int = 1, prefix: str = "Fan") -> list[uuid.UUID]:
    people = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, n, prefix=prefix)
    for p in people:
        await set_user(rig.engine, p.user_id, new_drop_alerts=True)
    return [p.user_id for p in people]


async def test_events_read_from_outbox_with_redis_down(rig: ApiRig) -> None:
    [fan] = await _fans(rig)
    drop = await _published(rig)
    async with rig.engine.connect() as conn:
        unpublished = (
            await conn.execute(
                text("SELECT count(*) FROM outbox WHERE topic = 'drops' AND published_at IS NULL")
            )
        ).scalar_one()
    assert unpublished == 1  # no relay ran: nothing went through Redis
    await _events(rig)
    assert _kinds(await notification_rows(rig.engine, drop_id=drop)) == {(fan, "NEW_DROP", "PUSH")}


async def test_cursor_never_skips_a_late_commit(rig: ApiRig) -> None:
    await _fans(rig)
    week = 7 * 86_400  # the events stay "young" for the first reads (a daytime `now` can be a day ahead)
    async with tx(rig.engine) as conn:
        early, start = await insert_drop(
            conn, await insert_product(conn), start_in=timedelta(days=3)
        )
    async with rig.engine.connect() as slow:  # holds the lower outbox id, uncommitted
        tx_slow = await slow.begin()
        await enqueue(
            slow, DROPS_TOPIC, {"type": "drop.published", "dropId": str(early), "startAt": start.isoformat()}
        )
        later = await _published(rig)  # a higher id, committed
        await _events(rig, lag_s=week)
        assert await notification_rows(rig.engine, drop_id=later)
        await tx_slow.commit()
    await _events(rig, lag_s=week)
    assert await notification_rows(rig.engine, drop_id=early)  # not skipped
    async with rig.engine.connect() as conn:
        cursor = (await conn.execute(text("SELECT outbox_id FROM notification_cursor"))).scalar_one()
    assert cursor == 0  # both rows are younger than the lag: they are re-read (and are no-ops)
    await _events(rig, lag_s=week, now=await _now(rig) + timedelta(days=8))
    async with rig.engine.connect() as conn:
        cursor = (await conn.execute(text("SELECT outbox_id FROM notification_cursor"))).scalar_one()
        top = (await conn.execute(text("SELECT max(id) FROM outbox WHERE topic = 'drops'"))).scalar_one()
    assert cursor == top


async def test_events_handled_once(rig: ApiRig) -> None:
    await _fans(rig, 3)
    drop = await _published(rig)
    first, second = await asyncio.gather(_events(rig), _events(rig))  # two ticks at once
    assert first + second == 3
    assert await _events(rig) == 0
    assert len(await notification_rows(rig.engine, drop_id=drop)) == 3


# ---------------------------------------------------------------- new-drop alerts (marketing)
async def test_new_drop_alert_opted_in_only(rig: ApiRig, clean_db: DbUrls) -> None:
    fan, off, on_break, excluded, suspended, old_consent = await _fans(rig, 6)
    await set_user(rig.engine, off, new_drop_alerts=False)
    await set_user(rig.engine, suspended, status="SUSPENDED")
    await set_user(rig.engine, old_consent, consent_version="2025-01-01")
    for user, column in ((on_break, "break_until"), (excluded, "excluded_until")):
        await superuser_sql(
            clean_db.admin,
            f"INSERT INTO user_limits (user_id, {column}) VALUES (:u, clock_timestamp() + interval '7 days') "
            f"ON CONFLICT (user_id) DO UPDATE SET {column} = EXCLUDED.{column}",
            {"u": user},
        )
    drop = await _published(rig)
    await _events(rig)
    assert _kinds(await notification_rows(rig.engine, drop_id=drop)) == {(fan, "NEW_DROP", "PUSH")}


async def test_new_drop_alert_by_sms_without_push(rig: ApiRig) -> None:
    [fan] = await _fans(rig)
    drop = await _published(rig)
    await _events(rig, push=False)
    [row] = await notification_rows(rig.engine, drop_id=drop)
    assert (row.user_id, row.channel, row.marketing) == (fan, "SMS", True)


async def test_quiet_hours_defer_to_0700_addis(rig: ApiRig) -> None:
    await _fans(rig)
    drop = await _published(rig, start_in=timedelta(days=3))
    today = (await _now(rig)).astimezone(ADDIS_ABABA).date()
    late_night = datetime(today.year, today.month, today.day, 23, 30, tzinfo=ADDIS_ABABA)
    await _events(rig, now=late_night)
    [row] = await notification_rows(rig.engine, drop_id=drop)
    release = (late_night + timedelta(days=1)).replace(hour=7, minute=0)
    assert row.not_before == release.astimezone(UTC)


async def test_weekly_cap_three(rig: ApiRig) -> None:
    [fan] = await _fans(rig)
    drops = [await _published(rig, name=f"Product {i}") for i in range(4)]
    await _events(rig)
    rows = await notification_rows(rig.engine, user_id=fan)
    assert [(r.drop_id, r.status, r.skip_reason) for r in rows] == [
        *((d, "PENDING", None) for d in drops[:3]),
        (drops[3], "SKIPPED", "CAP"),
    ]


async def test_alert_expires_at_start(rig: ApiRig) -> None:
    await _fans(rig)
    drop = await _published(rig, start_in=timedelta(days=3, hours=5))
    await _events(rig)
    [row] = await notification_rows(rig.engine, drop_id=drop)
    async with rig.engine.connect() as conn:
        start = (
            await conn.execute(text("SELECT start_at FROM drops WHERE id = :d"), {"d": drop})
        ).scalar_one()
    assert row.expires_at == start


async def test_reminders_ignore_quiet_hours(rig: ApiRig) -> None:
    from app.modules.notifications.interface import fan_out_reminders

    today = (await _now(rig)).astimezone(ADDIS_ABABA).date()
    start = datetime(today.year, today.month, today.day, 23, 45, tzinfo=ADDIS_ABABA) + timedelta(days=2)
    async with tx(rig.engine) as conn:
        drop, _ = await insert_drop(conn, await insert_product(conn), start_at=start.astimezone(UTC))
    await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1, entry_fee_santim=1000)
    now = start.astimezone(UTC) - timedelta(minutes=15)  # 23:30 Addis
    await fan_out_reminders(rig.engine, config(), now=now)
    rows = await notification_rows(rig.engine, drop_id=drop)
    assert rows and {r.not_before for r in rows} == {now}


# ---------------------------------------------------------------- the sender
async def _one_pending(rig: ApiRig) -> tuple[uuid.UUID, datetime]:
    """One SMS row (a new-drop alert without push) and when it is due."""
    await _fans(rig)
    drop = await _published(rig)
    await _events(rig, push=False)
    [row] = await notification_rows(rig.engine, drop_id=drop)
    return drop, row.not_before


async def test_sender_leases_then_sends(rig: ApiRig) -> None:
    drop, due = await _one_pending(rig)
    early = await send_due(
        rig.engine, sink_sms(), mock_push(), config(push=False), now=due - timedelta(seconds=1)
    )
    assert early.sent == 0  # not due yet
    result = await send_due(rig.engine, sink_sms(), mock_push(), config(push=False), now=due)
    assert (result.sent, result.retried) == (1, 0)
    [row] = await notification_rows(rig.engine, drop_id=drop)
    assert (row.status, row.provider_ref, row.tries, row.lease_until) == ("SENT", "sink-1", 1, None)
    [message] = sink_messages()
    assert message["purpose"] == "NEW_DROP" and "Galaxy A17" in message["text"]


async def test_crash_after_send_resends_after_lease(rig: ApiRig) -> None:
    drop, now = await _one_pending(rig)
    async with tx(rig.engine) as conn:  # a sender leased the row, sent, and died before recording it
        assert len(await notify_repo.claim_due(conn, now, now + timedelta(seconds=60), 10)) == 1
    sms = sink_sms()
    assert (await send_due(rig.engine, sms, mock_push(), config(push=False), now=now)).sent == 0  # leased
    later = now + timedelta(seconds=61)
    assert (await send_due(rig.engine, sms, mock_push(), config(push=False), now=later)).sent == 1
    [row] = await notification_rows(rig.engine, drop_id=drop)
    assert (row.status, row.tries) == ("SENT", 2)  # at least once: a repeat beats a loss


class _DownSms:
    async def send_sms(self, msisdn: str, text: str, *, purpose: str, locale: str) -> str:
        raise SmsUnavailable("down")

    async def aclose(self) -> None:
        return None


async def test_sms_down_retries_until_expiry_then_expired(rig: ApiRig) -> None:
    drop, now = await _one_pending(rig)
    first = await send_due(rig.engine, _DownSms(), mock_push(), config(push=False), now=now)
    assert (first.retried, first.errors) == (1, {"SmsUnavailable": 1})
    [row] = await notification_rows(rig.engine, drop_id=drop)
    assert row.status == "PENDING" and row.last_error == "SmsUnavailable" and row.lease_until is None
    final = await send_due(rig.engine, _DownSms(), mock_push(), config(push=False), now=row.expires_at)
    assert final.expired == 1
    [row] = await notification_rows(rig.engine, drop_id=drop)
    assert row.status == "EXPIRED"


async def test_reminder_for_a_drop_no_longer_scheduled_skipped(rig: ApiRig, clean_db: DbUrls) -> None:
    from app.modules.notifications.interface import fan_out_reminders

    now = await _now(rig)
    async with tx(rig.engine) as conn:
        drop, _ = await insert_drop(conn, await insert_product(conn), start_at=now + timedelta(minutes=14))
    await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1, entry_fee_santim=1000)
    await fan_out_reminders(rig.engine, config(), now=now)
    await superuser_sql(clean_db.admin, "UPDATE drops SET status = 'CANCELLED' WHERE id = :d", {"d": drop})
    await send_due(rig.engine, sink_sms(), mock_push(), config(), now=now)
    rows = await notification_rows(rig.engine, drop_id=drop)
    assert rows and {(r.status, r.skip_reason) for r in rows} == {("SKIPPED", "DROP_NOT_SCHEDULED")}

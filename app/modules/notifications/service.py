"""Notifications (PRD §5.4, TDD §2.4; B10 plan §2.2): queued in the database, sent by the worker.

One worker job, `tick`, every 5 s:

1. **Reminders.** SCHEDULED drops whose 15-minute or 1-minute window is open (`core.notices.due_reminders`)
   and whose fan-out isn't marked: mark it (`notice_fanouts`) and queue one row per ACTIVE registrant and
   channel.
2. **Drop events.** The `drops` topic **read from the outbox table** (never only the Redis channel): results
   on `drop.closed`, refund notices on `drop.postponed` / `drop.cancelled`, new-drop alerts on
   `drop.published`. Each fan-out is marked once, so re-reading an event is a no-op. The cursor moves only
   past rows older than `NOTIFY_CURSOR_LAG_S`: a bigserial id can commit after a higher one, and such a row
   is re-read until then.
3. **Send.** Due PENDING rows are leased (`FOR UPDATE SKIP LOCKED`, `lease_until`) and the lease committed;
   the SMS or push goes out **outside any transaction**; then SENT, a retry with backoff, or EXPIRED.

Rows hold no personal data (rule 11): no text, no number. The number and open id are read when sending, the
text is rendered then (the user's current locale), and the user's switches are checked again, so an opt-out
between queueing and sending is respected. Sending is at least once: a crash after a send and before SENT
sends it again once the lease runs out (a repeated reminder beats a lost one).

Claims queue `CLAIM_UNREACHABLE` through `queue` in their own transaction (commit first, send second).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.clock import from_ms, to_ms
from app.core.money import Santim
from app.core.notices import (
    MARKETING_WEEKLY_CAP,
    MARKETING_WINDOW_MS,
    PUSH_TITLE,
    REMINDER_KINDS,
    Prefs,
    channels,
    copy_locale,
    due_reminders,
    is_marketing,
    quiet_release_ms,
    reminder_expires_ms,
    render,
)
from app.modules.awards.interface import get_award
from app.modules.bids.interface import bids_for_refund
from app.modules.drops.interface import NoticeDrop, notice_info, starting_soon
from app.modules.limits.interface import restricted_user_ids
from app.modules.notifications import repo
from app.modules.outbox.interface import OutboxEvent, drops_events_after
from app.modules.registrations.interface import registrant_ids
from app.modules.users.interface import NotifyContact, alert_audience, handles_of, notification_contacts
from app.modules.wallet.interface import drop_refunds
from app.shared.db import db_now_ms, snapshot, tx
from app.shared.ids import uuid7
from app.shared.logging import get_logger
from app.shared.ports import PushPort, SmsPort

log = get_logger("notifications")

REMINDER_LEAD: Final = timedelta(minutes=15)
RESULT_TTL: Final = timedelta(days=1)
REFUND_TTL: Final = timedelta(days=2)
EVENT_BATCH: Final = 200
AUDIENCE_BATCH: Final = 500
MAX_TRIES: Final = 20
BACKOFF_FIRST_S: Final = 5
BACKOFF_MAX_S: Final = 300


@dataclass(frozen=True, slots=True)
class NotifyConfig:
    """What the worker (or a claim write) passes in, from settings."""

    push_available: bool
    consent_version: str
    support_phone: str = ""
    concurrency: int = 16
    batch: int = 200
    lease_s: int = 60
    cursor_lag_s: int = 300


@dataclass(frozen=True, slots=True)
class Notice:
    """One notice for one user, before channels are chosen. `params`: no personal data
    (`core.notices.render`). `ref_id` makes it unique per user and kind: the drop, or (CLAIM_UNREACHABLE) the
    round of calls."""

    user_id: uuid.UUID
    drop_id: uuid.UUID
    kind: str
    ref_id: uuid.UUID
    params: Mapping[str, Any]
    expires_at: datetime
    refund_santim: int = 0


def _params(row: Any) -> dict[str, Any]:
    raw = row.params
    value = raw if isinstance(raw, dict) else json.loads(raw)
    if not isinstance(value, dict):  # pragma: no cover - 0011 CHECK: params is an object
        raise TypeError("notification params must be an object")
    return value


def _prefs(contact: NotifyContact) -> Prefs:
    p = contact.preferences
    return Prefs(p.reminders_enabled, p.sms_reminders, p.new_drop_alerts)


# ---------------------------------------------------------------- queueing
async def queue(
    conn: AsyncConnection,
    notices: Sequence[Notice],
    *,
    now: datetime,
    push_available: bool,
    consent_version: str | None,
) -> int:
    """Queue notices in the caller's transaction: one row per allowed channel (§2.3), none for a user who
    isn't ACTIVE. Marketing (new-drop alerts) also needs the current consent and no break or exclusion, waits
    out the quiet hours and is SKIPPED (`CAP`) past 3 in 7 days. Returns the rows inserted."""
    if not notices:
        return 0
    users = {n.user_id for n in notices}
    contacts = await notification_contacts(conn, users, consent_version=consent_version or "")
    marketing_users = sorted({n.user_id for n in notices if is_marketing(n.kind)})
    counts: dict[uuid.UUID, int] = {}
    restricted: set[uuid.UUID] = set()
    if marketing_users:
        counts = await repo.marketing_counts(conn, marketing_users, from_ms(to_ms(now) - MARKETING_WINDOW_MS))
        restricted = await restricted_user_ids(conn, marketing_users, now)
    rows: list[repo.NewRow] = []
    for n in notices:
        contact = contacts.get(n.user_id)
        if contact is None or not contact.active:
            continue
        marketing = is_marketing(n.kind)
        if marketing and (not contact.consented or n.user_id in restricted):
            continue
        found = channels(
            n.kind, _prefs(contact), push_available=push_available, refund_santim=Santim(n.refund_santim)
        )
        not_before = from_ms(quiet_release_ms(to_ms(now))) if marketing else now
        if not found or not_before >= n.expires_at:
            continue
        skip = None
        if marketing:
            if counts.get(n.user_id, 0) >= MARKETING_WEEKLY_CAP:
                skip = "CAP"
            else:
                counts[n.user_id] = counts.get(n.user_id, 0) + 1
        rows += [
            repo.NewRow(
                uuid7(),
                n.user_id,
                n.drop_id,
                n.kind,
                channel,
                n.ref_id,
                dict(n.params),
                marketing,
                not_before,
                n.expires_at,
                skip,
            )
            for channel in found
        ]
    return await repo.insert_rows(conn, rows)


# ---------------------------------------------------------------- 1. reminders
async def fan_out_reminders(engine: AsyncEngine, config: NotifyConfig, *, now: datetime) -> int:
    """Queue the reminders due at `now` (the DB clock; tests pass a virtual one). One transaction per drop."""
    async with snapshot(engine) as conn:
        soon = await starting_soon(conn, now, REMINDER_LEAD)
        done = await repo.fanouts_done(conn, [drop_id for drop_id, _ in soon])
    queued = 0
    for drop_id, start_at in soon:
        for kind in due_reminders(to_ms(start_at), to_ms(now)):
            if (drop_id, kind) in done:
                continue
            async with tx(engine) as conn:
                queued += await _reminder(conn, config, drop_id, kind, start_at, now)
    return queued


async def _reminder(
    conn: AsyncConnection,
    config: NotifyConfig,
    drop_id: uuid.UUID,
    kind: str,
    start_at: datetime,
    now: datetime,
) -> int:
    if not await repo.mark_fanout(conn, drop_id, kind):
        return 0  # another tick did it
    info = (await notice_info(conn, [drop_id])).get(drop_id)
    if info is None or info.status != "SCHEDULED":
        return 0
    expires = from_ms(reminder_expires_ms(kind, to_ms(start_at)))
    users = await registrant_ids(conn, drop_id, status="ACTIVE")
    notices = [Notice(u, drop_id, kind, drop_id, {"product": info.product_name}, expires) for u in users]
    return await queue(
        conn, notices, now=now, push_available=config.push_available, consent_version=config.consent_version
    )


# ---------------------------------------------------------------- 2. drop events from the outbox
async def handle_drop_events(engine: AsyncEngine, config: NotifyConfig, *, now: datetime) -> int:
    """Read the `drops` topic after the cursor and fan out what each event needs. One transaction, under the
    cursor's row lock (one reader at a time). The cursor moves past the oldest events only: those created more
    than `cursor_lag_s` before `now`, in id order, so a late commit below a read id is still seen."""
    lag = timedelta(seconds=config.cursor_lag_s)
    async with tx(engine) as conn:
        cursor = await repo.lock_cursor(conn)
        events = await drops_events_after(conn, cursor, EVENT_BATCH)
        queued = 0
        for event in events:
            queued += await _handle(conn, config, event, now)
        settled = cursor
        for event in events:
            if event.created_at > now - lag:
                break
            settled = event.id
        if settled > cursor:
            await repo.set_cursor(conn, settled)
    return queued


async def _handle(conn: AsyncConnection, config: NotifyConfig, event: OutboxEvent, now: datetime) -> int:
    kind = event.payload.get("type")
    try:
        drop_id = uuid.UUID(str(event.payload["dropId"]))
    except (KeyError, ValueError):
        log.warning("notifications.bad_event", outbox_id=event.id)
        return 0
    if kind == "drop.published":
        return await _new_drop(conn, config, drop_id, now)
    if kind == "drop.closed":
        return await _result(conn, config, drop_id, str(event.payload.get("status")), now)
    if kind == "drop.postponed":
        return await _refunds(conn, config, drop_id, "POSTPONED", now)
    if kind == "drop.cancelled":
        return await _refunds(conn, config, drop_id, "CANCELLED", now)
    return 0


async def _drop_once(conn: AsyncConnection, drop_id: uuid.UUID, fanout: str) -> NoticeDrop | None:
    if not await repo.mark_fanout(conn, drop_id, fanout):
        return None
    return (await notice_info(conn, [drop_id])).get(drop_id)


async def _queue(
    conn: AsyncConnection, config: NotifyConfig, notices: Sequence[Notice], now: datetime
) -> int:
    return await queue(
        conn, notices, now=now, push_available=config.push_available, consent_version=config.consent_version
    )


async def _new_drop(conn: AsyncConnection, config: NotifyConfig, drop_id: uuid.UUID, now: datetime) -> int:
    info = await _drop_once(conn, drop_id, "NEW_DROP")
    if info is None or info.status != "SCHEDULED" or info.start_at <= now:
        return 0
    params = {
        "product": info.product_name,
        "startAt": to_ms(info.start_at),
        "entryFeeSantim": int(info.entry_fee_santim),
    }
    total, after = 0, None
    while ids := await alert_audience(
        conn, consent_version=config.consent_version, after=after, limit=AUDIENCE_BATCH
    ):
        notices = [Notice(u, drop_id, "NEW_DROP", drop_id, params, info.start_at) for u in ids]
        total += await _queue(conn, config, notices, now)
        after = ids[-1]
    return total


async def _result(
    conn: AsyncConnection, config: NotifyConfig, drop_id: uuid.UUID, status: str, now: datetime
) -> int:
    info = await _drop_once(conn, drop_id, "RESULT")
    if info is None:
        return 0
    users = await registrant_ids(conn, drop_id, status="ACTIVE")
    expires = now + RESULT_TTL
    product = {"product": info.product_name}
    award = await get_award(conn, drop_id) if status == "AWARDED" else None
    if award is None:
        notices = [Notice(u, drop_id, "NO_WINNER", drop_id, product, expires) for u in users]
        return await _queue(conn, config, notices, now)
    winner = award.winner_user_id
    handle = (await handles_of(conn, [winner])).get(winner, "")
    lost = {**product, "winnerHandle": handle}
    notices = [Notice(winner, drop_id, "RESULT_WON", drop_id, product, expires)]
    notices += [Notice(u, drop_id, "RESULT_LOST", drop_id, lost, expires) for u in users if u != winner]
    return await _queue(conn, config, notices, now)


async def _refunds(
    conn: AsyncConnection, config: NotifyConfig, drop_id: uuid.UUID, kind: str, now: datetime
) -> int:
    info = await _drop_once(conn, drop_id, kind)
    if info is None:
        return 0
    users = await registrant_ids(conn, drop_id, status="REFUNDED")
    bids = [b.id for b in await bids_for_refund(conn, drop_id)] if kind == "CANCELLED" else []
    amounts = await drop_refunds(conn, drop_id, users, bids)
    expires = now + REFUND_TTL
    notices = [
        Notice(
            u,
            drop_id,
            kind,
            drop_id,
            {"product": info.product_name, "refundSantim": int(amounts.get(u, 0))},
            expires,
            refund_santim=int(amounts.get(u, 0)),
        )
        for u in users
    ]
    return await _queue(conn, config, notices, now)


# ---------------------------------------------------------------- 3. sending
@dataclass
class SendResult:
    sent: int = 0
    retried: int = 0
    failed: int = 0
    skipped: int = 0
    expired: int = 0
    errors: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class _Job:
    row_id: uuid.UUID
    channel: str
    kind: str
    tries: int
    expires_at: datetime
    to: str = field(repr=False)  # the MSISDN or the open id: never logged
    text: str = field(repr=False)
    locale: str = "en"


def _backoff(tries: int) -> timedelta:
    return timedelta(seconds=min(BACKOFF_FIRST_S * 2 ** max(tries - 1, 0), BACKOFF_MAX_S))


async def send_due(
    engine: AsyncEngine, sms: SmsPort, push: PushPort, config: NotifyConfig, *, now: datetime
) -> SendResult:
    """Lease the due rows (committed), send them with `config.concurrency` at once and no transaction open,
    then record each outcome."""
    result = SendResult()
    lease_until = now + timedelta(seconds=config.lease_s)
    push_available = config.push_available and push.available
    async with tx(engine) as conn:
        rows = await repo.claim_due(conn, now, lease_until, config.batch)
        if not rows:
            return result
        contacts = await notification_contacts(
            conn, {r.user_id for r in rows}, consent_version=config.consent_version
        )
        drops = await notice_info(conn, {r.drop_id for r in rows if r.kind in REMINDER_KINDS})
        jobs: list[_Job] = []
        for r in rows:
            if r.expires_at <= now:
                await repo.finish(conn, r.id, "EXPIRED")
                result.expired += 1
                continue
            skip = _skip_reason(r, contacts.get(r.user_id), drops, push_available)
            if skip is not None:
                await repo.finish(conn, r.id, "SKIPPED", skip=skip)
                result.skipped += 1
                continue
            contact = contacts[r.user_id]
            jobs.append(
                _Job(
                    r.id,
                    str(r.channel),
                    str(r.kind),
                    int(r.tries) + 1,
                    r.expires_at,
                    contact.msisdn if r.channel == "SMS" else contact.open_id,
                    render(str(r.kind), contact.locale, _params(r), support_phone=config.support_phone),
                    copy_locale(contact.locale),
                )
            )
    if not jobs:
        return result
    gate = asyncio.Semaphore(config.concurrency)

    async def one(job: _Job) -> tuple[_Job, str | None, str | None]:
        async with gate:
            try:
                if job.channel == "SMS":
                    ref = await sms.send_sms(job.to, job.text, purpose=job.kind, locale=job.locale)
                else:
                    ref = await push.push(job.to, PUSH_TITLE, job.text)
            except Exception as exc:  # any failure is retried: nothing was confirmed sent
                return job, None, type(exc).__name__[:64]
            return job, ref, None

    outcomes = await asyncio.gather(*(one(j) for j in jobs))
    async with tx(engine) as conn:
        done_at = await db_now_ms(conn)
        for job, ref, error in outcomes:
            if ref is not None:
                await repo.mark_sent(conn, job.row_id, done_at, ref)
                result.sent += 1
                continue
            err = error or "Exception"
            result.errors[err] = result.errors.get(err, 0) + 1
            retry = done_at + _backoff(job.tries)
            if job.tries >= MAX_TRIES:
                await repo.finish(conn, job.row_id, "FAILED", error=err)
                result.failed += 1
            elif retry >= job.expires_at:
                await repo.finish(conn, job.row_id, "EXPIRED", error=err)
                result.expired += 1
            else:
                await repo.retry_at(conn, job.row_id, retry, err)
                result.retried += 1
    return result


def _skip_reason(
    row: Any, contact: NotifyContact | None, drops: Mapping[uuid.UUID, NoticeDrop], push_available: bool
) -> str | None:
    if contact is None or not contact.active:
        return "USER_INACTIVE"
    if row.kind in REMINDER_KINDS:
        info = drops.get(row.drop_id)
        if info is None or info.status != "SCHEDULED":
            return "DROP_NOT_SCHEDULED"
    if row.channel == "PUSH" and not push_available:
        return "NO_CHANNEL"
    if row.marketing and not contact.consented:
        return "OPTED_OUT"
    refund = _params(row).get("refundSantim", 0)
    allowed = channels(
        str(row.kind), _prefs(contact), push_available=push_available, refund_santim=Santim(int(refund))
    )
    return None if row.channel in allowed else "OPTED_OUT"


# ---------------------------------------------------------------- the worker's job
@dataclass(frozen=True, slots=True)
class TickResult:
    reminders: int
    events: int
    send: SendResult


async def tick(engine: AsyncEngine, sms: SmsPort, push: PushPort, config: NotifyConfig) -> TickResult:
    """Reminders, then drop events, then sending (each reads the DB clock when it starts)."""
    async with engine.connect() as conn:
        now = await db_now_ms(conn)
    reminders = await fan_out_reminders(engine, config, now=now)
    events = await handle_drop_events(engine, config, now=now)
    async with engine.connect() as conn:
        now = await db_now_ms(conn)
    sent = await send_due(engine, sms, push, config, now=now)
    return TickResult(reminders, events, sent)


async def queue_claim_notice(
    conn: AsyncConnection,
    *,
    user_id: uuid.UUID,
    drop_id: uuid.UUID,
    ref_id: uuid.UUID,
    product: str,
    now: datetime,
    expires_at: datetime,
    push_available: bool,
) -> int:
    """`CLAIM_UNREACHABLE` for the winner (G7), in the claim's transaction. `ref_id` names the round of calls,
    so a round sends it once."""
    notice = Notice(user_id, drop_id, "CLAIM_UNREACHABLE", ref_id, {"product": product}, expires_at)
    return await queue(conn, [notice], now=now, push_available=push_available, consent_version=None)

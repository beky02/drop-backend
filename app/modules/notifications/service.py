"""Notifications (PRD §5.4, TDD §2.4; B10 plan §2.2): queued in the database, sent by the worker.

Two worker jobs (`tick` runs all three steps, each isolated, for tests and tools):

1. **Reminders** (`notifications_tick`, every 5 s). SCHEDULED drops whose 15-minute window is open
   (`core.notices.due_reminders`; one reminder since B22c, O21) and whose fan-out isn't marked: mark it
   (`notice_fanouts`) and queue one row per ACTIVE registrant and channel, in inserts of `FANOUT_CHUNK` users,
   then (B22c) the inbox's DROP_STARTING rows, last. Nobody on a break or excluded gets either.
2. **Drop events** (same job). The `drops` topic **read from the outbox table** (never only the Redis
   channel): results on `drop.closed`, refund notices on `drop.cancelled` (and on `drop.postponed`, the old
   funding gate's: none since B25a, an event written before the deploy is still handled), new-drop alerts
   on `drop.published`. One reader at a time (the cursor row, `SKIP LOCKED`: a second tick skips the step),
   one transaction per event (a new-drop audience in several), and the cursor moves only past events that
   were handled and are older than `NOTIFY_CURSOR_LAG_S`, in id order: a bigserial id can commit after a
   higher one, and such a row is re-read until then; a failed event is retried by the next tick.
3. **Send** (`send_notifications`, every 5 s, its own job). Due PENDING rows are leased (`FOR UPDATE SKIP
   LOCKED`, `lease_until` and a `lease_token`) and the lease committed; the SMS or push goes out **outside
   any transaction**, `concurrency` at a time, each within a hard timeout, and each wave's outcomes are
   recorded at once (SENT, a retry with backoff, EXPIRED, or FAILED after `MAX_TRIES`), only by the lease
   holder. Settings keep a pass well inside its lease, so no row is sent twice by two passes. B16b: an SMS the
   provider may have taken (`SmsUnavailable.maybe_sent`: no answer, a 5xx, an answer it couldn't read) is
   FAILED at once (`MAYBE_SENT`), never sent again: each send is billed, and a misread answer would otherwise
   bill every notice `MAX_TRIES` times (security-privacy m1).

Rows hold no personal data (rule 11): no text, no number. The number and open id are read when sending, the
text is rendered then (the user's current locale), and the user's switches are checked again, so an opt-out
between queueing and sending is respected. Sending is at least once: a crash after a send and before SENT
sends it again once the lease runs out (at most one wave: a repeated reminder beats a lost one).

Claims queue `CLAIM_UNREACHABLE` through `queue` in their own transaction (commit first, send second).

B22c: a nudge (`core.notices.is_nudge`: a reminder, a new-drop alert) is never queued nor sent to a player on
a break or excluded (`limits.interface.restricted_user_ids`, checked when queued and again when sent, whatever
`SAFER_PLAY_ENABLED` says), nor written to their inbox (DROP_STARTING, and OUTBID in `inbox`).

B22a: a drop's result and cancel events also write the inbox's rows (`inbox.result_rows`, `inbox.cancel_rows`)
in the same transaction, after the fan-out mark, so they are written once per drop and retried with the event;
last, so their `createdAt` is just before the commit (`{all, upTo}` must not mark a row the client couldn't
have seen).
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
from app.core.money import Santim, require_int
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
    is_nudge,
    quiet_release_ms,
    reminder_expires_ms,
    render,
)
from app.modules.awards.interface import get_award
from app.modules.bids.interface import bids_for_refund
from app.modules.drops.interface import NoticeDrop, notice_info, starting_soon
from app.modules.limits.interface import restricted_user_ids
from app.modules.notifications import inbox, inbox_repo, repo
from app.modules.outbox.interface import OutboxEvent, drops_events_after
from app.modules.registrations.interface import registrant_ids
from app.modules.users.interface import NotifyContact, alert_audience, notification_contacts
from app.modules.wallet.interface import drop_refunds
from app.shared.db import db_now_ms, snapshot, tx
from app.shared.ids import uuid7
from app.shared.logging import get_logger
from app.shared.ports import PushPort, SmsPort, SmsUnavailable

log = get_logger("notifications")

REMINDER_LEAD: Final = timedelta(minutes=15)
_REMINDER_NS: Final = uuid.UUID("0193a2b5-25b0-7c00-8000-00000000b025")  # B25: a moved drop's reminder refs
POSTPONE_TTL: Final = timedelta(days=2)  # B25: the postpone SMS, at most until the new start
RESULT_TTL: Final = timedelta(days=1)
REFUND_TTL: Final = timedelta(days=2)
EVENT_BATCH: Final = 200
AUDIENCE_BATCH: Final = 500
FANOUT_CHUNK: Final = 500  # users per insert: each statement stays small (the jobs' statement timeout)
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
    send_timeout_s: float = 5.0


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
    isn't ACTIVE. A nudge (a reminder, a new-drop alert) needs no break or exclusion (B22c). Marketing
    (new-drop alerts) also needs the current consent, waits out the quiet hours and is SKIPPED (`CAP`) past 3
    in 7 days. Returns the rows inserted."""
    if not notices:
        return 0
    users = {n.user_id for n in notices}
    contacts = await notification_contacts(conn, users, consent_version=consent_version or "")
    marketing_users = sorted({n.user_id for n in notices if is_marketing(n.kind)})
    nudged = sorted({n.user_id for n in notices if is_nudge(n.kind)})
    counts: dict[uuid.UUID, int] = {}
    if marketing_users:
        counts = await repo.marketing_counts(conn, marketing_users, from_ms(to_ms(now) - MARKETING_WINDOW_MS))
    restricted = await restricted_user_ids(conn, nudged, now) if nudged else set()
    rows: list[repo.NewRow] = []
    for n in notices:
        contact = contacts.get(n.user_id)
        if contact is None or not contact.active:
            continue
        if is_nudge(n.kind) and n.user_id in restricted:
            continue
        marketing = is_marketing(n.kind)
        if marketing and not contact.consented:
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
    """Queue the reminders due at `now` (the DB clock; tests pass a virtual one). One transaction per drop; a
    drop that fails is logged (its error type) and tried again by the next tick while its window is open, and
    the other drops go on (B22c concurrency review MINOR 1)."""
    async with snapshot(engine) as conn:
        soon = await starting_soon(conn, now, REMINDER_LEAD)
        done = await repo.fanouts_done(conn, [drop_id for drop_id, _ in soon])
    queued = 0
    for drop_id, start_at in soon:
        for kind in due_reminders(to_ms(start_at), to_ms(now)):
            if (drop_id, kind, start_at) in done:  # B25: per start (a postponed drop's new start is new)
                continue
            try:
                async with tx(engine) as conn:
                    queued += await _reminder(conn, config, drop_id, kind, now)
            except Exception as exc:
                log.warning("notifications.reminder_failed", drop_id=str(drop_id), error=type(exc).__name__)
    return queued


async def _reminder(
    conn: AsyncConnection, config: NotifyConfig, drop_id: uuid.UUID, kind: str, now: datetime
) -> int:
    info = (await notice_info(conn, [drop_id])).get(drop_id)
    # the window on the row read in this transaction, not the scan's (B22c concurrency review NIT 2)
    if info is None or info.status != "SCHEDULED":
        return 0
    if kind not in due_reminders(to_ms(info.start_at), to_ms(now)):
        return 0
    if not await repo.mark_fanout(conn, drop_id, kind, info.start_at):
        return 0  # another tick did it
    expires = from_ms(reminder_expires_ms(kind, to_ms(info.start_at)))
    users = await registrant_ids(conn, drop_id, status="ACTIVE")
    players = await inbox.nudge_recipients(conn, users, now)  # B22c: an ACTIVE account, no break or exclusion
    ref = reminder_ref(drop_id, info.start_at, moved=info.postponed_from_start_at is not None)
    notices = [Notice(u, drop_id, kind, ref, {"product": info.product_name}, expires) for u in players]
    queued = await _queue(conn, config, notices, now)
    if kind == "REMINDER_15M":  # B22c: the inbox row last, so its `createdAt` is just before the commit
        await inbox.starting_rows(conn, drop_id, start_at=info.start_at, players=players, ref_id=ref)
    return queued


def reminder_ref(drop_id: uuid.UUID, start_at: datetime, *, moved: bool) -> uuid.UUID:
    """A reminder's reference (its SMS rows and its DROP_STARTING row): the drop, for a drop whose start never
    moved (as before B25); for a postponed drop, one per start (`uuid5` of the drop and the start's ms, as the
    claims' rounds): deterministic, so a retried fan-out writes nothing twice, and new for each new start,
    which the unique keys would otherwise drop."""
    if not moved:
        return drop_id
    return uuid.uuid5(_REMINDER_NS, f"{drop_id}:{to_ms(start_at)}")


# ---------------------------------------------------------------- 2. drop events from the outbox
async def handle_drop_events(engine: AsyncEngine, config: NotifyConfig, *, now: datetime) -> int:
    """Read the `drops` topic after the cursor and fan out what each event needs. The cursor's row lock (taken
    with SKIP LOCKED, held on its own connection for the step) makes this one reader at a time; each event
    runs in its own transaction. Returns the rows queued."""
    lag = timedelta(seconds=config.cursor_lag_s)
    async with engine.connect() as holder, holder.begin():
        cursor = await repo.lock_cursor(holder)
        if cursor is None:
            return 0  # another tick is reading (concurrency review M2): its own step will finish the work
        events = await drops_events_after(holder, cursor, EVENT_BATCH)
        queued, settled, advancing = 0, cursor, True
        for event in events:
            try:
                queued += await _handle(engine, config, event, now)
            except Exception as exc:  # retried by the next tick; later events are still handled
                log.warning("notifications.event_failed", outbox_id=event.id, error=type(exc).__name__)
                advancing = False
                continue
            # the cursor passes only an unbroken run of handled events old enough to have no late commit below
            advancing = advancing and event.created_at <= now - lag
            if advancing:
                settled = event.id
        if settled > cursor:
            await repo.set_cursor(holder, settled)
    return queued


async def _handle(engine: AsyncEngine, config: NotifyConfig, event: OutboxEvent, now: datetime) -> int:
    kind = event.payload.get("type")
    try:
        drop_id = uuid.UUID(str(event.payload["dropId"]))
    except (KeyError, ValueError):
        log.warning("notifications.bad_event", outbox_id=event.id)
        return 0
    if kind == "drop.published":
        return await _new_drop(engine, config, drop_id, now)
    if kind not in ("drop.closed", "drop.postponed", "drop.cancelled"):
        return 0
    async with tx(engine) as conn:
        if kind == "drop.closed":
            return await _result(conn, config, drop_id, str(event.payload.get("status")), now)
        return await _refunds(
            conn, config, drop_id, "POSTPONED" if kind == "drop.postponed" else "CANCELLED", now
        )


async def _drop_once(conn: AsyncConnection, drop_id: uuid.UUID, fanout: str) -> NoticeDrop | None:
    if not await repo.mark_fanout(conn, drop_id, fanout):
        return None
    return (await notice_info(conn, [drop_id])).get(drop_id)


async def _queue(
    conn: AsyncConnection, config: NotifyConfig, notices: Sequence[Notice], now: datetime
) -> int:
    queued = 0
    for start in range(0, len(notices), FANOUT_CHUNK):
        queued += await queue(
            conn,
            notices[start : start + FANOUT_CHUNK],
            now=now,
            push_available=config.push_available,
            consent_version=config.consent_version,
        )
    return queued


async def _new_drop(engine: AsyncEngine, config: NotifyConfig, drop_id: uuid.UUID, now: datetime) -> int:
    """The new-drop audience in transactions of `AUDIENCE_BATCH` users, the fan-out marked in the last one. A
    run that stops halfway is resumed by the next read of the event (rows are unique, so none twice)."""
    async with tx(engine) as conn:
        if (drop_id, "NEW_DROP", None) in await repo.fanouts_done(conn, [drop_id]):
            return 0
        info = (await notice_info(conn, [drop_id])).get(drop_id)
    if info is None or info.status != "SCHEDULED" or info.start_at <= now:
        async with tx(engine) as conn:
            await repo.mark_fanout(conn, drop_id, "NEW_DROP")
        return 0
    params = {
        "product": info.product_name,
        "startAt": to_ms(info.start_at),
        "entryFeeSantim": int(info.entry_fee_santim),
    }
    total, after = 0, None
    while True:
        async with tx(engine) as conn:
            ids = await alert_audience(
                conn, consent_version=config.consent_version, after=after, limit=AUDIENCE_BATCH
            )
            if ids:
                notices = [Notice(u, drop_id, "NEW_DROP", drop_id, params, info.start_at) for u in ids]
                total += await _queue(conn, config, notices, now)
            if len(ids) < AUDIENCE_BATCH:
                await repo.mark_fanout(conn, drop_id, "NEW_DROP")
                return total
            after = ids[-1]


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
    # B22c (B22a NIT 10): the winning bid's handle, as `DropResult.winnerHandle` and WINNER_ANNOUNCED show it
    handle = await inbox_repo.bid_handle(conn, award.winning_bid_id)
    if handle is None:  # pragma: no cover - an award names a bid of its drop (0001's foreign key)
        raise RuntimeError("the award's winning bid is missing")
    lost = {**product, "winnerHandle": handle}
    notices = [Notice(winner, drop_id, "RESULT_WON", drop_id, product, expires)]
    notices += [Notice(u, drop_id, "RESULT_LOST", drop_id, lost, expires) for u in users if u != winner]
    queued = await _queue(conn, config, notices, now)
    # B22a: the inbox rows last, so their `createdAt` is just before the commit (concurrency review MINOR-2)
    await inbox.result_rows(conn, drop_id, winner=winner, handle=handle, players=users)
    return queued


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
    queued = await _queue(conn, config, notices, now)
    if kind == "CANCELLED":  # B22a: DROP_CANCELLED with each player's refund (request 023), last (MINOR-2)
        await inbox.cancel_rows(conn, drop_id, {u: int(amounts.get(u, 0)) for u in users})
    return queued


# ---------------------------------------------------------------- 3. sending
@dataclass
class SendResult:
    sent: int = 0
    retried: int = 0
    failed: int = 0
    skipped: int = 0
    expired: int = 0
    errors: dict[str, int] = field(default_factory=dict)

    def error(self, name: str) -> None:
        self.errors[name] = self.errors.get(name, 0) + 1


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
    """Lease the due rows (committed), send them `config.concurrency` at a time with no transaction open, each
    within `send_timeout_s`, and record each wave's outcomes as soon as it is done (only while the lease is
    ours: its token)."""
    result = SendResult()
    token = uuid.uuid4()
    push_available = config.push_available and push.available
    async with tx(engine) as conn:
        result.failed += await repo.fail_exhausted(conn, now, MAX_TRIES)
        rows = await repo.claim_due(
            conn, now, now + timedelta(seconds=config.lease_s), config.batch, token, max_tries=MAX_TRIES
        )
        if not rows:
            return result
        jobs = await _jobs(conn, rows, config, now, push_available, token, result)
    for start in range(0, len(jobs), config.concurrency):
        wave = jobs[start : start + config.concurrency]
        outcomes = await asyncio.gather(*(_send(sms, push, job, config.send_timeout_s) for job in wave))
        await asyncio.shield(_record(engine, token, outcomes, result))
    return result


async def _jobs(
    conn: AsyncConnection,
    rows: Sequence[Any],
    config: NotifyConfig,
    now: datetime,
    push_available: bool,
    token: uuid.UUID,
    result: SendResult,
) -> list[_Job]:
    contacts = await notification_contacts(
        conn, {r.user_id for r in rows}, consent_version=config.consent_version
    )
    drops = await notice_info(conn, {r.drop_id for r in rows if _reads_the_drop(r)})
    nudged = sorted({r.user_id for r in rows if is_nudge(str(r.kind))})
    restricted = await restricted_user_ids(conn, nudged, now) if nudged else set()
    jobs: list[_Job] = []
    for r in rows:
        if r.expires_at <= now:
            await repo.finish(conn, r.id, token, "EXPIRED")
            result.expired += 1
            continue
        contact = contacts.get(r.user_id)
        skip = _skip_reason(r, contact, drops, push_available, restricted, now)
        if skip is not None or contact is None:
            await repo.finish(conn, r.id, token, "SKIPPED", skip=skip or "USER_INACTIVE")
            result.skipped += 1
            continue
        try:
            text = render(
                str(r.kind), contact.locale, _send_params(r, drops), support_phone=config.support_phone
            )
        except (TypeError, ValueError) as exc:  # one bad row never stalls the rest (concurrency review L2)
            await repo.finish(conn, r.id, token, "FAILED", error=type(exc).__name__)
            result.failed += 1
            result.error(type(exc).__name__)
            continue
        to = contact.msisdn if r.channel == "SMS" else contact.open_id
        if to is None:  # pragma: no cover - `_skip_reason` skips a push without an open id
            raise RuntimeError("a push notice without an open id")
        jobs.append(
            _Job(
                r.id,
                str(r.channel),
                str(r.kind),
                int(r.tries) + 1,
                r.expires_at,
                to,
                text,
                copy_locale(contact.locale),
            )
        )
    return jobs


MAYBE_SENT: Final = "MAYBE_SENT"  # `last_error` of an SMS the provider may have taken: never sent again


async def _send(
    sms: SmsPort, push: PushPort, job: _Job, timeout_s: float
) -> tuple[_Job, str | None, str | None]:
    try:
        if job.channel == "SMS":
            send = sms.send_sms(job.to, job.text, purpose=job.kind, locale=job.locale)
        else:
            send = push.push(job.to, PUSH_TITLE, job.text)
        ref = await asyncio.wait_for(send, timeout=timeout_s)
    except SmsUnavailable as exc:  # B16b: retried only when it surely wasn't sent
        return job, None, MAYBE_SENT if exc.maybe_sent else type(exc).__name__
    except Exception as exc:  # any other failure is retried: nothing was confirmed sent
        return job, None, type(exc).__name__[:64]
    return job, ref, None


async def _record(
    engine: AsyncEngine,
    token: uuid.UUID,
    outcomes: Sequence[tuple[_Job, str | None, str | None]],
    result: SendResult,
) -> None:
    async with tx(engine) as conn:
        done_at = await db_now_ms(conn)
        for job, ref, error in outcomes:
            if ref is not None:
                await repo.mark_sent(conn, job.row_id, token, done_at, ref)
                result.sent += 1
                continue
            err = error or "Exception"
            result.error(err)
            retry = done_at + _backoff(job.tries)
            if job.tries >= MAX_TRIES or err == MAYBE_SENT:
                await repo.finish(conn, job.row_id, token, "FAILED", error=err)
                result.failed += 1
            elif retry >= job.expires_at:
                await repo.finish(conn, job.row_id, token, "EXPIRED", error=err)
                result.expired += 1
            else:
                await repo.retry_at(conn, job.row_id, token, retry, err)
                result.retried += 1


def _moves(row: Any) -> bool:
    """B25: an admin's postpone SMS (`POSTPONED` with the new start), not the old funding gate's (B25a)."""
    return str(row.kind) == "POSTPONED" and "startAt" in _params(row)


def _reads_the_drop(row: Any) -> bool:
    """The rows whose send checks the drop as it is now: reminders, marketing, an admin's postpone (B25)."""
    return row.kind in REMINDER_KINDS or bool(row.marketing) or _moves(row)


def _send_params(row: Any, drops: Mapping[uuid.UUID, NoticeDrop]) -> dict[str, Any]:
    """What the text is rendered from: the row's params, except a new-drop alert says the drop's start as it
    is now (B25: an admin may have moved it while the alert waited out the quiet hours)."""
    params = _params(row)
    info = drops.get(row.drop_id)
    if row.marketing and info is not None:
        params = {**params, "startAt": to_ms(info.start_at)}
    return params


def _stale(row: Any, info: NoticeDrop) -> bool:
    """B25: a row written for a start the drop no longer has. A reminder whose reference isn't the current
    start's (`reminder_ref`: a postpone after the fan-out); an admin's postpone SMS whose new start was moved
    again (the later postpone sends its own) or whose drop isn't SCHEDULED any more (a cancel's notice says
    what came back): never a stale "starts in 15 min" or "it isn't refunded"."""
    if row.kind in REMINDER_KINDS:
        moved = info.postponed_from_start_at is not None
        return bool(row.ref_id != reminder_ref(row.drop_id, info.start_at, moved=moved))
    if _moves(row):
        return info.status != "SCHEDULED" or _params(row).get("startAt") != to_ms(info.start_at)
    return False


def _skip_reason(
    row: Any,
    contact: NotifyContact | None,
    drops: Mapping[uuid.UUID, NoticeDrop],
    push_available: bool,
    restricted: set[uuid.UUID],
    now: datetime,
) -> str | None:
    if contact is None or not contact.active:
        return "USER_INACTIVE"
    if row.kind in REMINDER_KINDS or row.marketing:
        info = drops.get(row.drop_id)
        if info is None or info.status != "SCHEDULED" or info.start_at <= now or _stale(row, info):
            return "DROP_NOT_SCHEDULED"
    elif _moves(row):
        info = drops.get(row.drop_id)
        if info is None or _stale(row, info):
            return "DROP_NOT_SCHEDULED"
    if is_nudge(str(row.kind)) and row.user_id in restricted:
        return "OPTED_OUT"  # B22c: a break or an exclusion, also one taken after the row was queued
    if row.channel == "PUSH" and (not push_available or contact.open_id is None):
        return "NO_CHANNEL"  # B16c: an account made by phone has no telebirr open id to push to
    if row.marketing and not contact.consented:
        return "OPTED_OUT"
    refund = require_int(_params(row).get("refundSantim", 0), "refundSantim")
    allowed = channels(
        str(row.kind), _prefs(contact), push_available=push_available, refund_santim=Santim(refund)
    )
    return None if row.channel in allowed else "OPTED_OUT"


# ---------------------------------------------------------------- the worker's jobs
@dataclass(frozen=True, slots=True)
class TickResult:
    reminders: int
    events: int
    send: SendResult


async def _step(name: str, work: Any, default: Any) -> Any:
    """One step of a tick: its failure is logged (the error type only) and doesn't stop the others."""
    try:
        return await work
    except Exception as exc:
        log.warning("notifications.step_failed", step=name, error=type(exc).__name__)
        return default


async def fan_out(engine: AsyncEngine, config: NotifyConfig) -> tuple[int, int]:
    """`notifications_tick`: reminders, then drop events, each on the DB clock and isolated."""
    async with engine.connect() as conn:
        now = await db_now_ms(conn)
    reminders = await _step("reminders", fan_out_reminders(engine, config, now=now), 0)
    events = await _step("events", handle_drop_events(engine, config, now=now), 0)
    return reminders, events


async def send(engine: AsyncEngine, sms: SmsPort, push: PushPort, config: NotifyConfig) -> SendResult:
    """`send_notifications`: one send pass on the DB clock."""
    async with engine.connect() as conn:
        now = await db_now_ms(conn)
    result: SendResult = await _step("send", send_due(engine, sms, push, config, now=now), SendResult())
    return result


async def tick(engine: AsyncEngine, sms: SmsPort, push: PushPort, config: NotifyConfig) -> TickResult:
    """All three steps in order (tests and tools; the worker runs `fan_out` and `send` as two jobs)."""
    reminders, events = await fan_out(engine, config)
    return TickResult(reminders, events, await send(engine, sms, push, config))


@dataclass(frozen=True, slots=True)
class PostponeTold:
    """Who a postpone told (B25): the drop's ACTIVE registrants, the SMS/push rows queued, the inbox rows."""

    players: int
    queued: int
    inbox: int


async def postpone_notices(
    conn: AsyncConnection,
    drop_id: uuid.UUID,
    *,
    ref_id: uuid.UUID,
    start_at: datetime,
    previous_start_at: datetime,
    now: datetime,
    push_available: bool,
) -> PostponeTold:
    """An admin moved the drop's start (B25, ADR-020 §5): every ACTIVE registrant is told, in the approval's
    transaction (the drop row held: the registrants can't change meanwhile; B22f's precedent). The SMS (and
    push) `POSTPONED` with `{product, refundSantim: 0, startAt}` (the new start in epoch ms selects the
    "moved, the entry carries over" copy), by the user's switches (nothing refunded), not a nudge, expiring
    at the new start or after `POSTPONE_TTL`; then the inbox's DROP_POSTPONED rows, last. Both are keyed by
    `ref_id`, the approval: one set per postpone. No personal data in either (rule 11)."""
    info = (await notice_info(conn, [drop_id])).get(drop_id)
    if info is None:  # pragma: no cover - the caller holds the drop's row lock
        raise RuntimeError("postponed drop vanished")
    players = await registrant_ids(conn, drop_id, status="ACTIVE")
    params = {"product": info.product_name, "refundSantim": 0, "startAt": to_ms(start_at)}
    expires = min(start_at, now + POSTPONE_TTL)
    notices = [Notice(u, drop_id, "POSTPONED", ref_id, params, expires) for u in players]
    queued = 0
    for start in range(0, len(notices), FANOUT_CHUNK):
        queued += await queue(
            conn,
            notices[start : start + FANOUT_CHUNK],
            now=now,
            push_available=push_available,
            consent_version=None,
        )
    written = await inbox.postponed_rows(
        conn,
        drop_id,
        ref_id=ref_id,
        start_at=start_at,
        previous_start_at=previous_start_at,
        players=players,
    )
    return PostponeTold(len(players), queued, written)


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

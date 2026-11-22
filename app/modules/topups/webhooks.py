"""telebirr's callback (TDD §2.2 step 4, §7.2; plan §3.2; review R6, X10): the payment notify, the only one
we apply. DROP makes no refunds (ADR-016): a signed refund notify is telebirr's word of one from its own
side, so it is kept, opens a case and holds that order's credit. It never moves money.

`read_notify` is pure CPU on a bounded body with a read deadline and runs before anything else: verify first,
act after.

- **It isn't a notify of ours** (forged, garbage, too large, another merchant, an unknown type): it
  counts as unverified. The router rate-limits it, its first KiB is stored with the body's size and hash,
  and the answer is 400.
- **It is**: the event is committed first (kept even if processing fails), then applied in its own
  transaction. The 200 follows that commit; any failure before it is a 5xx, so telebirr retries. One signed
  message is stored at most 3 times, whatever bytes carry it. Later copies of one that was processed do no
  work; of one that wasn't, they are processed from the first stored copy, so nothing is ever swallowed.
- A signed notify that is old, future-dated or undated doesn't decide by itself: the order is queried at the
  next reconciliation tick (plan D16).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.requests import ClientDisconnect, Request

from app.core.clock import to_ms
from app.core.payments import notify_is_fresh
from app.modules.topups import evidence, repo
from app.modules.topups.cases import CaseKind, Cases
from app.modules.topups.payments import Payment, hold_refunded, note_paid_again, settle
from app.shared.db import db_now_ms, tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.logging import get_logger
from app.shared.ports import InvalidNotifySignature, NotifyEvent, SignedButMalformed, TelebirrPort

log = get_logger(__name__)

STORED_COPIES: Final = 3  # of one signed message (0007 CHECKs it)
UNVERIFIED_KEPT_BYTES: Final = 1024
_UNSIGNED_FIELDS: Final = frozenset({"sign", "sign_type"})


ROUTE: Final = "payment"  # `webhook_messages.route`


@dataclass(frozen=True, slots=True)
class Notify:
    raw: bytes = field(repr=False)  # at most the limit (may hold personal data: never log)
    complete: bool  # False: there was more than `raw`, and we didn't read it
    signed: bool  # telebirr's signature verifies
    event: NotifyEvent | None  # None: unusable (not signed, or signed but malformed)
    fields: Mapping[str, str] | None = field(repr=False, default=None)
    refunded_order: uuid.UUID | None = None  # telebirr says it refunded this order from its side


def is_ours(notify: Notify) -> bool:
    """Whether it may be processed. Everything else counts as unverified."""
    return notify.signed


def _not_accepted() -> ProblemError:
    return ProblemError(ErrorCode.VALIDATION, 400, "the notification was not accepted")


async def read_notify(request: Request, telebirr: TelebirrPort, max_bytes: int, deadline_s: float) -> Notify:
    """The body, read no further than one chunk past `max_bytes` and no longer than `deadline_s`, verified."""
    body = bytearray()
    try:
        async with asyncio.timeout(deadline_s):
            async for chunk in request.stream():
                body += chunk
                if len(body) > max_bytes:
                    break
    except (ClientDisconnect, TimeoutError):
        raise ProblemError(ErrorCode.VALIDATION, 400, "the body did not arrive") from None
    raw = bytes(body[:max_bytes])
    if len(body) > max_bytes:
        return Notify(raw, complete=False, signed=False, event=None)
    try:
        event = telebirr.verify_notify(raw)
    except SignedButMalformed as exc:
        return Notify(
            raw, complete=True, signed=True, event=None, fields=exc.fields, refunded_order=exc.refunded_order
        )
    except InvalidNotifySignature:
        return Notify(raw, complete=True, signed=False, event=None)
    return Notify(raw, complete=True, signed=True, event=event, fields=event.fields)


async def _open_case(engine: AsyncEngine, kind: CaseKind, subject_id: uuid.UUID) -> None:
    cases = Cases()
    async with tx(engine) as conn:
        await cases.open(conn, kind, subject_id)
    cases.alert()


async def _hold_refunded(engine: AsyncEngine, order_id: uuid.UUID) -> None:
    cases = Cases()
    async with tx(engine) as conn:
        if await repo.order_owner(conn, order_id) is None:
            return  # no order of ours: the message's own case is enough
        await hold_refunded(conn, cases, CaseKind.REFUND_NOTIFIED, order_id)
    cases.alert()


# ---------------------------------------------------------------- what counts as unverified
async def refuse_unverified(engine: AsyncEngine, notify: Notify) -> ProblemError:
    """After the rate limit: store what little we keep. Returns the 400."""
    await evidence.store(
        engine,
        evidence.NOTIFY_PAYMENT,
        raw=notify.raw,
        keep=UNVERIFIED_KEPT_BYTES,
        complete=notify.complete,
        fields=None,
        valid=notify.signed,
        merch_order_id=None,  # an attacker's word is not an index entry
    )
    log.warning("webhook.refused", signed=notify.signed, size=len(notify.raw))
    return _not_accepted()


# ---------------------------------------------------------------- a notify of ours
def _digest(fields: Mapping[str, str]) -> bytes:
    """Of what was signed, so padding and key order don't make a new message."""
    signed = {key: value for key, value in fields.items() if key not in _UNSIGNED_FIELDS}
    canonical = json.dumps(signed, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).digest()


async def _keep(engine: AsyncEngine, notify: Notify, digest: bytes) -> tuple[uuid.UUID, bool]:
    """Store this copy, up to 3: (the event to act on, whether there is nothing left to do)."""
    event = notify.event
    async with tx(engine) as conn:
        await repo.lock_message(conn, ROUTE, digest)
        seen = await repo.message(conn, ROUTE, digest)
        if seen is not None and seen.copies >= STORED_COPIES:
            return seen.first_event_id, seen.processed_at is not None
        event_id = await evidence.insert(
            conn,
            evidence.NOTIFY_PAYMENT,
            raw=notify.raw,
            fields=notify.fields,
            valid=True,
            merch_order_id=None if event is None else event.merch_order_id,
            reported=None if event is None else (event.state, event.amount_santim),
        )
        if seen is None:
            await repo.insert_message(conn, ROUTE, digest, event_id)
        else:
            await repo.count_copy(conn, ROUTE, digest)
    return event_id, False


async def handle(engine: AsyncEngine, notify: Notify) -> None:
    """Returns once everything it did is committed (→ 200), or raises the 400. Only for `is_ours`."""
    digest = _digest(notify.fields or {})
    event_id, done = await _keep(engine, notify, digest)
    event = notify.event
    if event is None:  # telebirr sent something we don't understand: one case per distinct message
        await _open_case(engine, CaseKind.WEBHOOK_MALFORMED, uuid.UUID(bytes=digest[:16]))
        if notify.refunded_order is not None:
            await _hold_refunded(engine, notify.refunded_order)
        log.warning("webhook.refused", signed=True, size=len(notify.raw))
        raise _not_accepted()
    if done:
        return
    await _payment(engine, event, event_id)
    async with tx(engine) as conn:
        await repo.mark_processed(conn, ROUTE, digest)


async def _fresh(engine: AsyncEngine, event: NotifyEvent) -> bool:
    async with engine.connect() as conn:
        now = await db_now_ms(conn)
    sent = None if event.notified_at is None else to_ms(event.notified_at)
    return notify_is_fresh(sent, to_ms(now))


async def _query_instead(engine: AsyncEngine, event: NotifyEvent) -> None:
    cases = Cases()
    async with tx(engine) as conn:
        order = await repo.find_and_lock_order(conn, event.merch_order_id)
        if order is None:
            await cases.open(
                conn,
                CaseKind.PAYMENT_UNKNOWN_ORDER,
                event.merch_order_id,
                amount_santim=event.amount_santim,
            )
        elif order.status == "PAID":  # nothing to ask, but it may tell of a second payment (review X3)
            await note_paid_again(conn, order, event.state, event.amount_santim, event.trade_no, cases)
        else:
            await repo.check_now(conn, order.id, await db_now_ms(conn))
    cases.alert()


async def _payment(engine: AsyncEngine, event: NotifyEvent, event_id: uuid.UUID) -> None:
    if not await _fresh(engine, event):
        await _query_instead(engine, event)
        return
    payment = Payment(
        order_id=event.merch_order_id,
        state=event.state,
        amount_santim=event.amount_santim,
        trade_no=event.trade_no,
        event_id=event_id,
        from_query=False,
        paid_at=event.notified_at,
    )
    await settle(engine, payment)

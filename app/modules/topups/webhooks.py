"""telebirr's callbacks (TDD §2.2 step 4, §7.2; plan §3.2).

`read_notify` is pure CPU on a bounded body and runs before anything else: verify first, act after.

- It doesn't verify (forged, garbage, too large): the router rate-limits the sender, the body is stored
  with `signature_valid=false`, and the answer is 400.
- It verifies: the event is committed first (kept even if processing fails), then applied in its own
  transaction. The 200 follows that commit; any failure before it is a 5xx, so telebirr retries.
- A signed payment notify that is old, future-dated or undated doesn't decide by itself: the order is
  queried at the next reconciliation tick (plan D16).
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.requests import ClientDisconnect, Request

from app.core.clock import to_ms
from app.core.payments import notify_is_fresh
from app.modules.topups import evidence, repo
from app.modules.topups.cases import CaseKind, Cases
from app.modules.topups.payments import Payment, note_paid_again, settle
from app.modules.topups.refunds import Answer, apply_answer, report_paid
from app.shared.db import db_now_ms, tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.logging import get_logger
from app.shared.ports import InvalidNotifySignature, NotifyEvent, SignedButMalformed, TelebirrPort

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Notify:
    raw: bytes = field(repr=False)  # at most the limit (may hold personal data: never log)
    size: int
    signed: bool  # telebirr's signature verifies
    event: NotifyEvent | None  # None: unusable (not signed, or signed but malformed)
    fields: Mapping[str, str] | None = field(repr=False, default=None)


async def read_notify(request: Request, telebirr: TelebirrPort, max_bytes: int) -> Notify:
    """The body, read no further than one chunk past `max_bytes`, verified."""
    body = bytearray()
    try:
        async for chunk in request.stream():
            body += chunk
            if len(body) > max_bytes:
                break
    except ClientDisconnect:
        raise ProblemError(ErrorCode.VALIDATION, 400, "the body did not arrive") from None
    raw, size = bytes(body[:max_bytes]), len(body)
    if size > max_bytes:
        return Notify(raw, size, signed=False, event=None)
    try:
        event = telebirr.verify_notify(raw)
    except SignedButMalformed as exc:
        return Notify(raw, size, signed=True, event=None, fields=exc.fields)
    except InvalidNotifySignature:
        return Notify(raw, size, signed=False, event=None)
    return Notify(raw, size, signed=True, event=event, fields=event.fields)


async def _open_case(
    engine: AsyncEngine, kind: CaseKind, subject_id: uuid.UUID, amount_santim: int | None = None
) -> None:
    cases = Cases()
    async with tx(engine) as conn:
        await cases.open(conn, kind, subject_id, amount_santim=amount_santim)
    cases.alert()


def _reported(event: NotifyEvent | None) -> evidence.Reported | None:
    if event is None:
        return None
    state = event.state if event.kind == "PAYMENT" else event.refund_state
    return None if state is None else (state, event.amount_santim)


async def _store(engine: AsyncEngine, source: str, notify: Notify) -> uuid.UUID:
    return await evidence.store(
        engine,
        source,
        raw=notify.raw,
        complete=notify.size == len(notify.raw),
        fields=notify.fields,
        valid=notify.signed,
        merch_order_id=None if notify.event is None else notify.event.merch_order_id,
        reported=_reported(notify.event),
    )


async def _refuse(engine: AsyncEngine, notify: Notify) -> ProblemError:
    """The 400 for a body we can't use. Call after it was stored."""
    if notify.signed:  # telebirr sent something we don't understand: one case per distinct body
        subject = uuid.UUID(bytes=hashlib.sha256(notify.raw).digest()[:16])
        await _open_case(engine, CaseKind.WEBHOOK_MALFORMED, subject)
    log.warning("webhook.refused", signed=notify.signed, size=notify.size)
    return _not_accepted()


def _not_accepted() -> ProblemError:
    return ProblemError(ErrorCode.VALIDATION, 400, "the notification was not accepted")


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
            if event.state is not None:
                await note_paid_again(conn, order, event.state, event.amount_santim, event.trade_no, cases)
        else:
            await repo.check_now(conn, order.id, await db_now_ms(conn))
    cases.alert()


async def _success_that_cannot_decide(
    engine: AsyncEngine, event: NotifyEvent, event_id: uuid.UUID, kind: CaseKind
) -> None:
    """An old or misdirected refund notify: its case, and if it says paid, that word is kept (review R1)."""
    subject = event.refund_request_id or event.merch_order_id
    cases = Cases()
    async with tx(engine) as conn:
        if event.refund_state == "SUCCEEDED":
            found = await repo.refund(conn, subject)
            if found is not None:
                await report_paid(conn, found, event_id, cases)
        await cases.open(conn, kind, subject, amount_santim=event.amount_santim)
    cases.alert()


async def _fresh(engine: AsyncEngine, event: NotifyEvent) -> bool:
    async with engine.connect() as conn:
        now = await db_now_ms(conn)
    sent = None if event.notified_at is None else to_ms(event.notified_at)
    return notify_is_fresh(sent, to_ms(now))


async def payment_notify(engine: AsyncEngine, notify: Notify) -> None:
    """Returns once everything it did is committed (→ 200), or raises the 400."""
    event_id = await _store(engine, evidence.NOTIFY_PAYMENT, notify)
    event = notify.event
    if event is None:
        raise await _refuse(engine, notify)
    if event.kind != "PAYMENT" or event.state is None:
        await _success_that_cannot_decide(engine, event, event_id, CaseKind.WEBHOOK_WRONG_KIND)
        raise _not_accepted()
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
    )
    await settle(engine, payment)


async def refund_notify(engine: AsyncEngine, notify: Notify) -> None:
    event_id = await _store(engine, evidence.NOTIFY_REFUND, notify)
    event = notify.event
    if event is None:
        raise await _refuse(engine, notify)
    refund_id, state = event.refund_request_id, event.refund_state
    if event.kind != "REFUND" or refund_id is None or state is None:
        await _open_case(engine, CaseKind.WEBHOOK_WRONG_KIND, event.merch_order_id, event.amount_santim)
        raise _not_accepted()
    if not await _fresh(engine, event):
        # an old FAILED must not reverse a refund a retry has since completed; an old success still counts
        await _success_that_cannot_decide(engine, event, event_id, CaseKind.REFUND_STALE_NOTIFY)
        return
    answer = Answer(
        refund_id=refund_id,
        order_id=event.merch_order_id,
        amount_santim=event.amount_santim,
        state=state,
        code=event.failure_code,
        refund_no=event.refund_no,
        event_id=event_id,
    )
    await apply_answer(engine, answer)

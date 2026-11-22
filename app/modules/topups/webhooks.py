"""telebirr's callbacks (TDD §2.2 step 4, §7.2; plan §3.2; review R6, X10).

`read_notify` is pure CPU on a bounded body with a read deadline and runs before anything else: verify first,
act after.

- **It isn't a notify of ours for this URL** (forged, garbage, too large, another merchant, not a notify, or
  the other URL's kind): it counts as unverified. The router rate-limits it, its first KiB is stored with
  the body's size and hash, and the answer is 400. If it is a signed refund success, that word is kept first
  (review R1), which writes nothing per copy.
- **It is**: the event is committed first (kept even if processing fails), then applied in its own
  transaction. The 200 follows that commit; any failure before it is a 5xx, so telebirr retries. One signed
  message is stored at most 3 times, whatever bytes carry it. Later copies of one that was processed do no
  work; of one that wasn't, they are processed from the first stored copy, so nothing is ever swallowed.
- A signed payment notify that is old, future-dated or undated doesn't decide by itself: the order is
  queried at the next reconciliation tick (plan D16).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final, Literal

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
from app.shared.ports import InvalidNotifySignature, NotifyEvent, NotifyKind, SignedButMalformed, TelebirrPort

log = get_logger(__name__)

STORED_COPIES: Final = 3  # of one signed message (0007 CHECKs it)
UNVERIFIED_KEPT_BYTES: Final = 1024
_UNSIGNED_FIELDS: Final = frozenset({"sign", "sign_type"})


@dataclass(frozen=True, slots=True)
class Hook:
    route: Literal["payment", "refund"]
    source: str
    kind: NotifyKind


PAYMENT: Final = Hook("payment", evidence.NOTIFY_PAYMENT, "PAYMENT")
REFUND: Final = Hook("refund", evidence.NOTIFY_REFUND, "REFUND")


@dataclass(frozen=True, slots=True)
class Notify:
    raw: bytes = field(repr=False)  # at most the limit (may hold personal data: never log)
    complete: bool  # False: there was more than `raw`, and we didn't read it
    signed: bool  # telebirr's signature verifies
    event: NotifyEvent | None  # None: unusable (not signed, or signed but malformed)
    fields: Mapping[str, str] | None = field(repr=False, default=None)


def is_ours(notify: Notify, hook: Hook) -> bool:
    """Whether it may be processed on this URL. Everything else counts as unverified."""
    return notify.signed and (notify.event is None or notify.event.kind == hook.kind)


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
        return Notify(raw, complete=True, signed=True, event=None, fields=exc.fields)
    except InvalidNotifySignature:
        return Notify(raw, complete=True, signed=False, event=None)
    return Notify(raw, complete=True, signed=True, event=event, fields=event.fields)


async def _open_case(
    engine: AsyncEngine, kind: CaseKind, subject_id: uuid.UUID, amount_santim: int | None = None
) -> None:
    cases = Cases()
    async with tx(engine) as conn:
        await cases.open(conn, kind, subject_id, amount_santim=amount_santim)
    cases.alert()


async def _cannot_decide(
    engine: AsyncEngine, event: NotifyEvent, event_id: uuid.UUID | None, kind: CaseKind
) -> None:
    """An old or misdirected notify: its case, and if it says a refund was paid, that word is kept."""
    subject = event.refund_request_id or event.merch_order_id
    cases = Cases()
    async with tx(engine) as conn:
        if event.refund_state == "SUCCEEDED":
            found = await repo.refund(conn, subject)
            # noted already: a replay then takes no wallet lock
            if found is not None and found.reported_paid_at is None:
                await report_paid(conn, found, event_id, cases)
        await cases.open(conn, kind, subject, amount_santim=event.amount_santim)
    cases.alert()


# ---------------------------------------------------------------- what counts as unverified
async def note_misdirected(engine: AsyncEngine, hook: Hook, notify: Notify) -> None:
    """Before the rate limit: a genuine notify on the wrong URL must not be lost to a spent budget."""
    if notify.event is not None and notify.event.kind != hook.kind:
        await _cannot_decide(engine, notify.event, None, CaseKind.WEBHOOK_WRONG_KIND)


async def refuse_unverified(engine: AsyncEngine, hook: Hook, notify: Notify) -> ProblemError:
    """After the rate limit: store what little we keep. Returns the 400."""
    await evidence.store(
        engine,
        hook.source,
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


def _reported(event: NotifyEvent | None) -> evidence.Reported | None:
    if event is None:
        return None
    state = event.state if event.kind == "PAYMENT" else event.refund_state
    return None if state is None else (state, event.amount_santim)


async def _keep(engine: AsyncEngine, hook: Hook, notify: Notify, digest: bytes) -> tuple[uuid.UUID, bool]:
    """Store this copy, up to 3: (the event to act on, whether there is nothing left to do)."""
    async with tx(engine) as conn:
        await repo.lock_message(conn, hook.route, digest)
        seen = await repo.message(conn, hook.route, digest)
        if seen is not None and seen.copies >= STORED_COPIES:
            return seen.first_event_id, seen.processed_at is not None
        event_id = await evidence.insert(
            conn,
            hook.source,
            raw=notify.raw,
            fields=notify.fields,
            valid=True,
            merch_order_id=None if notify.event is None else notify.event.merch_order_id,
            reported=_reported(notify.event),
        )
        if seen is None:
            await repo.insert_message(conn, hook.route, digest, event_id)
        else:
            await repo.count_copy(conn, hook.route, digest)
    return event_id, False


async def handle(engine: AsyncEngine, hook: Hook, notify: Notify) -> None:
    """Returns once everything it did is committed (→ 200), or raises the 400. Only for `is_ours`."""
    digest = _digest(notify.fields or {})
    event_id, done = await _keep(engine, hook, notify, digest)
    event = notify.event
    if event is None:  # telebirr sent something we don't understand: one case per distinct message
        await _open_case(engine, CaseKind.WEBHOOK_MALFORMED, uuid.UUID(bytes=digest[:16]))
        log.warning("webhook.refused", signed=True, size=len(notify.raw))
        raise _not_accepted()
    if done:
        return
    if hook.kind == "PAYMENT":
        await _payment(engine, event, event_id)
    else:
        await _refund(engine, event, event_id)
    async with tx(engine) as conn:
        await repo.mark_processed(conn, hook.route, digest)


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
            if event.state is not None:
                await note_paid_again(conn, order, event.state, event.amount_santim, event.trade_no, cases)
        else:
            await repo.check_now(conn, order.id, await db_now_ms(conn))
    cases.alert()


async def _payment(engine: AsyncEngine, event: NotifyEvent, event_id: uuid.UUID) -> None:
    if event.state is None:  # pragma: no cover - a PAYMENT event always has one (adapter)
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


async def _refund(engine: AsyncEngine, event: NotifyEvent, event_id: uuid.UUID) -> None:
    refund_id, state = event.refund_request_id, event.refund_state
    if refund_id is None or state is None:  # pragma: no cover - a REFUND event always has both (adapter)
        raise _not_accepted()
    if not await _fresh(engine, event):
        # an old FAILED must not reverse a refund a retry has since completed; an old success still counts
        await _cannot_decide(engine, event, event_id, CaseKind.REFUND_STALE_NOTIFY)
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

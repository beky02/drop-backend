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
  message is stored at most 3 times, whatever bytes carry it, plus once more for the first copy that reads
  if none of the 3 did (B09d, S2-9): the payment is processed from that one. A finished message's copy
  (3 stored, processed or flagged) is answered from `FinishedMessages` or after one autocommit read: no
  transaction (S2-1). All database work runs in a slot, so webhooks can't take the connections bids need.
- A signed notify that is old, future-dated or undated doesn't decide by itself: the order is queried at the
  next reconciliation tick (plan D16).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections import OrderedDict
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Any, Final

from sqlalchemy import Row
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

STORED_COPIES: Final = 3  # of one signed message (0007 CHECKs it); one more if only that one reads (0010)
FINISHED_MEMORY: Final = 10_000  # finished digests remembered per process (about 2 MB, measured)
Slot = Callable[[], AbstractAsyncContextManager[None]]  # `QueuedCap.slot`: waits up to 1 s, then 503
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


def _not_accepted(close: bool = False) -> ProblemError:
    """`close`: the body wasn't read to its end, so the connection is closed after the answer (S2-14)."""
    return ProblemError(ErrorCode.VALIDATION, 400, "the notification was not accepted", close=close)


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
        raise ProblemError(ErrorCode.VALIDATION, 400, "the body did not arrive", close=True) from None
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
    return _not_accepted(close=not notify.complete)


# ---------------------------------------------------------------- a notify of ours
def _digest(fields: Mapping[str, str]) -> bytes:
    """Of what was signed, so padding and key order don't make a new message."""
    signed = {key: value for key, value in fields.items() if key not in _UNSIGNED_FIELDS}
    canonical = json.dumps(signed, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).digest()


@dataclass(frozen=True, slots=True)
class Kept:
    event_id: uuid.UUID  # the stored copy to act on
    done: bool  # nothing left to do for this kind of copy (processed, or flagged if it doesn't read)
    copies: int  # stored copies after this one


def finished(row: Row[Any] | None, reads: bool) -> bool:
    """Nothing is left to do for a copy (S2-1): its 3 copies are stored, and the message was processed (a copy
    that reads) or flagged (one that doesn't). A copy that reads when none of the stored ones did isn't."""
    if row is None or row.copies < STORED_COPIES:
        return False
    return row.processed_at is not None if reads else row.refused_at is not None


class FinishedMessages:
    """This process's memory of finished messages (B09d, S2-1): a replay of one is answered with no database
    work at all. Bounded (LRU), and an entry only ever moves forward: it is set from committed state alone."""

    def __init__(self, size: int = FINISHED_MEMORY) -> None:
        self._size = size
        self._seen: OrderedDict[bytes, tuple[bool, bool]] = OrderedDict()  # digest → (processed, refused)

    def answer(self, digest: bytes, reads: bool) -> int | None:
        """200 or 400 if this copy needs nothing, else None."""
        state = self._seen.get(digest)
        if state is None:
            return None
        self._seen.move_to_end(digest)
        processed, refused = state
        if reads:
            return 200 if processed else None
        return 400 if refused else None

    def note(self, digest: bytes, *, processed: bool = False, refused: bool = False) -> None:
        old = self._seen.pop(digest, (False, False))
        self._seen[digest] = (old[0] or processed, old[1] or refused)
        while len(self._seen) > self._size:
            self._seen.popitem(last=False)


async def _peek(engine: AsyncEngine, digest: bytes) -> Row[Any] | None:
    """One read outside any transaction (autocommit): no lock, no write."""
    async with engine.connect() as conn:
        await conn.execution_options(isolation_level="AUTOCOMMIT")
        return await repo.message(conn, ROUTE, digest)


async def _keep(engine: AsyncEngine, notify: Notify, digest: bytes) -> Kept:
    """Store this copy, up to 3. A copy that reads when none of the stored ones did is stored even past that,
    once (`parsed_event_id`, S2-9): its row is what the payment is processed from."""
    event = notify.event
    reads = event is not None
    async with tx(engine) as conn:
        await repo.lock_message(conn, ROUTE, digest)
        seen = await repo.message(conn, ROUTE, digest)
        first_reading = reads and (seen is None or seen.parsed_event_id is None)
        if seen is not None and seen.copies >= STORED_COPIES and not first_reading:
            act_on = seen.parsed_event_id if reads else seen.first_event_id
            return Kept(act_on, finished(seen, reads), seen.copies)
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
            await repo.insert_message(conn, ROUTE, digest, event_id, parsed=reads)
            return Kept(event_id, False, 1)
        if first_reading:
            await repo.set_parsed(conn, ROUTE, digest, event_id)
        if seen.copies >= STORED_COPIES:
            return Kept(event_id, False, seen.copies)
        await repo.count_copy(conn, ROUTE, digest)
        # the first 3 copies of one that reads are each processed (contract); a malformed one is flagged once
        return Kept(event_id, not reads and seen.refused_at is not None, seen.copies + 1)


async def handle(engine: AsyncEngine, notify: Notify, memory: FinishedMessages, slot: Slot) -> None:
    """Returns once everything it did is committed (→ 200), or raises the 400. Only for `is_ours`.

    A finished message's copy is answered from `memory` with no database work, or after one autocommit read.
    Everything that touches the database runs inside `slot` (`WEBHOOK_MAX_IN_FLIGHT`), so webhooks can't take
    the connections bids need."""
    digest = _digest(notify.fields or {})
    event = notify.event
    reads = event is not None
    known = memory.answer(digest, reads)
    if known is not None:
        _answer(known, notify)
        return
    async with slot():
        if finished(await _peek(engine, digest), reads):
            memory.note(digest, processed=reads, refused=not reads)
            _answer(200 if reads else 400, notify)
            return
        kept = await _keep(engine, notify, digest)
        if event is None:  # telebirr sent something we don't understand: one case per distinct message
            if not kept.done:
                await _open_case(engine, CaseKind.WEBHOOK_MALFORMED, uuid.UUID(bytes=digest[:16]))
                if notify.refunded_order is not None:
                    await _hold_refunded(engine, notify.refunded_order)
                async with tx(engine) as conn:
                    await repo.mark_refused(conn, ROUTE, digest)
            if kept.copies >= STORED_COPIES:
                memory.note(digest, refused=True)
            _answer(400, notify)
            return
        if not kept.done:
            await _payment(engine, event, kept.event_id)
            async with tx(engine) as conn:
                await repo.mark_processed(conn, ROUTE, digest)
        if kept.copies >= STORED_COPIES:
            memory.note(digest, processed=True)


def _answer(status: int, notify: Notify) -> None:
    if status == 400:
        log.warning("webhook.refused", signed=True, size=len(notify.raw))
        raise _not_accepted()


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

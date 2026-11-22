"""SQL for the tables modules/topups owns: `topup_orders`, `payment_events`, `wallet_returns`,
`return_refunds`, `finance_cases`, `settlement_items`, `webhook_messages`. Fixed statements only (bandit
B608). Never `wallets` or `ledger_entries` (modules/wallet).

Every SUM is cast to bigint: money never arrives in Python as a Decimal (rule 1).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Any, Final

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

_ORDER_SELECT: Final = (
    "SELECT id, user_id, amount_santim, status, telebirr_trade_no, refunded_santim, created_at, paid_at, "
    "client_key, request_hash, credit_outcome, next_check_at FROM topup_orders "
)
_REFUND_SELECT: Final = (
    "SELECT id, kind, return_id, order_id, user_id, amount_santim, status, attempts, reversal_entry_id, "
    "telebirr_refund_no, waiting_since, reported_paid_at, answer_event_id, answer_state, answer_code "
    "FROM return_refunds "
)
# An order's room is used by every refund that hasn't certainly failed. One telebirr once reported paid never
# certainly failed (review R1).
_ROOM_SELECT: Final = (
    "SELECT o.id, o.amount_santim, used.santim AS committed_santim FROM topup_orders o "
    "CROSS JOIN LATERAL (SELECT coalesce(sum(r.amount_santim), 0)::bigint AS santim FROM return_refunds r "
    "WHERE r.order_id = o.id AND (r.status <> 'FAILED' OR r.reported_paid_at IS NOT NULL)) used "
)
# Returns draw on credited orders that telebirr hasn't refused to refund, newest payment first (plan D13).
_RETURNABLE: Final = (
    "o.status = 'PAID' AND o.credit_outcome = 'CREDITED' AND o.refunds_blocked_at IS NULL "
    "AND o.refunded_santim < o.amount_santim AND o.amount_santim > used.santim "
)

# ---------------------------------------------------------------- orders
_INSERT_ORDER: Final = text(
    "INSERT INTO topup_orders (id, user_id, amount_santim, status, created_at, client_key, request_hash, "
    "next_check_at) VALUES (:id, :u, :a, 'PENDING', :now, :k, :h, :next)"
)
_ORDER_BY_KEY: Final = text(_ORDER_SELECT + "WHERE user_id = :u AND client_key = :k")
_USER_ORDER: Final = text(_ORDER_SELECT + "WHERE id = :id AND user_id = :u")
_ORDER_OWNER: Final = text("SELECT user_id FROM topup_orders WHERE id = :id")
_LOCK_ORDER: Final = text(_ORDER_SELECT + "WHERE id = :id FOR UPDATE")
_TRADE_NO_USED: Final = text(
    "SELECT EXISTS (SELECT 1 FROM topup_orders WHERE telebirr_trade_no = :t AND id <> :id)"
)
_MARK_PAID: Final = text(
    "UPDATE topup_orders SET status = 'PAID', paid_at = :now, paid_event_id = :e, credit_outcome = :o, "
    "telebirr_trade_no = coalesce(telebirr_trade_no, :t), next_check_at = NULL WHERE id = :id"
)
_MARK_UNPAID: Final = text("UPDATE topup_orders SET status = :s WHERE id = :id AND status = 'PENDING'")
_STOP_CHECKING: Final = text("UPDATE topup_orders SET next_check_at = NULL WHERE id = :id")
_CHECK_NOW: Final = text("UPDATE topup_orders SET next_check_at = :now WHERE id = :id AND status <> 'PAID'")
_ORDERS_SINCE: Final = text(
    "SELECT created_at FROM topup_orders WHERE user_id = :u AND created_at >= :since "
    "ORDER BY created_at DESC LIMIT :limit"
)
# Fair per user (review R4): everyone's oldest due order before anyone's second. The outer WHERE is checked
# again on the row version that gets locked, so a run that claimed it a moment ago wins.
_DUE_ORDERS: Final = text(
    "SELECT o.id, o.created_at, o.status FROM topup_orders o JOIN ("
    "SELECT id, next_check_at AS due_at, "
    "row_number() OVER (PARTITION BY user_id ORDER BY next_check_at, id) AS turn "
    "FROM topup_orders WHERE next_check_at IS NOT NULL AND next_check_at <= :due AND status <> 'PAID'"
    ") queued ON queued.id = o.id "
    "WHERE o.next_check_at <= :due AND o.status <> 'PAID' "
    "ORDER BY queued.turn, queued.due_at LIMIT :limit FOR UPDATE OF o SKIP LOCKED"
)
_LEASE_ORDERS: Final = text(
    "UPDATE topup_orders SET next_check_at = :lease, check_count = check_count + 1 WHERE id = ANY(:ids)"
)
# Both only while the lease is still ours: a notify that made the order due since then wins (review X1).
_SCHEDULE_CHECK: Final = text(
    "UPDATE topup_orders SET next_check_at = :next "
    "WHERE id = :id AND next_check_at = :lease AND status <> 'PAID'"
)
_GIVE_UP: Final = text(
    "UPDATE topup_orders SET next_check_at = NULL, "
    "status = CASE WHEN status = 'PENDING' THEN 'EXPIRED' ELSE status END "
    "WHERE id = :id AND next_check_at = :lease AND status <> 'PAID'"
)
_OLDEST_DUE: Final = text(
    "SELECT min(next_check_at) FROM topup_orders "
    "WHERE next_check_at IS NOT NULL AND next_check_at <= :due AND status <> 'PAID'"
)
_ROOMS: Final = text(
    _ROOM_SELECT
    + "WHERE o.user_id = :u AND "
    + _RETURNABLE
    + "ORDER BY o.paid_at DESC, o.id DESC LIMIT :limit"
)
# The lock and the room are two statements on purpose: the room must be read after the lock, in a fresh
# READ COMMITTED snapshot.
_LOCK_ORDERS: Final = text(
    "SELECT id FROM topup_orders WHERE id = ANY(:ids) ORDER BY paid_at DESC, id DESC FOR UPDATE"
)
_ROOMS_OF: Final = text(
    _ROOM_SELECT + "WHERE o.id = ANY(:ids) AND " + _RETURNABLE + "ORDER BY o.paid_at DESC, o.id DESC"
)
_OUTGOING: Final = text(
    "SELECT coalesce(sum(amount_santim), 0)::bigint FROM return_refunds WHERE user_id = :u "
    "AND kind = 'RETURN' AND status <> 'SUCCEEDED' AND reversal_entry_id IS NULL AND reported_paid_at IS NULL"
)
_BLOCK_REFUNDS: Final = text(
    "UPDATE topup_orders SET refunds_blocked_at = :now WHERE id = :id AND refunds_blocked_at IS NULL"
)
_ADD_REFUNDED: Final = text("UPDATE topup_orders SET refunded_santim = refunded_santim + :a WHERE id = :id")

# ---------------------------------------------------------------- payment_events
_INSERT_EVENT: Final = text(
    "INSERT INTO payment_events (id, source, raw_body, raw_bytes, body_size, body_sha256, signature_valid, "
    "merch_order_id, reported_state, reported_amount_santim, received_at) "
    "VALUES (:id, :s, CAST(:j AS jsonb), :b, :n, :h, :v, :o, :state, :amount, clock_timestamp())"
)

# ---------------------------------------------------------------- webhook_messages (review R6)
WEBHOOK_LOCK_NS: Final = 0x5748  # "WH": its own two-int advisory lock space
_LOCK_MESSAGE: Final = text("SELECT pg_advisory_xact_lock(:ns, hashtext(:k))")
_MESSAGE: Final = text(
    "SELECT copies, first_event_id, processed_at FROM webhook_messages WHERE route = :r AND digest = :d"
)
_INSERT_MESSAGE: Final = text(
    "INSERT INTO webhook_messages (route, digest, first_event_id) VALUES (:r, :d, :e)"
)
_COUNT_COPY: Final = text("UPDATE webhook_messages SET copies = copies + 1 WHERE route = :r AND digest = :d")
_MARK_PROCESSED: Final = text(
    "UPDATE webhook_messages SET processed_at = clock_timestamp() "
    "WHERE route = :r AND digest = :d AND processed_at IS NULL"
)

# ---------------------------------------------------------------- returns and refunds
_INSERT_RETURN: Final = text(
    "INSERT INTO wallet_returns (id, user_id, amount_santim, created_at) VALUES (:id, :u, :a, :now)"
)
_USER_RETURN: Final = text("SELECT id, amount_santim FROM wallet_returns WHERE id = :id AND user_id = :u")
_INSERT_REFUND: Final = text(
    "INSERT INTO return_refunds (id, kind, return_id, order_id, user_id, amount_santim, created_at, "
    "next_attempt_at) VALUES (:id, :k, :r, :o, :u, :a, :now, :now)"
)
_REFUNDS_OF_RETURN: Final = text(_REFUND_SELECT + "WHERE return_id = :r")
_REFUND: Final = text(_REFUND_SELECT + "WHERE id = :id")
_LOCK_REFUND: Final = text(_REFUND_SELECT + "WHERE id = :id FOR UPDATE")
# Not while telebirr is processing it, and not once telebirr has said it paid (review R1).
_DUE_REFUNDS: Final = text(
    _REFUND_SELECT + "WHERE status IN ('QUEUED','SENT') AND next_attempt_at <= :due "
    "AND waiting_since IS NULL AND reported_paid_at IS NULL "
    "ORDER BY next_attempt_at LIMIT :limit FOR UPDATE SKIP LOCKED"
)
_CLAIM_REFUND: Final = text(
    "UPDATE return_refunds SET status = 'SENT', attempts = :n, next_attempt_at = :next WHERE id = :id"
)
_POSTPONE_REFUND: Final = text("UPDATE return_refunds SET next_attempt_at = :next WHERE id = :id")
_STORE_ANSWER: Final = text(
    "UPDATE return_refunds SET answer_event_id = :e, answer_state = :state, answer_code = :code, "
    "telebirr_refund_no = coalesce(telebirr_refund_no, :no) WHERE id = :id AND status = 'SENT'"
)
_WAIT: Final = text(
    "UPDATE return_refunds SET waiting_since = coalesce(waiting_since, :now), answer_event_id = :e, "
    "answer_state = 'PENDING', answer_code = NULL, "
    "telebirr_refund_no = coalesce(telebirr_refund_no, :no) WHERE id = :id"
)
_FINISH_REFUND: Final = text(
    "UPDATE return_refunds SET status = :s, telebirr_refund_no = coalesce(telebirr_refund_no, :no), "
    "failure_code = coalesce(failure_code, :code), finished_at = :at, answer_event_id = :e, "
    "answer_state = :state, answer_code = :code WHERE id = :id"
)
_HOLD_FOR_REVIEW: Final = text(
    "UPDATE return_refunds SET status = 'REVIEW' WHERE id = :id AND status = 'SENT'"
)
_REPORT_PAID: Final = text(
    "UPDATE return_refunds SET reported_paid_at = :now, reported_paid_event_id = :e "
    "WHERE id = :id AND reported_paid_at IS NULL"
)
_SET_REVERSAL: Final = text("UPDATE return_refunds SET reversal_entry_id = :e WHERE id = :id")
# `next_attempt_at` rotates the waiting reversals, so blocked ones never starve the rest (review X4).
_UNREVERSED: Final = text(
    "SELECT id FROM return_refunds WHERE kind = 'RETURN' AND status = 'FAILED' "
    "AND reversal_entry_id IS NULL AND reported_paid_at IS NULL ORDER BY next_attempt_at, id LIMIT :limit"
)
# A SENT one with no answer left to apply always goes to finance. Anything else gets one case.
_OVERDUE: Final = text(
    "SELECT r.id, r.order_id, r.user_id, r.amount_santim FROM return_refunds r "
    "WHERE r.status IN ('QUEUED','SENT') AND r.created_at <= :before AND ("
    "(r.status = 'SENT' AND (r.answer_state IS NULL OR r.waiting_since IS NOT NULL)) "
    "OR NOT EXISTS (SELECT 1 FROM finance_cases c WHERE c.kind = :kind AND c.subject_id = r.id)) "
    "ORDER BY r.id LIMIT :limit"
)

# ---------------------------------------------------------------- finance_cases, settlement_items
_INSERT_CASE: Final = text(
    "INSERT INTO finance_cases (id, kind, subject_id, user_id, amount_santim, code) "
    "VALUES (:id, :k, :s, :u, :a, :c) ON CONFLICT (kind, subject_id) DO NOTHING RETURNING 1"
)
_INSERT_ITEM: Final = text(
    "INSERT INTO settlement_items (id, kind, subject_id, amount_santim, trade_no, settled_on) "
    "VALUES (:id, :k, :s, :a, :t, :d) "
    "ON CONFLICT (kind, subject_id, settled_on, amount_santim, (coalesce(trade_no, ''))) DO NOTHING"
)
_MOVEMENTS: Final = text("SELECT count(*) FROM settlement_items WHERE kind = :k AND subject_id = :s")
_PAYMENTS_UNSETTLED: Final = text(
    "SELECT o.id, o.user_id, o.amount_santim FROM topup_orders o "
    "WHERE o.status = 'PAID' AND o.paid_at < :before "
    "AND NOT EXISTS (SELECT 1 FROM settlement_items i WHERE i.kind = 'PAYMENT' AND i.subject_id = o.id "
    "AND i.amount_santim = o.amount_santim) "
    "AND NOT EXISTS (SELECT 1 FROM finance_cases c WHERE c.kind = :kind AND c.subject_id = o.id) "
    "ORDER BY o.id LIMIT :limit"
)
_REFUNDS_UNSETTLED: Final = text(
    "SELECT r.id, r.user_id, r.amount_santim FROM return_refunds r "
    "WHERE r.status = 'SUCCEEDED' AND r.finished_at < :before "
    "AND NOT EXISTS (SELECT 1 FROM settlement_items i WHERE i.kind = 'REFUND' AND i.subject_id = r.id "
    "AND i.amount_santim = r.amount_santim) "
    "AND NOT EXISTS (SELECT 1 FROM finance_cases c WHERE c.kind = :kind AND c.subject_id = r.id) "
    "ORDER BY r.id LIMIT :limit"
)


# ---------------------------------------------------------------- orders
async def insert_order(
    conn: AsyncConnection,
    *,
    order_id: uuid.UUID,
    user_id: uuid.UUID,
    amount: int,
    now: datetime,
    key: str,
    req_hash: bytes,
    next_check: datetime,
) -> None:
    params = {
        "id": order_id,
        "u": user_id,
        "a": amount,
        "now": now,
        "k": key,
        "h": req_hash,
        "next": next_check,
    }
    await conn.execute(_INSERT_ORDER, params)


async def order_by_key(conn: AsyncConnection, user_id: uuid.UUID, key: str) -> Row[Any] | None:
    return (await conn.execute(_ORDER_BY_KEY, {"u": user_id, "k": key})).first()


async def user_order(conn: AsyncConnection, user_id: uuid.UUID, order_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_USER_ORDER, {"id": order_id, "u": user_id})).first()


async def order_owner(conn: AsyncConnection, order_id: uuid.UUID) -> uuid.UUID | None:
    """Unlocked: an order never changes owner (0002 trigger)."""
    row = (await conn.execute(_ORDER_OWNER, {"id": order_id})).first()
    return None if row is None else uuid.UUID(str(row.user_id))


async def lock_order(conn: AsyncConnection, order_id: uuid.UUID) -> Row[Any]:
    return (await conn.execute(_LOCK_ORDER, {"id": order_id})).one()


async def find_and_lock_order(conn: AsyncConnection, order_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_LOCK_ORDER, {"id": order_id})).first()


async def trade_no_used(conn: AsyncConnection, order_id: uuid.UUID, trade_no: str) -> bool:
    return bool((await conn.execute(_TRADE_NO_USED, {"t": trade_no, "id": order_id})).scalar_one())


async def mark_paid(
    conn: AsyncConnection,
    order_id: uuid.UUID,
    *,
    now: datetime,
    event_id: uuid.UUID,
    outcome: str,
    trade_no: str | None,
) -> None:
    params = {"id": order_id, "now": now, "e": event_id, "o": outcome, "t": trade_no}
    await conn.execute(_MARK_PAID, params)


async def mark_unpaid(conn: AsyncConnection, order_id: uuid.UUID, status: str) -> None:
    await conn.execute(_MARK_UNPAID, {"id": order_id, "s": status})


async def stop_checking(conn: AsyncConnection, order_id: uuid.UUID) -> None:
    await conn.execute(_STOP_CHECKING, {"id": order_id})


async def check_now(conn: AsyncConnection, order_id: uuid.UUID, now: datetime) -> None:
    await conn.execute(_CHECK_NOW, {"id": order_id, "now": now})


async def due_orders(conn: AsyncConnection, due: datetime, limit: int) -> list[Row[Any]]:
    return list((await conn.execute(_DUE_ORDERS, {"due": due, "limit": limit})).all())


async def lease_orders(conn: AsyncConnection, order_ids: Sequence[uuid.UUID], lease: datetime) -> None:
    await conn.execute(_LEASE_ORDERS, {"ids": list(order_ids), "lease": lease})


async def schedule_check(
    conn: AsyncConnection, order_id: uuid.UUID, lease: datetime, next_check: datetime
) -> None:
    await conn.execute(_SCHEDULE_CHECK, {"id": order_id, "lease": lease, "next": next_check})


async def give_up(conn: AsyncConnection, order_id: uuid.UUID, lease: datetime) -> None:
    await conn.execute(_GIVE_UP, {"id": order_id, "lease": lease})


async def oldest_due(conn: AsyncConnection, due: datetime) -> datetime | None:
    found: datetime | None = (await conn.execute(_OLDEST_DUE, {"due": due})).scalar_one()
    return found


async def orders_since(
    conn: AsyncConnection, user_id: uuid.UUID, since: datetime, limit: int
) -> list[datetime]:
    rows = await conn.execute(_ORDERS_SINCE, {"u": user_id, "since": since, "limit": limit})
    return [r.created_at for r in rows]


async def rooms(conn: AsyncConnection, user_id: uuid.UUID, limit: int) -> list[Row[Any]]:
    """The newest `limit` orders with room to return, and how much of each is used."""
    return list((await conn.execute(_ROOMS, {"u": user_id, "limit": limit})).all())


async def lock_orders(conn: AsyncConnection, order_ids: Sequence[uuid.UUID]) -> None:
    (await conn.execute(_LOCK_ORDERS, {"ids": list(order_ids)})).all()


async def rooms_of(conn: AsyncConnection, order_ids: Sequence[uuid.UUID]) -> list[Row[Any]]:
    return list((await conn.execute(_ROOMS_OF, {"ids": list(order_ids)})).all())


async def outgoing(conn: AsyncConnection, user_id: uuid.UUID) -> int:
    """Returns on their way out that could still come back: they keep their room under the cap (review R2)."""
    return int((await conn.execute(_OUTGOING, {"u": user_id})).scalar_one())


async def block_refunds(conn: AsyncConnection, order_id: uuid.UUID, now: datetime) -> None:
    await conn.execute(_BLOCK_REFUNDS, {"id": order_id, "now": now})


async def add_refunded(conn: AsyncConnection, order_id: uuid.UUID, amount: int) -> None:
    await conn.execute(_ADD_REFUNDED, {"id": order_id, "a": amount})


# ---------------------------------------------------------------- payment_events
async def insert_event(
    conn: AsyncConnection,
    *,
    event_id: uuid.UUID,
    source: str,
    parsed: Mapping[str, str],
    raw: bytes,
    size: int | None,
    sha256: bytes | None,
    valid: bool,
    merch_order_id: uuid.UUID | None,
    reported_state: str | None,
    reported_amount: int | None,
) -> None:
    params = {
        "id": event_id,
        "s": source,
        "j": json.dumps(dict(parsed), ensure_ascii=False),
        "b": raw,
        "n": size,
        "h": sha256,
        "v": valid,
        "o": merch_order_id,
        "state": reported_state,
        "amount": reported_amount,
    }
    await conn.execute(_INSERT_EVENT, params)


# ---------------------------------------------------------------- webhook_messages
async def lock_message(conn: AsyncConnection, route: str, digest: bytes) -> None:
    """Serialise the copies of one signed message, also the first ones."""
    await conn.execute(_LOCK_MESSAGE, {"ns": WEBHOOK_LOCK_NS, "k": f"{route}:{digest.hex()}"})


async def message(conn: AsyncConnection, route: str, digest: bytes) -> Row[Any] | None:
    return (await conn.execute(_MESSAGE, {"r": route, "d": digest})).first()


async def insert_message(conn: AsyncConnection, route: str, digest: bytes, event_id: uuid.UUID) -> None:
    await conn.execute(_INSERT_MESSAGE, {"r": route, "d": digest, "e": event_id})


async def count_copy(conn: AsyncConnection, route: str, digest: bytes) -> None:
    await conn.execute(_COUNT_COPY, {"r": route, "d": digest})


async def mark_processed(conn: AsyncConnection, route: str, digest: bytes) -> None:
    await conn.execute(_MARK_PROCESSED, {"r": route, "d": digest})


# ---------------------------------------------------------------- returns and refunds
async def insert_return(
    conn: AsyncConnection, return_id: uuid.UUID, user_id: uuid.UUID, amount: int, now: datetime
) -> None:
    await conn.execute(_INSERT_RETURN, {"id": return_id, "u": user_id, "a": amount, "now": now})


async def user_return(conn: AsyncConnection, user_id: uuid.UUID, return_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_USER_RETURN, {"id": return_id, "u": user_id})).first()


async def insert_refund(
    conn: AsyncConnection,
    *,
    refund_id: uuid.UUID,
    kind: str,
    return_id: uuid.UUID | None,
    order_id: uuid.UUID,
    user_id: uuid.UUID,
    amount: int,
    now: datetime,
) -> None:
    params = {
        "id": refund_id,
        "k": kind,
        "r": return_id,
        "o": order_id,
        "u": user_id,
        "a": amount,
        "now": now,
    }
    await conn.execute(_INSERT_REFUND, params)


async def insert_return_refunds(
    conn: AsyncConnection,
    *,
    return_id: uuid.UUID,
    user_id: uuid.UUID,
    parts: Sequence[tuple[uuid.UUID, uuid.UUID, int]],
    now: datetime,
) -> None:
    """A return's refunds in one batch: `(refund_id, order_id, amount)` each (review R3)."""
    rows = [
        {"id": refund_id, "k": "RETURN", "r": return_id, "o": order_id, "u": user_id, "a": amount, "now": now}
        for refund_id, order_id, amount in parts
    ]
    await conn.execute(_INSERT_REFUND, rows)


async def refunds_of_return(conn: AsyncConnection, return_id: uuid.UUID) -> list[Row[Any]]:
    return list((await conn.execute(_REFUNDS_OF_RETURN, {"r": return_id})).all())


async def refund(conn: AsyncConnection, refund_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_REFUND, {"id": refund_id})).first()


async def lock_refund(conn: AsyncConnection, refund_id: uuid.UUID) -> Row[Any]:
    return (await conn.execute(_LOCK_REFUND, {"id": refund_id})).one()


async def due_refunds(conn: AsyncConnection, due: datetime, limit: int) -> list[Row[Any]]:
    return list((await conn.execute(_DUE_REFUNDS, {"due": due, "limit": limit})).all())


async def claim_refund(
    conn: AsyncConnection, refund_id: uuid.UUID, attempts: int, next_attempt: datetime
) -> None:
    await conn.execute(_CLAIM_REFUND, {"id": refund_id, "n": attempts, "next": next_attempt})


async def postpone_refund(conn: AsyncConnection, refund_id: uuid.UUID, until: datetime) -> None:
    await conn.execute(_POSTPONE_REFUND, {"id": refund_id, "next": until})


async def store_answer(
    conn: AsyncConnection,
    refund_id: uuid.UUID,
    *,
    event_id: uuid.UUID,
    state: str,
    code: str | None,
    refund_no: str | None,
) -> None:
    params = {"id": refund_id, "e": event_id, "state": state, "code": code, "no": refund_no}
    await conn.execute(_STORE_ANSWER, params)


async def wait_for_notify(
    conn: AsyncConnection, refund_id: uuid.UUID, *, now: datetime, event_id: uuid.UUID, refund_no: str | None
) -> None:
    await conn.execute(_WAIT, {"id": refund_id, "now": now, "e": event_id, "no": refund_no})


async def finish_refund(
    conn: AsyncConnection,
    refund_id: uuid.UUID,
    status: str,
    *,
    event_id: uuid.UUID,
    state: str,
    refund_no: str | None,
    code: str | None,
    finished_at: datetime | None,
) -> None:
    params = {
        "id": refund_id,
        "s": status,
        "e": event_id,
        "state": state,
        "no": refund_no,
        "code": code,
        "at": finished_at,
    }
    await conn.execute(_FINISH_REFUND, params)


async def hold_for_review(conn: AsyncConnection, refund_id: uuid.UUID) -> None:
    await conn.execute(_HOLD_FOR_REVIEW, {"id": refund_id})


async def report_paid(
    conn: AsyncConnection, refund_id: uuid.UUID, now: datetime, event_id: uuid.UUID | None
) -> None:
    await conn.execute(_REPORT_PAID, {"id": refund_id, "now": now, "e": event_id})


async def set_reversal(conn: AsyncConnection, refund_id: uuid.UUID, entry_id: uuid.UUID) -> None:
    await conn.execute(_SET_REVERSAL, {"id": refund_id, "e": entry_id})


async def unreversed(conn: AsyncConnection, limit: int) -> list[uuid.UUID]:
    return [r.id for r in await conn.execute(_UNREVERSED, {"limit": limit})]


async def overdue_refunds(conn: AsyncConnection, before: datetime, kind: str, limit: int) -> list[Row[Any]]:
    params = {"before": before, "kind": kind, "limit": limit}
    return list((await conn.execute(_OVERDUE, params)).all())


# ---------------------------------------------------------------- finance_cases, settlement_items
async def insert_case(
    conn: AsyncConnection,
    *,
    case_id: uuid.UUID,
    kind: str,
    subject_id: uuid.UUID,
    user_id: uuid.UUID | None,
    amount: int | None,
    code: str | None,
) -> bool:
    """False when this (kind, subject) already has a case."""
    params = {"id": case_id, "k": kind, "s": subject_id, "u": user_id, "a": amount, "c": code}
    return (await conn.execute(_INSERT_CASE, params)).first() is not None


async def movements(conn: AsyncConnection, kind: str, subject_id: uuid.UUID) -> int:
    """How many distinct movements settlement has reported for this payment or refund."""
    return int((await conn.execute(_MOVEMENTS, {"k": kind, "s": subject_id})).scalar_one())


async def insert_settlement_item(
    conn: AsyncConnection,
    *,
    item_id: uuid.UUID,
    kind: str,
    subject_id: uuid.UUID,
    amount: int,
    trade_no: str | None,
    settled_on: date,
) -> None:
    params = {"id": item_id, "k": kind, "s": subject_id, "a": amount, "t": trade_no, "d": settled_on}
    await conn.execute(_INSERT_ITEM, params)


async def payments_unsettled(
    conn: AsyncConnection, before: datetime, kind: str, limit: int
) -> list[Row[Any]]:
    params = {"before": before, "kind": kind, "limit": limit}
    return list((await conn.execute(_PAYMENTS_UNSETTLED, params)).all())


async def refunds_unsettled(conn: AsyncConnection, before: datetime, kind: str, limit: int) -> list[Row[Any]]:
    params = {"before": before, "kind": kind, "limit": limit}
    return list((await conn.execute(_REFUNDS_UNSETTLED, params)).all())

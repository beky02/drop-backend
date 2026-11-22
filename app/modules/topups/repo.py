"""SQL for the tables modules/topups owns: `topup_orders`, `payment_events`, `wallet_returns`,
`return_refunds`, `finance_cases`, `settlement_items`. Fixed statements only (bandit B608). Never `wallets` or
`ledger_entries` (modules/wallet).

Every SUM is cast to bigint: money never arrives in Python as a Decimal (rule 1).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any, Final

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

_ORDER_SELECT: Final = (
    "SELECT id, user_id, amount_santim, status, telebirr_trade_no, refunded_santim, created_at, paid_at, "
    "client_key, request_hash, credit_outcome, next_check_at FROM topup_orders "
)
_REFUND_SELECT: Final = (
    "SELECT id, kind, return_id, order_id, user_id, amount_santim, status, attempts, reversal_entry_id "
    "FROM return_refunds "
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
_MARK_UNPAID: Final = text(
    "UPDATE topup_orders SET status = :s, next_check_at = NULL WHERE id = :id AND status = 'PENDING'"
)
_STOP_CHECKING: Final = text("UPDATE topup_orders SET next_check_at = NULL WHERE id = :id")
_CHECK_NOW: Final = text("UPDATE topup_orders SET next_check_at = :now WHERE id = :id AND status <> 'PAID'")
_DUE_ORDERS: Final = text(
    "SELECT id, created_at FROM topup_orders "
    "WHERE next_check_at IS NOT NULL AND next_check_at <= :due AND status <> 'PAID' "
    "ORDER BY next_check_at LIMIT :limit FOR UPDATE SKIP LOCKED"
)
_CLAIM_ORDER: Final = text(
    "UPDATE topup_orders SET next_check_at = :next, check_count = check_count + 1 WHERE id = :id"
)
# Returns draw on credited orders only, newest payment first (plan D13). The lock and the room are two
# statements on purpose: the room must be read after the lock, in a fresh READ COMMITTED snapshot.
_LOCK_CREDITED: Final = text(
    "SELECT id FROM topup_orders WHERE user_id = :u AND status = 'PAID' AND credit_outcome = 'CREDITED' "
    "AND refunded_santim < amount_santim ORDER BY paid_at DESC, id DESC FOR UPDATE"
)
_ROOMS: Final = text(
    "SELECT o.id, o.amount_santim, coalesce((SELECT sum(r.amount_santim) FROM return_refunds r "
    "WHERE r.order_id = o.id AND r.status <> 'FAILED'), 0)::bigint AS committed_santim "
    "FROM topup_orders o "
    "WHERE o.user_id = :u AND o.status = 'PAID' AND o.credit_outcome = 'CREDITED' "
    "AND o.refunded_santim < o.amount_santim ORDER BY o.paid_at DESC, o.id DESC"
)
_ADD_REFUNDED: Final = text("UPDATE topup_orders SET refunded_santim = refunded_santim + :a WHERE id = :id")

# ---------------------------------------------------------------- payment_events
_INSERT_EVENT: Final = text(
    "INSERT INTO payment_events (id, source, raw_body, raw_bytes, body_size, signature_valid, "
    "merch_order_id, received_at) "
    "VALUES (:id, :s, CAST(:j AS jsonb), :b, :n, :v, :o, clock_timestamp())"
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
_DUE_REFUNDS: Final = text(
    _REFUND_SELECT + "WHERE status IN ('QUEUED','SENT') AND next_attempt_at <= :due "
    "ORDER BY next_attempt_at LIMIT :limit FOR UPDATE SKIP LOCKED"
)
_CLAIM_REFUND: Final = text(
    "UPDATE return_refunds SET status = 'SENT', attempts = :n, next_attempt_at = :next WHERE id = :id"
)
_FINISH_REFUND: Final = text(
    "UPDATE return_refunds SET status = :s, telebirr_refund_no = coalesce(:no, telebirr_refund_no), "
    "failure_code = :code, finished_at = :at WHERE id = :id"
)
_SET_REVERSAL: Final = text("UPDATE return_refunds SET reversal_entry_id = :e WHERE id = :id")
_UNREVERSED: Final = text(
    "SELECT r.id FROM return_refunds r "
    "WHERE r.kind = 'RETURN' AND r.status = 'FAILED' AND r.reversal_entry_id IS NULL "
    "AND NOT EXISTS (SELECT 1 FROM finance_cases c WHERE c.kind = :never AND c.subject_id = r.id) "
    "ORDER BY r.id LIMIT :limit"
)
_OVERDUE: Final = text(
    "SELECT r.id, r.user_id, r.amount_santim FROM return_refunds r "
    "WHERE r.status IN ('QUEUED','SENT') AND r.created_at <= :before "
    "AND NOT EXISTS (SELECT 1 FROM finance_cases c WHERE c.kind = :kind AND c.subject_id = r.id) "
    "ORDER BY r.id LIMIT :limit"
)

# ---------------------------------------------------------------- finance_cases, settlement_items
_INSERT_CASE: Final = text(
    "INSERT INTO finance_cases (id, kind, subject_id, user_id, amount_santim, code) "
    "VALUES (:id, :k, :s, :u, :a, :c) ON CONFLICT (kind, subject_id) DO NOTHING RETURNING 1"
)
_CASE_EXISTS: Final = text("SELECT EXISTS (SELECT 1 FROM finance_cases WHERE kind = :k AND subject_id = :s)")
_INSERT_ITEM: Final = text(
    "INSERT INTO settlement_items (id, kind, subject_id, amount_santim, trade_no, settled_on) "
    "VALUES (:id, :k, :s, :a, :t, :d) ON CONFLICT (kind, subject_id, settled_on, amount_santim) DO NOTHING"
)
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


async def claim_order(conn: AsyncConnection, order_id: uuid.UUID, next_check: datetime) -> None:
    await conn.execute(_CLAIM_ORDER, {"id": order_id, "next": next_check})


async def lock_credited_orders(conn: AsyncConnection, user_id: uuid.UUID) -> None:
    (await conn.execute(_LOCK_CREDITED, {"u": user_id})).all()


async def rooms(conn: AsyncConnection, user_id: uuid.UUID) -> list[Row[Any]]:
    return list((await conn.execute(_ROOMS, {"u": user_id})).all())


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
    size: int,
    valid: bool,
    merch_order_id: uuid.UUID | None,
) -> None:
    params = {
        "id": event_id,
        "s": source,
        "j": json.dumps(dict(parsed), ensure_ascii=False),
        "b": raw,
        "n": size,
        "v": valid,
        "o": merch_order_id,
    }
    await conn.execute(_INSERT_EVENT, params)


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


async def finish_refund(
    conn: AsyncConnection,
    refund_id: uuid.UUID,
    status: str,
    *,
    refund_no: str | None,
    code: str | None,
    finished_at: datetime | None,
) -> None:
    params = {"id": refund_id, "s": status, "no": refund_no, "code": code, "at": finished_at}
    await conn.execute(_FINISH_REFUND, params)


async def set_reversal(conn: AsyncConnection, refund_id: uuid.UUID, entry_id: uuid.UUID) -> None:
    await conn.execute(_SET_REVERSAL, {"id": refund_id, "e": entry_id})


async def unreversed(conn: AsyncConnection, never_kind: str, limit: int) -> list[uuid.UUID]:
    rows = await conn.execute(_UNREVERSED, {"never": never_kind, "limit": limit})
    return [r.id for r in rows]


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


async def case_exists(conn: AsyncConnection, kind: str, subject_id: uuid.UUID) -> bool:
    return bool((await conn.execute(_CASE_EXISTS, {"k": kind, "s": subject_id})).scalar_one())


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

"""SQL for the tables modules/topups owns: `topup_orders`, `payment_events`, `finance_cases`,
`settlement_items`, `webhook_messages`. Fixed statements only (bandit B608). Never `wallets` or
`ledger_entries` (modules/wallet). `wallet_returns` and `return_refunds` are retired (0008): nothing here.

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
    "SELECT id, user_id, amount_santim, status, telebirr_trade_no, created_at, paid_at, "
    "client_key, request_hash, credit_outcome, next_check_at FROM topup_orders "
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
    "telebirr_trade_no = coalesce(telebirr_trade_no, :t), next_check_at = NULL, check_lease_until = NULL "
    "WHERE id = :id"
)
_MARK_UNPAID: Final = text("UPDATE topup_orders SET status = :s WHERE id = :id AND status = 'PENDING'")
# Both end any lease too: the answer on its way then can't reschedule the order (B09b).
_STOP_CHECKING: Final = text(
    "UPDATE topup_orders SET next_check_at = NULL, check_lease_until = NULL WHERE id = :id"
)
# A notify that makes an order due ends any lease: the answer on its way then can't reschedule it (review X1).
_CHECK_NOW: Final = text(
    "UPDATE topup_orders SET next_check_at = :now, check_lease_until = NULL "
    "WHERE id = :id AND status <> 'PAID'"
)
_ORDERS_SINCE: Final = text(
    "SELECT created_at FROM topup_orders WHERE user_id = :u AND created_at >= :since "
    "ORDER BY created_at DESC LIMIT :limit"
)
# B09b: the run's queue, built once (no join, no lock) through the due index (0006): due and not leased.
# Payable orders first (R12 = A: created after :young_since), then the rest; inside each group fair per user
# (review R4): everyone's oldest due order before anyone's second.
_DUE_QUEUE: Final = text(
    "SELECT id FROM (SELECT id, next_check_at, created_at <= :young_since AS old, "
    "row_number() OVER (PARTITION BY user_id, created_at <= :young_since ORDER BY next_check_at, id) AS turn "
    "FROM topup_orders WHERE next_check_at <= :due AND status <> 'PAID' "
    "AND (check_lease_until IS NULL OR check_lease_until <= :due)) queue "
    "ORDER BY old, turn, next_check_at, id LIMIT :limit"
)
# Claimed by primary key, every condition checked again on the row that gets locked: another run, or a notify,
# may have moved it since the queue was built. Only the lease changes: `next_check_at` keeps its place.
_CLAIM: Final = text(
    "WITH claimed AS (SELECT id FROM topup_orders WHERE id = ANY(:ids) "
    "AND next_check_at <= :due AND status <> 'PAID' "
    "AND (check_lease_until IS NULL OR check_lease_until <= :due) FOR UPDATE SKIP LOCKED) "
    "UPDATE topup_orders o SET check_lease_until = :lease, check_count = o.check_count + 1 FROM claimed "
    "WHERE o.id = claimed.id RETURNING o.id, o.created_at, o.status, o.check_count"
)
# All three only while the claim is still ours (lease and count): a notify that made the order due since, or a
# later claim, wins (review X1).
_SCHEDULE_CHECK: Final = text(
    "UPDATE topup_orders SET next_check_at = :next, check_lease_until = NULL "
    "WHERE id = :id AND check_lease_until = :lease AND check_count = :count AND status <> 'PAID'"
)
_GIVE_UP: Final = text(
    "UPDATE topup_orders SET next_check_at = NULL, check_lease_until = NULL, "
    "status = CASE WHEN status = 'PENDING' THEN 'EXPIRED' ELSE status END "
    "WHERE id = :id AND check_lease_until = :lease AND check_count = :count AND status <> 'PAID'"
)
# Unanswered past 24 h (K2-10): its place moves to the slow gap, the lease stays until it ends.
_DEFER_CHECK: Final = text(
    "UPDATE topup_orders SET next_check_at = :next "
    "WHERE id = :id AND check_lease_until = :lease AND check_count = :count AND status <> 'PAID'"
)
# A cancelled run's killed calls (review finding 1): each only while its claim is still ours.
_RELEASE: Final = text(
    "UPDATE topup_orders o SET check_lease_until = NULL "
    "FROM unnest(CAST(:ids AS uuid[]), CAST(:counts AS int[])) AS c(id, n) "
    "WHERE o.id = c.id AND o.check_count = c.n AND o.check_lease_until = :lease"
)
_OLDEST_DUE: Final = text(
    "SELECT min(next_check_at) FROM topup_orders "
    "WHERE next_check_at IS NOT NULL AND next_check_at <= :due AND status <> 'PAID'"
)
# Each half has its partial index (0008). One order can't be in both: WAITING is PAID. `coming`: the waiting
# payments that will still be credited, so they fill the cap. `waiting`: all of them, for display.
_COMMITTED: Final = text(
    "SELECT (SELECT coalesce(sum(amount_santim), 0) FROM topup_orders "
    "WHERE user_id = :u AND credit_outcome = 'WAITING')::bigint AS waiting, "
    "(SELECT coalesce(sum(o.amount_santim), 0) FROM topup_orders o "
    "WHERE o.user_id = :u AND o.credit_outcome = 'WAITING' AND NOT EXISTS (SELECT 1 FROM finance_cases c "
    "WHERE c.subject_id = o.id AND c.kind IN ('SETTLEMENT_REFUND_UNEXPECTED', 'REFUND_NOTIFIED'))"
    ")::bigint AS coming, "
    "(SELECT coalesce(sum(amount_santim), 0) FROM topup_orders "
    "WHERE user_id = :u AND status = 'PENDING' AND created_at > :since "
    "AND id IS DISTINCT FROM CAST(:exclude AS uuid))::bigint AS reserved"
)
# To be credited: waiting, and telebirr hasn't told us (its report, a notify) that it refunded that order from
# its side: it would be paid twice, so that one is finance's. The case is the hold, and whoever opens it holds
# the wallet, as whoever credits does: a credit can't follow a refund it didn't see. Both lists are the same,
# the second one locked.
_WAITING: Final = text(
    "SELECT o.id, o.amount_santim FROM topup_orders o WHERE o.user_id = :u AND o.credit_outcome = 'WAITING' "
    "AND NOT EXISTS (SELECT 1 FROM finance_cases c "
    "WHERE c.subject_id = o.id AND c.kind IN ('SETTLEMENT_REFUND_UNEXPECTED', 'REFUND_NOTIFIED')) "
    "ORDER BY o.paid_at, o.id"
)
_LOCK_WAITING: Final = text(
    "SELECT o.id, o.amount_santim FROM topup_orders o WHERE o.user_id = :u AND o.credit_outcome = 'WAITING' "
    "AND NOT EXISTS (SELECT 1 FROM finance_cases c "
    "WHERE c.subject_id = o.id AND c.kind IN ('SETTLEMENT_REFUND_UNEXPECTED', 'REFUND_NOTIFIED')) "
    "ORDER BY o.paid_at, o.id FOR UPDATE OF o"
)
_REFUND_REPORTED: Final = text(
    "SELECT EXISTS (SELECT 1 FROM finance_cases c "
    "WHERE c.subject_id = :id AND c.kind IN ('SETTLEMENT_REFUND_UNEXPECTED', 'REFUND_NOTIFIED'))"
)
_MARK_CREDITED: Final = text(
    "UPDATE topup_orders SET credit_outcome = 'CREDITED' WHERE id = :id AND credit_outcome = 'WAITING'"
)
_USERS_WAITING: Final = text(
    "SELECT DISTINCT user_id FROM topup_orders WHERE credit_outcome = 'WAITING' "
    "AND (CAST(:after AS uuid) IS NULL OR user_id > CAST(:after AS uuid)) ORDER BY user_id LIMIT :limit"
)

# ---------------------------------------------------------------- payment_events
_INSERT_EVENT: Final = text(
    "INSERT INTO payment_events (id, source, raw_body, raw_bytes, body_size, body_sha256, signature_valid, "
    "merch_order_id, reported_state, reported_amount_santim, received_at) "
    "VALUES (:id, :s, CAST(:j AS jsonb), :b, :n, :h, :v, :o, :state, :amount, clock_timestamp())"
)

# ---------------------------------------------------------------- trade numbers (B09d, S2-12)
TRADE_LOCK_NS: Final = 0x5454  # "TT": its own two-int advisory lock space
_LOCK_TRADE: Final = text("SELECT pg_advisory_xact_lock(:ns, hashtext(:t))")

# ---------------------------------------------------------------- webhook_messages (review R6)
WEBHOOK_LOCK_NS: Final = 0x5748  # "WH": its own two-int advisory lock space
_LOCK_MESSAGE: Final = text("SELECT pg_advisory_xact_lock(:ns, hashtext(:k))")
_MESSAGE: Final = text(
    "SELECT copies, first_event_id, processed_at, parsed_event_id, refused_at FROM webhook_messages "
    "WHERE route = :r AND digest = :d"
)
_INSERT_MESSAGE: Final = text(
    "INSERT INTO webhook_messages (route, digest, first_event_id, parsed_event_id) VALUES (:r, :d, :e, :p)"
)
_SET_PARSED: Final = text(
    "UPDATE webhook_messages SET parsed_event_id = :e "
    "WHERE route = :r AND digest = :d AND parsed_event_id IS NULL"
)
_MARK_REFUSED: Final = text(
    "UPDATE webhook_messages SET refused_at = clock_timestamp() "
    "WHERE route = :r AND digest = :d AND refused_at IS NULL"
)
_COUNT_COPY: Final = text("UPDATE webhook_messages SET copies = copies + 1 WHERE route = :r AND digest = :d")
_MARK_PROCESSED: Final = text(
    "UPDATE webhook_messages SET processed_at = clock_timestamp() "
    "WHERE route = :r AND digest = :d AND processed_at IS NULL"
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


async def refund_reported(conn: AsyncConnection, order_id: uuid.UUID) -> bool:
    """Whether telebirr told us it refunded this order. Ask while holding the wallet."""
    return bool((await conn.execute(_REFUND_REPORTED, {"id": order_id})).scalar_one())


async def lock_order(conn: AsyncConnection, order_id: uuid.UUID) -> Row[Any]:
    return (await conn.execute(_LOCK_ORDER, {"id": order_id})).one()


async def find_and_lock_order(conn: AsyncConnection, order_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_LOCK_ORDER, {"id": order_id})).first()


async def lock_trade_no(conn: AsyncConnection, trade_no: str) -> None:
    """Serialise the settles that would give one trade number to an order, until commit: the second sees the
    first's commit in `trade_no_used` and never reaches the unique index, whose violation would put the trade
    number in the Postgres log (`DETAIL: Key (telebirr_trade_no)=(…)`). Taken last (after the wallet and the
    order), and nothing is waited for while it is held."""
    await conn.execute(_LOCK_TRADE, {"ns": TRADE_LOCK_NS, "t": trade_no})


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


async def due_queue(
    conn: AsyncConnection, due: datetime, young_since: datetime, limit: int
) -> list[uuid.UUID]:
    rows = await conn.execute(_DUE_QUEUE, {"due": due, "young_since": young_since, "limit": limit})
    return [row.id for row in rows]


async def claim(
    conn: AsyncConnection, order_ids: Sequence[uuid.UUID], due: datetime, lease: datetime
) -> list[Row[Any]]:
    """Those of `order_ids` still due and free, leased: `id, created_at, status, check_count`."""
    params = {"ids": list(order_ids), "due": due, "lease": lease}
    return list((await conn.execute(_CLAIM, params)).all())


async def schedule_check(
    conn: AsyncConnection, order_id: uuid.UUID, lease: datetime, count: int, next_check: datetime
) -> None:
    await conn.execute(_SCHEDULE_CHECK, {"id": order_id, "lease": lease, "count": count, "next": next_check})


async def give_up(conn: AsyncConnection, order_id: uuid.UUID, lease: datetime, count: int) -> None:
    await conn.execute(_GIVE_UP, {"id": order_id, "lease": lease, "count": count})


async def defer_check(
    conn: AsyncConnection, order_id: uuid.UUID, lease: datetime, count: int, next_check: datetime
) -> bool:
    """False: the claim isn't ours any more."""
    params = {"id": order_id, "lease": lease, "count": count, "next": next_check}
    return bool((await conn.execute(_DEFER_CHECK, params)).rowcount)


async def release(
    conn: AsyncConnection, order_ids: Sequence[uuid.UUID], counts: Sequence[int], lease: datetime
) -> None:
    await conn.execute(_RELEASE, {"ids": list(order_ids), "counts": list(counts), "lease": lease})


async def oldest_due(conn: AsyncConnection, due: datetime) -> datetime | None:
    found: datetime | None = (await conn.execute(_OLDEST_DUE, {"due": due})).scalar_one()
    return found


async def orders_since(
    conn: AsyncConnection, user_id: uuid.UUID, since: datetime, limit: int
) -> list[datetime]:
    rows = await conn.execute(_ORDERS_SINCE, {"u": user_id, "since": since, "limit": limit})
    return [r.created_at for r in rows]


async def committed(
    conn: AsyncConnection, user_id: uuid.UUID, reserved_since: datetime, exclude: uuid.UUID | None
) -> Row[Any]:
    """`waiting`: paid, not credited. `coming`: of those, what will be. `reserved`: still open, so maybe
    about to be paid."""
    params = {"u": user_id, "since": reserved_since, "exclude": exclude}
    return (await conn.execute(_COMMITTED, params)).one()


async def waiting(conn: AsyncConnection, user_id: uuid.UUID) -> list[Row[Any]]:
    """Paid and waiting for room, oldest payment first."""
    return list((await conn.execute(_WAITING, {"u": user_id})).all())


async def lock_waiting(conn: AsyncConnection, user_id: uuid.UUID) -> list[Row[Any]]:
    """The caller holds the wallet lock already."""
    return list((await conn.execute(_LOCK_WAITING, {"u": user_id})).all())


async def mark_credited(conn: AsyncConnection, order_id: uuid.UUID) -> None:
    await conn.execute(_MARK_CREDITED, {"id": order_id})


async def users_waiting(conn: AsyncConnection, after: uuid.UUID | None, limit: int) -> list[uuid.UUID]:
    return [row.user_id for row in await conn.execute(_USERS_WAITING, {"after": after, "limit": limit})]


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


async def insert_message(
    conn: AsyncConnection, route: str, digest: bytes, event_id: uuid.UUID, *, parsed: bool
) -> None:
    await conn.execute(
        _INSERT_MESSAGE, {"r": route, "d": digest, "e": event_id, "p": event_id if parsed else None}
    )


async def set_parsed(conn: AsyncConnection, route: str, digest: bytes, event_id: uuid.UUID) -> None:
    """The first copy that reads (B09d, S2-9). Set once (0010)."""
    await conn.execute(_SET_PARSED, {"r": route, "d": digest, "e": event_id})


async def mark_refused(conn: AsyncConnection, route: str, digest: bytes) -> None:
    """A malformed message was flagged (its case and hold are committed). Set once (0010)."""
    await conn.execute(_MARK_REFUSED, {"r": route, "d": digest})


async def count_copy(conn: AsyncConnection, route: str, digest: bytes) -> None:
    await conn.execute(_COUNT_COPY, {"r": route, "d": digest})


async def mark_processed(conn: AsyncConnection, route: str, digest: bytes) -> None:
    await conn.execute(_MARK_PROCESSED, {"r": route, "d": digest})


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

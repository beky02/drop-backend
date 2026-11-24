"""SQL of the admin reports (B11, plan §2.5). Reads only, fixed statements (bandit B608), always inside the
caller's REPEATABLE READ, READ ONLY snapshot; the tables belong to other modules and are read the way
`modules/invariants` reads them (plan D5). Money comes from `ledger_entries`; no personal data is read
(handles only, never a phone number or a support message).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Final

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

_DROP: Final = text(
    "SELECT d.id, d.status, d.start_at, d.started_at, d.closed_at, d.funding_checked_at, d.last_seq, "
    "coalesce(d.last_bid_hash, d.genesis_hash) AS head, p.name AS product_name, p.cost_santim, "
    "(SELECT min(a.at) FROM audit_log a WHERE a.entity = 'drop' AND a.entity_id = d.id "
    " AND a.action = 'drop.cancelled') AS cancelled_at "
    "FROM drops d JOIN products p ON p.id = d.product_id WHERE d.id = :d"
)
_REGISTRATIONS: Final = text(
    "SELECT count(*) AS n, count(*) FILTER (WHERE status = 'ACTIVE') AS active, "
    "count(*) FILTER (WHERE status = 'REFUNDED') AS refunded FROM registrations WHERE drop_id = :d"
)
_BIDS: Final = text(
    "SELECT count(*) AS n, count(DISTINCT user_id) AS bidders, "
    "count(*) FILTER (WHERE paid_with = 'BALANCE') AS balance, "
    "count(*) FILTER (WHERE paid_with = 'FREE_TOKEN') AS tokens, "
    "coalesce(sum(fee_santim) FILTER (WHERE paid_with = 'FREE_TOKEN'), 0) AS token_value "
    "FROM bids WHERE drop_id = :d"
)
# The drop's fee debits, reached through their links (each registration's `entry_ledger_entry_id`, each
# bid's `ledger_entry_id`: UNIQUE, so no ledger scan, money review I8) and kept only when the ledger row's own
# type and reference agree; then every reversal pointing at one of them (B05 money M2: net of disputes too).
_FEES: Final = text(
    "WITH debits AS ("
    "  SELECT l.id, l.type, -l.amount_santim AS santim FROM registrations r "
    "  JOIN ledger_entries l ON l.id = r.entry_ledger_entry_id "
    "  WHERE r.drop_id = :d AND l.type = 'ENTRY_FEE_DEBIT' AND l.ref_type = 'REGISTRATION' AND l.ref_id = :d "
    "  UNION ALL "
    "  SELECT l.id, l.type, -l.amount_santim FROM bids b JOIN ledger_entries l ON l.id = b.ledger_entry_id "
    "  WHERE b.drop_id = :d AND l.type = 'BID_DEBIT' AND l.ref_type = 'BID' AND l.ref_id = b.id"
    "), refunds AS ("
    "  SELECT r.type, r.amount_santim FROM ledger_entries r JOIN debits ON r.reverses_entry_id = debits.id"
    ") SELECT "
    "(SELECT coalesce(sum(santim), 0) FROM debits WHERE type = 'ENTRY_FEE_DEBIT') AS entry_fees, "
    "(SELECT coalesce(sum(santim), 0) FROM debits WHERE type = 'BID_DEBIT') AS bid_fees, "
    "(SELECT coalesce(sum(amount_santim), 0) FROM refunds WHERE type = 'ENTRY_FEE_REFUND') "
    "  AS entry_refunds, "
    "(SELECT coalesce(sum(amount_santim), 0) FROM refunds WHERE type = 'DROP_CANCEL_REFUND') "
    "  AS cancel_refunds, "
    "(SELECT coalesce(sum(amount_santim), 0) FROM refunds WHERE type = 'DISPUTE_REFUND') "
    "  AS dispute_refunds"
)
_AWARD: Final = text(
    "SELECT b.handle, a.fulfilment_status, c.status AS claim_status FROM awards a "
    "JOIN bids b ON b.id = a.winning_bid_id LEFT JOIN prize_claims c ON c.drop_id = a.drop_id "
    "WHERE a.drop_id = :d"
)
# Drops that ended in [s, e): closed by closed_at, cancelled by their cancel's audit time, postponed by the
# funding gate's time (the postponement sets it).
_ENDED: Final = text(
    "SELECT id FROM ("
    "  SELECT d.id, d.closed_at AS t FROM drops d "
    "  WHERE d.status IN ('AWARDED', 'NO_WINNER', 'FULFILLED', 'FORFEITED') "
    "  UNION ALL "
    "  SELECT d.id, (SELECT min(a.at) FROM audit_log a WHERE a.entity = 'drop' AND a.entity_id = d.id "
    "    AND a.action = 'drop.cancelled') FROM drops d WHERE d.status = 'CANCELLED' "
    "  UNION ALL "
    "  SELECT d.id, d.funding_checked_at FROM drops d WHERE d.status = 'POSTPONED'"
    ") ended WHERE t >= :s AND t < :e ORDER BY t, id"
)


async def drop(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_DROP, {"d": drop_id})).first()


async def registrations(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any]:
    return (await conn.execute(_REGISTRATIONS, {"d": drop_id})).one()


async def bids(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any]:
    return (await conn.execute(_BIDS, {"d": drop_id})).one()


async def fees(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any]:
    return (await conn.execute(_FEES, {"d": drop_id})).one()


async def award(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_AWARD, {"d": drop_id})).first()


async def ended_in(conn: AsyncConnection, start: datetime, end: datetime) -> list[uuid.UUID]:
    return [r.id for r in await conn.execute(_ENDED, {"s": start, "e": end})]


# ------------------------------------------------------------------ the compliance pack (plan D8)
_COUNTS: Final = text(
    "SELECT "
    "(SELECT count(*) FROM drops WHERE started_at >= :s AND started_at < :e) AS started, "
    "(SELECT count(*) FROM users WHERE created_at >= :s AND created_at < :e) AS new_users, "
    "(SELECT count(DISTINCT user_id) FROM registrations WHERE registered_at >= :s AND registered_at < :e) "
    "  AS joined, "
    "(SELECT count(DISTINCT user_id) FROM bids WHERE accepted_at >= :s AND accepted_at < :e) AS bidders, "
    "(SELECT count(DISTINCT user_id) FROM bid_attempts WHERE decided_at >= :s AND decided_at < :e) "
    "  AS tried, "
    "(SELECT count(DISTINCT user_id) FROM bid_attempts WHERE decided_at >= :s AND decided_at < :e "
    "   AND outcome = 'REJECTED' AND reason = 'LIMIT_REACHED_DAILY') AS daily_refused, "
    "(SELECT count(DISTINCT user_id) FROM bid_attempts WHERE decided_at >= :s AND decided_at < :e "
    "   AND outcome = 'REJECTED' AND reason = 'LIMIT_REACHED_MONTHLY') AS monthly_refused, "
    "(SELECT count(*) FROM free_tokens WHERE granted_at >= :s AND granted_at < :e) AS tokens_granted, "
    "(SELECT count(*) FROM free_tokens WHERE used_at >= :s AND used_at < :e) AS tokens_used, "
    "(SELECT count(*) FROM free_tokens WHERE expires_at >= :s AND expires_at < least(:e, :now) "
    "   AND used_at IS NULL AND voided_reason IS NULL) AS tokens_expired, "
    "(SELECT count(*) FROM awards WHERE closed_at >= :s AND closed_at < :e) AS awards, "
    "(SELECT count(*) FROM prize_claims WHERE delivered_at >= :s AND delivered_at < :e) AS delivered, "
    "(SELECT count(*) FROM audit_log WHERE action = 'claim.forfeited' AND at >= :s AND at < :e) AS forfeited"
)
_LEDGER_BY_TYPE: Final = text(
    "SELECT type, count(*) AS n, coalesce(sum(amount_santim), 0) AS santim FROM ledger_entries "
    "WHERE created_at >= :s AND created_at < :e GROUP BY type"
)
# Reversals of fee debits created in the period, whatever the debit's date.
_FEE_REFUNDS: Final = text(
    "SELECT coalesce(sum(r.amount_santim), 0) FROM ledger_entries r JOIN ledger_entries d "
    "ON d.id = r.reverses_entry_id WHERE r.created_at >= :s AND r.created_at < :e "
    "AND d.type IN ('ENTRY_FEE_DEBIT', 'BID_DEBIT')"
)
# Each user's net fees in the period: fee debits minus the reversals of fee debits, both by their own dates.
_NET_SPENDS: Final = text(
    "SELECT user_id, sum(santim) AS net FROM ("
    "  SELECT user_id, -amount_santim AS santim FROM ledger_entries "
    "  WHERE type IN ('ENTRY_FEE_DEBIT', 'BID_DEBIT') AND created_at >= :s AND created_at < :e "
    "  UNION ALL "
    "  SELECT r.user_id, -r.amount_santim FROM ledger_entries r "
    "  JOIN ledger_entries d ON d.id = r.reverses_entry_id "
    "  WHERE d.type IN ('ENTRY_FEE_DEBIT', 'BID_DEBIT') AND r.created_at >= :s AND r.created_at < :e"
    ") spend GROUP BY user_id HAVING sum(santim) > 0"
)
_BREAKS: Final = text(
    "SELECT data->>'duration' AS duration, count(*) AS n FROM audit_log "
    "WHERE action = 'limits.break_started' AND at >= :s AND at < :e GROUP BY 1"
)
_CASES: Final = text(
    "SELECT category, count(*) AS n FROM support_cases WHERE created_at >= :s AND created_at < :e GROUP BY 1"
)
# Money review L4: a month is complete once its end + 5 min has passed on the DB clock, no LIVE drop is still
# due to end in it, and no transaction of this role from before its end is open (the daily root's rule).
_COMPLETE: Final = text(
    "SELECT clock_timestamp() >= CAST(:e AS timestamptz) + interval '5 minutes' "
    "AND NOT EXISTS (SELECT 1 FROM drops WHERE status IN ('LIVE', 'CLOSED') AND deadline_at < :e) "
    "AND NOT EXISTS (SELECT 1 FROM pg_stat_activity WHERE datname = current_database() "
    "  AND usename = current_user AND backend_type = 'client backend' AND pid <> pg_backend_pid() "
    "  AND xact_start < :e)"
)
_ROOTS: Final = text(
    "SELECT day, root_hash FROM daily_roots WHERE day >= :first AND day < :after ORDER BY day"
)


async def counts(conn: AsyncConnection, start: datetime, end: datetime, now: datetime) -> Row[Any]:
    return (await conn.execute(_COUNTS, {"s": start, "e": end, "now": now})).one()


async def ledger_by_type(conn: AsyncConnection, start: datetime, end: datetime) -> dict[str, tuple[int, int]]:
    rows = await conn.execute(_LEDGER_BY_TYPE, {"s": start, "e": end})
    return {r.type: (int(r.n), int(r.santim)) for r in rows}


async def fee_refunds(conn: AsyncConnection, start: datetime, end: datetime) -> int:
    return int((await conn.execute(_FEE_REFUNDS, {"s": start, "e": end})).scalar_one())


async def net_spends(conn: AsyncConnection, start: datetime, end: datetime) -> list[int]:
    return [int(r.net) for r in await conn.execute(_NET_SPENDS, {"s": start, "e": end})]


async def breaks(conn: AsyncConnection, start: datetime, end: datetime) -> dict[str, int]:
    return {str(r.duration): int(r.n) for r in await conn.execute(_BREAKS, {"s": start, "e": end})}


async def cases(conn: AsyncConnection, start: datetime, end: datetime) -> dict[str, int]:
    return {str(r.category): int(r.n) for r in await conn.execute(_CASES, {"s": start, "e": end})}


async def complete(conn: AsyncConnection, end: datetime) -> bool:
    return bool((await conn.execute(_COMPLETE, {"e": end})).scalar_one())


async def roots(conn: AsyncConnection, first: Any, after: Any) -> list[Row[Any]]:
    return list((await conn.execute(_ROOTS, {"first": first, "after": after})).all())

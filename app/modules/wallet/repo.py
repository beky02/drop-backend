"""SQL for wallets and ledger_entries. Only modules/wallet may write these tables (CLAUDE.md boundaries)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Final

from sqlalchemy import CursorResult, TextClause, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.shared.db import FLAG_OFF_SQLSTATE, LOCK_TIMEOUT_SQLSTATE, sqlstate_of
from app.shared.errors import ErrorCode, ProblemError

_FIND_ENTRY_SQL = text(
    "SELECT id, user_id, type, amount_santim, balance_before_santim, balance_after_santim, "
    "ref_type, ref_id, idempotency_key, wallet_version, reverses_entry_id, created_at FROM ledger_entries "
    "WHERE user_id = :u AND idempotency_key = :k"
)
_GET_ENTRY_SQL = text(
    "SELECT id, user_id, type, amount_santim, balance_before_santim, balance_after_santim, "
    "ref_type, ref_id, idempotency_key, wallet_version, reverses_entry_id, created_at FROM ledger_entries "
    "WHERE id = :id"
)


# ---------------------------------------------------------------- the history page (B09; B24 presentation)
# One statement reads a page and what each line is about, so the `reference` shown and the one `q` searches
# are the same column. A line is about its own ref; a refund is about the debit it gives back (the same
# user's), so it carries that debit's reference whatever ref its caller booked. Read only: `bids`, `drops`
# and `products` are joined on their primary keys (as `support`, `public_log` and `reports` read them), and
# a bid only if it is the line's own user's. The scan is this user's rows on UNIQUE (user_id,
# wallet_version), newest first. `starts_with`, never LIKE: no character of `q` is a wildcard.
_PAGE_HEAD: Final = (
    "SELECT * FROM (SELECT e.id, e.type, e.amount_santim, e.balance_after_santim, e.created_at, "
    "e.wallet_version, d.id AS drop_id, d.code AS drop_code, p.name AS product_name, b.bid_number, "
    "CASE WHEN b.id IS NOT NULL THEN 'DRP-' || substr(d.code, 4) || '-B' || lpad(b.bid_number::text, 2, '0') "
    "WHEN d.id IS NOT NULL THEN 'DRP-' || substr(d.code, 4) || '-E' "
    "WHEN e.type = 'TOPUP_CREDIT' THEN 'TB-' || upper(right(e.ref_id::text, 6)) "
    "WHEN e.type = 'TEST_CREDIT' THEN 'DEMO-' || upper(right(e.ref_id::text, 6)) "
    "WHEN e.type = 'ADMIN_ADJUSTMENT' THEN 'ADJ-' || upper(right(e.ref_id::text, 6)) END AS reference "
    "FROM ledger_entries e "
    "LEFT JOIN ledger_entries r ON r.id = e.reverses_entry_id AND r.user_id = e.user_id "
    "LEFT JOIN bids b ON coalesce(r.ref_type, e.ref_type) = 'BID' AND b.id = coalesce(r.ref_id, e.ref_id) "
    "AND b.user_id = e.user_id "
    "LEFT JOIN drops d ON d.id = CASE coalesce(r.ref_type, e.ref_type) WHEN 'BID' THEN b.drop_id "
    "WHEN 'REGISTRATION' THEN coalesce(r.ref_id, e.ref_id) END "
    "LEFT JOIN products p ON p.id = d.product_id "
    "WHERE e.user_id = :u AND e.wallet_version < :before) x "
)
_PAGE_TYPES: Final = "x.type = ANY(CAST(:types AS text[]))"
_PAGE_PREFIX: Final = "starts_with(x.reference, :prefix)"
_PAGE_TAIL: Final = "ORDER BY x.wallet_version DESC LIMIT :limit"
_PAGE: Final = {  # (types?, prefix?): four fixed statements, nothing built from input
    (False, False): text(_PAGE_HEAD + _PAGE_TAIL),
    (True, False): text(f"{_PAGE_HEAD}WHERE {_PAGE_TYPES} {_PAGE_TAIL}"),
    (False, True): text(f"{_PAGE_HEAD}WHERE {_PAGE_PREFIX} {_PAGE_TAIL}"),
    (True, True): text(f"{_PAGE_HEAD}WHERE {_PAGE_TYPES} AND {_PAGE_PREFIX} {_PAGE_TAIL}"),
}


async def ledger_page(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    before_version: int,
    limit: int,
    *,
    types: tuple[str, ...] | None = None,
    prefix: str | None = None,
) -> list[dict[str, Any]]:
    """Up to `limit` of the user's lines below `before_version`, newest first: of `types` only, and only those
    whose reference starts with `prefix` (upper case), when given."""
    params: dict[str, Any] = {"u": user_id, "before": before_version, "limit": limit}
    if types is not None:
        params["types"] = list(types)
    if prefix is not None:
        params["prefix"] = prefix
    rows = await conn.execute(_PAGE[(types is not None, prefix is not None)], params)
    return [dict(r._mapping) for r in rows]


QUERY_CANCELED: Final = "57014"  # the statement's own `statement_timeout` ran out (55P03: NOWAIT missed)
CHECK_VIOLATION: Final = "23514"
# 0001's `reject_test_credit_outside_test()` (fail closed outside dev, test and staging). Other triggers raise
# `check_violation` too, so the guard's own message (an applied migration: it never changes) tells it apart.
DEMO_MONEY_REFUSED: Final = "TEST_CREDIT is not allowed"


def is_demo_money_refusal(exc: DBAPIError) -> bool:
    """B16a: the database refused a `TEST_CREDIT` row because this deployment allows no demo money."""
    return sqlstate_of(exc) == CHECK_VIOLATION and DEMO_MONEY_REFUSED in str(exc.orig)


class WalletBusyError(ProblemError):
    """B09c: the wallet is held by another transaction and the caller won't wait (longer) for it: 503 +
    `Retry-After`. The statement failed, so the transaction is aborted: nothing of it can be committed. Inside
    a savepoint (`spend`'s default, the join's), only the savepoint is rolled back, and the transaction goes
    on with its own `statement_timeout` (B09l finding 8)."""

    def __init__(self) -> None:
        super().__init__(ErrorCode.INTERNAL, 503, "busy, retry shortly", retry_after=1)


_LOCK_SQL = text("SELECT balance_santim, version FROM wallets WHERE user_id = :u FOR UPDATE")
# B09c (R13 = A): a bid never waits for the wallet while it holds the drop. Same single statement as a plain
# lock, so the hot path gains no round trip. NOWAIT is for the row lock only (the table lock is ordinary).
_LOCK_NOWAIT_SQL = text("SELECT balance_santim, version FROM wallets WHERE user_id = :u FOR UPDATE NOWAIT")
# A true bound (the join): `lock_timeout` counts each lock wait on its own, so a chain of writers renews it;
# `statement_timeout` counts the statement. The first statement sets it and returns the old value. The lock
# statement puts that back: its own timer was armed when it started, so this shortens nothing, and the LEFT
# JOIN puts it back also when there is no wallet. If the timer runs out (57014), the transaction is aborted.
_SET_TIMEOUT_SQL = text(
    "WITH prev AS MATERIALIZED (SELECT current_setting('statement_timeout') AS was) "
    "SELECT was, set_config('statement_timeout', CAST(:wait AS text), true) FROM prev"
)
_LOCK_TIMED_SQL = text(
    "WITH locked AS MATERIALIZED "
    "(SELECT balance_santim, version FROM wallets WHERE user_id = :u FOR UPDATE) "
    "SELECT locked.balance_santim, locked.version, set_config('statement_timeout', CAST(:was AS text), true) "
    "FROM (SELECT 1) AS one LEFT JOIN locked ON true"
)


async def lock_wallet(
    conn: AsyncConnection, user_id: uuid.UUID, *, wait_ms: int | None = None
) -> tuple[int, int] | None:
    """`SELECT … FOR UPDATE` the wallet row: (balance, version), or None if the user has no wallet yet.

    `wait_ms`: None waits as the transaction's `lock_timeout` allows; 0 never waits (`NOWAIT`); n > 0 waits
    at most n ms in all, however many writers queue on the wallet. A miss raises `WalletBusyError`."""
    if wait_ms is None:
        result = await conn.execute(_LOCK_SQL, {"u": user_id})
    elif wait_ms == 0:
        result = await _busy_as_503(conn, _LOCK_NOWAIT_SQL, {"u": user_id}, LOCK_TIMEOUT_SQLSTATE)
    else:
        was = (await conn.execute(_SET_TIMEOUT_SQL, {"wait": f"{wait_ms}ms"})).scalar_one()
        result = await _busy_as_503(conn, _LOCK_TIMED_SQL, {"u": user_id, "was": was}, QUERY_CANCELED)
    row = result.first()
    return None if row is None or row[0] is None else (int(row[0]), int(row[1]))


async def _busy_as_503(
    conn: AsyncConnection, sql: TextClause, params: dict[str, Any], busy_state: str
) -> CursorResult[Any]:
    try:
        return await conn.execute(sql, params)
    except DBAPIError as exc:
        if sqlstate_of(exc) == busy_state:
            raise WalletBusyError from exc
        raise


async def create_wallet(conn: AsyncConnection, user_id: uuid.UUID) -> None:
    await conn.execute(
        text("INSERT INTO wallets (user_id) VALUES (:u) ON CONFLICT (user_id) DO NOTHING"), {"u": user_id}
    )


async def read_balance(conn: AsyncConnection, user_id: uuid.UUID) -> int:
    row = (
        await conn.execute(text("SELECT balance_santim FROM wallets WHERE user_id = :u"), {"u": user_id})
    ).first()
    return 0 if row is None else int(row[0])


async def find_entry(conn: AsyncConnection, user_id: uuid.UUID, idem_key: str) -> dict[str, Any] | None:
    row = (
        await conn.execute(
            _FIND_ENTRY_SQL,
            {"u": user_id, "k": idem_key},
        )
    ).first()
    return None if row is None else dict(row._mapping)


async def get_entry(conn: AsyncConnection, entry_id: uuid.UUID) -> dict[str, Any] | None:
    row = (await conn.execute(_GET_ENTRY_SQL, {"id": entry_id})).first()
    return None if row is None else dict(row._mapping)


async def insert_entry(
    conn: AsyncConnection,
    *,
    entry_id: uuid.UUID,
    user_id: uuid.UUID,
    type_: str,
    amount: int,
    before: int,
    after: int,
    ref_type: str,
    ref_id: uuid.UUID,
    idem_key: str,
    wallet_version: int,
    reverses_entry_id: uuid.UUID | None,
) -> datetime:
    """Insert one ledger row. A paid debit refused by the ADR-009 flag trigger raises 409 `FLAG_OFF`."""
    try:
        result = await conn.execute(
            text(
                "INSERT INTO ledger_entries (id, user_id, type, amount_santim, balance_before_santim, "
                "balance_after_santim, ref_type, ref_id, idempotency_key, wallet_version, reverses_entry_id) "
                "VALUES (:id, :u, :t, :a, :b, :af, :rt, :rid, :k, :v, :rev) RETURNING created_at"
            ),
            {
                "id": entry_id,
                "u": user_id,
                "t": type_,
                "a": amount,
                "b": before,
                "af": after,
                "rt": ref_type,
                "rid": ref_id,
                "k": idem_key,
                "v": wallet_version,
                "rev": reverses_entry_id,
            },
        )
    except DBAPIError as exc:
        if sqlstate_of(exc) == FLAG_OFF_SQLSTATE:
            raise ProblemError(ErrorCode.FLAG_OFF, 409) from None
        raise
    created_at = result.scalar_one()
    if not isinstance(created_at, datetime):  # pragma: no cover - asyncpg contract
        raise TypeError("created_at is not a datetime")
    return created_at


async def set_balance(conn: AsyncConnection, user_id: uuid.UUID, balance: int, version: int) -> None:
    await conn.execute(
        text("UPDATE wallets SET balance_santim = :b, version = :v WHERE user_id = :u"),
        {"b": balance, "v": version, "u": user_id},
    )


# ---------------------------------------------------------------- B10: refund notices (read only)
# What a postponed or cancelled drop gave back to each of its users: the entry fee refunds (ref = the drop)
# and the bid fee refunds (ref = each bid). Filtered by user first, so the (user_id, created_at) index serves
# it.
_DROP_REFUNDS: Final = text(
    "SELECT user_id, sum(amount_santim)::bigint AS santim FROM ledger_entries "
    "WHERE user_id = ANY(:users) AND ("
    "(type = 'ENTRY_FEE_REFUND' AND ref_type = 'REGISTRATION' AND ref_id = :d) "
    "OR (type = 'DROP_CANCEL_REFUND' AND ref_type = 'BID' AND ref_id = ANY(:bids))) GROUP BY user_id"
)


async def drop_refunds(
    conn: AsyncConnection, drop_id: uuid.UUID, user_ids: list[uuid.UUID], bid_ids: list[uuid.UUID]
) -> dict[uuid.UUID, int]:
    rows = await conn.execute(_DROP_REFUNDS, {"users": user_ids, "d": drop_id, "bids": bid_ids})
    return {r.user_id: int(r.santim) for r in rows}

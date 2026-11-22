"""SQL for wallets and ledger_entries. Only modules/wallet may write these tables (CLAUDE.md boundaries)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.shared.db import FLAG_OFF_SQLSTATE, sqlstate_of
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


_PAGE_SQL = text(
    "SELECT id, user_id, type, amount_santim, balance_before_santim, balance_after_santim, "
    "ref_type, ref_id, idempotency_key, wallet_version, reverses_entry_id, created_at FROM ledger_entries "
    "WHERE user_id = :u AND wallet_version < :before ORDER BY wallet_version DESC LIMIT :limit"
)


async def ledger_page(
    conn: AsyncConnection, user_id: uuid.UUID, before_version: int, limit: int
) -> list[dict[str, Any]]:
    rows = await conn.execute(_PAGE_SQL, {"u": user_id, "before": before_version, "limit": limit})
    return [dict(r._mapping) for r in rows]


_LOCK_SQL = text("SELECT balance_santim, version FROM wallets WHERE user_id = :u FOR UPDATE")
# The same lock with its own, shorter `lock_timeout`, in one statement (a bid gains no round trip, review R3):
# `prev` reads the transaction's timeout, `short` lowers it, `locked` can only run after that (its one-time
# filter reads `short`), and the final SELECT puts the old value back, also when there is no wallet. A wait
# that runs out is 55P03: the transaction is aborted, so there is nothing to put back.
_LOCK_BRIEFLY_SQL = text(
    "WITH prev AS MATERIALIZED (SELECT current_setting('lock_timeout') AS was), "
    "short AS MATERIALIZED "
    "(SELECT was, set_config('lock_timeout', CAST(:wait AS text), true) AS applied FROM prev), "
    "locked AS MATERIALIZED (SELECT balance_santim, version FROM wallets "
    "WHERE user_id = :u AND (SELECT applied FROM short) IS NOT NULL FOR UPDATE) "
    "SELECT locked.balance_santim, locked.version, set_config('lock_timeout', short.was, true) "
    "FROM short LEFT JOIN locked ON true"
)


async def lock_wallet(
    conn: AsyncConnection, user_id: uuid.UUID, *, wait_ms: int | None = None
) -> tuple[int, int] | None:
    """`SELECT … FOR UPDATE` the wallet row: (balance, version), or None if the user has no wallet yet.
    `wait_ms` bounds the wait for this one lock (→ 55P03)."""
    if wait_ms is None:
        result = await conn.execute(_LOCK_SQL, {"u": user_id})
    else:
        result = await conn.execute(_LOCK_BRIEFLY_SQL, {"u": user_id, "wait": f"{wait_ms}ms"})
    row = result.first()
    return None if row is None or row[0] is None else (int(row[0]), int(row[1]))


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


_INSERT_ENTRIES_SQL = text(
    "INSERT INTO ledger_entries (id, user_id, type, amount_santim, balance_before_santim, "
    "balance_after_santim, ref_type, ref_id, idempotency_key, wallet_version, reverses_entry_id) "
    "VALUES (:id, :u, :t, :a, :b, :af, :rt, :rid, :k, :v, NULL)"
)
_SET_BALANCE_SQL = text("UPDATE wallets SET balance_santim = :af, version = :v WHERE user_id = :u")


async def insert_entries(conn: AsyncConnection, rows: list[dict[str, Any]]) -> None:
    """Several ledger rows of one wallet and its projection, each in one batch. The projection still moves a
    version at a time (`wallets_follow_ledger`), so the rows come first."""
    await conn.execute(_INSERT_ENTRIES_SQL, rows)
    await conn.execute(_SET_BALANCE_SQL, [{"af": r["af"], "v": r["v"], "u": r["u"]} for r in rows])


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

"""SQL for wallets and ledger_entries. Only modules/wallet may write these tables (CLAUDE.md boundaries)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

_ENTRY_COLS = (
    "id, user_id, type, amount_santim, balance_before_santim, balance_after_santim, "
    "ref_type, ref_id, idempotency_key, created_at"
)


async def lock_wallet(conn: AsyncConnection, user_id: uuid.UUID) -> int | None:
    """`SELECT … FOR UPDATE` the wallet row; its balance, or None if the user has no wallet yet."""
    row = (
        await conn.execute(
            text("SELECT balance_santim FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": user_id}
        )
    ).first()
    return None if row is None else int(row[0])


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
            text(f"SELECT {_ENTRY_COLS} FROM ledger_entries WHERE user_id = :u AND idempotency_key = :k"),  # noqa: S608
            {"u": user_id, "k": idem_key},
        )
    ).first()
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
) -> datetime:
    created_at = (
        await conn.execute(
            text(
                "INSERT INTO ledger_entries (id, user_id, type, amount_santim, balance_before_santim, "
                "balance_after_santim, ref_type, ref_id, idempotency_key) "
                "VALUES (:id, :u, :t, :a, :b, :af, :rt, :rid, :k) RETURNING created_at"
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
            },
        )
    ).scalar_one()
    if not isinstance(created_at, datetime):  # pragma: no cover - asyncpg contract
        raise TypeError("created_at is not a datetime")
    return created_at


async def set_balance(conn: AsyncConnection, user_id: uuid.UUID, balance: int) -> None:
    await conn.execute(
        text("UPDATE wallets SET balance_santim = :b, version = version + 1 WHERE user_id = :u"),
        {"b": balance, "u": user_id},
    )

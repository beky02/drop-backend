"""SQL for `support_cases` (owned here) and the reads a case is checked with. Fixed statements only (B608)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Final

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

# A published drop (the REST rule: not DRAFT, its product has an image).
_PUBLIC_DROP: Final = text(
    "SELECT 1 FROM drops d JOIN products p ON p.id = d.product_id "
    "WHERE d.id = :d AND d.status <> 'DRAFT' AND cardinality(p.images) > 0"
)
_OWN_BIDS: Final = text("SELECT id, drop_id FROM bids WHERE id = ANY(:ids) AND user_id = :u")
_INSERT: Final = text(
    "INSERT INTO support_cases (id, user_id, category, drop_id, bid_ids, message) "
    "VALUES (:id, :u, :c, :d, CAST(:bids AS uuid[]), :m) RETURNING created_at"
)
_COLS: Final = (
    "c.id, c.user_id, u.handle, c.category, c.drop_id, c.bid_ids, c.message, c.status, c.created_at "
    "FROM support_cases c JOIN users u ON u.id = c.user_id "
)
_PAGE: Final = text("SELECT " + _COLS + "ORDER BY c.created_at DESC, c.id DESC LIMIT :n")
_PAGE_AFTER: Final = text(
    "SELECT " + _COLS + "WHERE (c.created_at, c.id) < (:t, :i) ORDER BY c.created_at DESC, c.id DESC LIMIT :n"
)


async def is_public_drop(conn: AsyncConnection, drop_id: uuid.UUID) -> bool:
    return (await conn.execute(_PUBLIC_DROP, {"d": drop_id})).first() is not None


async def own_bids(conn: AsyncConnection, user_id: uuid.UUID, bid_ids: list[uuid.UUID]) -> list[Row[Any]]:
    return list((await conn.execute(_OWN_BIDS, {"ids": bid_ids, "u": user_id})).all())


async def insert(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    user_id: uuid.UUID,
    category: str,
    drop_id: uuid.UUID | None,
    bid_ids: list[uuid.UUID],
    message: str,
) -> datetime:
    params = {"id": case_id, "u": user_id, "c": category, "d": drop_id, "bids": bid_ids, "m": message}
    created: datetime = (await conn.execute(_INSERT, params)).scalar_one()
    return created


async def page(conn: AsyncConnection, after: tuple[datetime, uuid.UUID] | None, limit: int) -> list[Row[Any]]:
    if after is None:
        return list((await conn.execute(_PAGE, {"n": limit})).all())
    return list((await conn.execute(_PAGE_AFTER, {"t": after[0], "i": after[1], "n": limit})).all())

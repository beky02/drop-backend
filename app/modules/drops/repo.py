"""SQL for `drops` and `products` (modules/drops owns both). Fixed statements only (bandit B608).

Public reads never return DRAFT drops, nor a drop whose product has no image (create/publish refuse those, so
only a pre-0003 dev row could; it is hidden rather than breaking the list).
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any, Final

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

_COLS: Final = (
    "d.id, d.product_id, d.status, d.registration_opens_at, d.start_at, d.fee_ladder_santim, d.phases, "
    "d.max_duration_s, d.min_registrations, d.entry_fee_santim, d.started_at, d.deadline_at, d.last_seq, "
    "d.leader_user_id, d.closed_at, p.name AS p_name, p.images AS p_images, p.specs AS p_specs, "
    "p.condition AS p_condition, p.warranty AS p_warranty, p.reference_price_santim AS p_reference_price, "
    "p.reference_source AS p_reference_source, p.retailer_reference AS p_retailer_reference, "
    "p.delivery_terms AS p_delivery_terms, p.cost_santim AS p_cost"
)
_FROM: Final = " FROM drops d JOIN products p ON p.id = d.product_id "
_PUBLIC: Final = "d.status <> 'DRAFT' AND cardinality(p.images) > 0"

_GET_PUBLIC: Final = text(f"SELECT {_COLS}{_FROM}WHERE d.id = :id AND {_PUBLIC}")
_GET_ANY: Final = text(f"SELECT {_COLS}{_FROM}WHERE d.id = :id")
# publish: the drop FOR UPDATE (rule 3) and its product FOR SHARE, so the image checked can't vanish mid-tx
_LOCK_UPDATE: Final = text(f"SELECT {_COLS}{_FROM}WHERE d.id = :id FOR UPDATE OF d FOR SHARE OF p")
_LIST: Final = {
    ("asc", False): text(
        f"SELECT {_COLS}{_FROM}WHERE d.status = ANY(:statuses) AND {_PUBLIC} "
        "ORDER BY d.start_at, d.id LIMIT :limit"
    ),
    ("asc", True): text(
        f"SELECT {_COLS}{_FROM}WHERE d.status = ANY(:statuses) AND {_PUBLIC} "
        "AND (d.start_at, d.id) > (:after_start, :after_id) ORDER BY d.start_at, d.id LIMIT :limit"
    ),
    ("desc", False): text(
        f"SELECT {_COLS}{_FROM}WHERE d.status = ANY(:statuses) AND {_PUBLIC} "
        "ORDER BY d.start_at DESC, d.id DESC LIMIT :limit"
    ),
    ("desc", True): text(
        f"SELECT {_COLS}{_FROM}WHERE d.status = ANY(:statuses) AND {_PUBLIC} "
        "AND (d.start_at, d.id) < (:after_start, :after_id) ORDER BY d.start_at DESC, d.id DESC LIMIT :limit"
    ),
}
_ADMIN_LIST: Final = text(f"SELECT {_COLS}{_FROM}ORDER BY d.start_at DESC, d.id DESC")

# The join/leave lock (TDD §5.5): FOR SHARE conflicts with the engine's FOR UPDATE at start, so a join either
# commits before the drop goes LIVE or sees it LIVE. Many joins share it at once.
_LOCK_SHARE: Final = text(
    "SELECT id, status, registration_opens_at, start_at, entry_fee_santim, last_seq "
    "FROM drops WHERE id = :id FOR SHARE"
)
# Unlocked pre-check for join/leave (no lock, so a burst of late joins never queues on the drop row at the
# start): status and window with the DB clock in the same statement.
_PEEK: Final = text(
    "SELECT status, registration_opens_at, start_at, date_trunc('milliseconds', clock_timestamp()) AS now "
    "FROM drops WHERE id = :id"
)
_PRODUCT: Final = text("SELECT id, images FROM products WHERE id = :id FOR SHARE")  # held until commit
# The bid lock (TDD §5.2, B06): FOR UPDATE serialises every bid and the close on this row.
_LOCK_BID: Final = text(
    "SELECT id, status, start_at, fee_ladder_santim, phases, max_duration_s, started_at, deadline_at, "
    "paused_total_ms, last_seq, leader_user_id, last_bid_hash, genesis_hash "
    "FROM drops WHERE id = :id FOR UPDATE"
)
# The bid's projection update. `last_seq = :prev` and LIVE: the caller holds the row, so this guards against a
# caller bug, not a race. The genesis hash is filled once (the first bid computes it from the frozen terms
# when the start didn't set it: B06 plan D6).
_RECORD_BID: Final = text(
    "UPDATE drops SET last_seq = :seq, leader_user_id = :u, deadline_at = :dl, last_bid_hash = :h, "
    "genesis_hash = coalesce(genesis_hash, :g), version = version + 1 "
    "WHERE id = :id AND last_seq = :prev AND status = 'LIVE'"
)
_INSERT: Final = text(
    "INSERT INTO drops (id, product_id, status, registration_opens_at, start_at, fee_ladder_santim, phases, "
    "max_duration_s, min_registrations, entry_fee_santim) VALUES (:id, :product_id, 'DRAFT', :opens, :start, "
    ":ladder, CAST(:phases AS jsonb), :max_duration_s, :min_registrations, :entry_fee)"
)
_PUBLISH: Final = text(
    "UPDATE drops SET status = 'SCHEDULED', version = version + 1 WHERE id = :id AND status = 'DRAFT'"
)


async def get_public(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_GET_PUBLIC, {"id": drop_id})).first()


async def get_any(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_GET_ANY, {"id": drop_id})).first()


async def lock_for_update(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_LOCK_UPDATE, {"id": drop_id})).first()


async def lock_for_share(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_LOCK_SHARE, {"id": drop_id})).first()


async def peek(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_PEEK, {"id": drop_id})).first()


async def list_public(
    conn: AsyncConnection,
    statuses: tuple[str, ...],
    *,
    descending: bool,
    after: tuple[datetime, uuid.UUID] | None,
    limit: int,
) -> list[Row[Any]]:
    params: dict[str, Any] = {"statuses": list(statuses), "limit": limit}
    if after is not None:
        params["after_start"], params["after_id"] = after
    stmt = _LIST[("desc" if descending else "asc", after is not None)]
    return list((await conn.execute(stmt, params)).all())


async def list_all(conn: AsyncConnection) -> list[Row[Any]]:
    return list((await conn.execute(_ADMIN_LIST)).all())


async def product_images(conn: AsyncConnection, product_id: uuid.UUID) -> list[str] | None:
    """The product's images, or None when there is no such product."""
    row = (await conn.execute(_PRODUCT, {"id": product_id})).first()
    return None if row is None else list(row.images)


async def insert_draft(
    conn: AsyncConnection,
    *,
    drop_id: uuid.UUID,
    product_id: uuid.UUID,
    registration_opens_at: datetime,
    start_at: datetime,
    ladder: list[int],
    phases: list[tuple[int, int]],
    max_duration_s: int,
    min_registrations: int,
    entry_fee_santim: int,
) -> None:
    await conn.execute(
        _INSERT,
        {
            "id": drop_id,
            "product_id": product_id,
            "opens": registration_opens_at,
            "start": start_at,
            "ladder": ladder,
            "phases": json.dumps([{"from_s": f, "reset_s": r} for f, r in phases]),
            "max_duration_s": max_duration_s,
            "min_registrations": min_registrations,
            "entry_fee": entry_fee_santim,
        },
    )


async def mark_scheduled(conn: AsyncConnection, drop_id: uuid.UUID) -> None:
    result = await conn.execute(_PUBLISH, {"id": drop_id})
    if result.rowcount != 1:  # pragma: no cover - the caller checked DRAFT under FOR UPDATE
        raise RuntimeError("publish: drop is no longer DRAFT")


async def lock_for_bid(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_LOCK_BID, {"id": drop_id})).first()


async def record_bid(
    conn: AsyncConnection,
    drop_id: uuid.UUID,
    *,
    seq: int,
    leader: uuid.UUID,
    deadline: datetime,
    last_hash: bytes,
    genesis: bytes,
) -> bool:
    params = {
        "id": drop_id,
        "seq": seq,
        "prev": seq - 1,
        "u": leader,
        "dl": deadline,
        "h": last_hash,
        "g": genesis,
    }
    return (await conn.execute(_RECORD_BID, params)).rowcount == 1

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

from app.core.schedule import PhaseKind

_COLS: Final = (
    "d.id, d.code, d.product_id, d.status, d.registration_opens_at, d.start_at, d.fee_ladder_santim, "
    "d.phases, d.entry_fee_santim, d.started_at, d.deadline_at, "
    "d.last_seq, d.leader_user_id, d.closed_at, d.postponed_from_start_at, p.name AS p_name, "
    "p.images AS p_images, p.specs AS p_specs, "
    "p.condition AS p_condition, p.warranty AS p_warranty, p.reference_price_santim AS p_reference_price, "
    "p.reference_source AS p_reference_source, p.retailer_reference AS p_retailer_reference, "
    "p.delivery_terms AS p_delivery_terms, p.cost_santim AS p_cost, p.category AS p_category, "
    "p.image_small AS p_image_small, p.image_medium AS p_image_medium, p.kind AS p_kind, p.items AS p_items"
)
# B36: the prize content and the key order of `specs`, only on the reads that send them: the drop detail (by
# id and by code) and admin create's answer (`content=True`). The lists, `/me`, the share page, publish and
# the admin rows never send them, so their reads don't carry them (B36 concurrency MINOR 1)
_ONE_COLS: Final = (
    _COLS + ", p.spec_order AS p_spec_order, p.description AS p_description, p.key_facts AS p_key_facts, "
    "p.highlights AS p_highlights, p.business_ideas AS p_business_ideas, p.images_small AS p_images_small"
)
_FROM: Final = " FROM drops d JOIN products p ON p.id = d.product_id "
_PUBLIC: Final = "d.status <> 'DRAFT' AND cardinality(p.images) > 0"

_GET_PUBLIC: Final = text(f"SELECT {_COLS}{_FROM}WHERE d.id = :id AND {_PUBLIC}")
_GET_PUBLIC_DETAIL: Final = text(f"SELECT {_ONE_COLS}{_FROM}WHERE d.id = :id AND {_PUBLIC}")
# B19a: by the code (`drops_code_uq`); the caller passes the canonical form (`core.drop_codes.parse`)
_GET_PUBLIC_BY_CODE: Final = text(f"SELECT {_COLS}{_FROM}WHERE d.code = :code AND {_PUBLIC}")
_GET_PUBLIC_BY_CODE_DETAIL: Final = text(f"SELECT {_ONE_COLS}{_FROM}WHERE d.code = :code AND {_PUBLIC}")
_GET_ANY: Final = text(f"SELECT {_COLS}{_FROM}WHERE d.id = :id")
_GET_ANY_DETAIL: Final = text(f"SELECT {_ONE_COLS}{_FROM}WHERE d.id = :id")
# publish: the drop FOR UPDATE (rule 3) and its product FOR SHARE, so the image checked can't vanish mid-tx
_LOCK_UPDATE: Final = text(f"SELECT {_COLS}{_FROM}WHERE d.id = :id FOR UPDATE OF d FOR SHARE OF p")
# B33: `kind` (`products.kind`) narrows a page; the order and the keyset are the same, served by
# `drops_status_start_at_idx` with the product joined by its key (plan D7). Eight fixed statements: order ×
# cursor × kind.
_LIST_WHERE: Final = f"SELECT {_COLS}{_FROM}WHERE d.status = ANY(:statuses) AND {_PUBLIC} "
_LIST_KIND: Final = "AND p.kind = :kind "
_LIST_ORDER: Final = {
    ("asc", False): "ORDER BY d.start_at, d.id LIMIT :limit",
    (
        "asc",
        True,
    ): "AND (d.start_at, d.id) > (:after_start, :after_id) ORDER BY d.start_at, d.id LIMIT :limit",
    ("desc", False): "ORDER BY d.start_at DESC, d.id DESC LIMIT :limit",
    ("desc", True): (
        "AND (d.start_at, d.id) < (:after_start, :after_id) ORDER BY d.start_at DESC, d.id DESC LIMIT :limit"
    ),
}
_LIST: Final = {
    (order, after, kind): text(_LIST_WHERE + (_LIST_KIND if kind else "") + tail)
    for (order, after), tail in _LIST_ORDER.items()
    for kind in (False, True)
}
_ADMIN_LIST: Final = text(f"SELECT {_COLS}{_FROM}ORDER BY d.start_at DESC, d.id DESC")

# B21f: the drop's time floor, as every lock below reads it (plan §1.1): `greatest(time_floor_at, started_at)
# AS floor_at`, the time of its latest start, bid, pause or resume, never before its start. `greatest` skips a
# NULL: a drop started outside the engine (a test's stand-in) has B15's floor before its first bid, the start.
# A `FOR UPDATE` that waited for the row re-reads its newest version, and an expression of the row's own
# columns with it, so this is current after the wait (only a subquery here would keep the statement's snapshot
# from before it). Written out in each statement: fixed statements only (bandit B608).

# The join/leave lock (TDD §5.5). Before the start time, FOR SHARE: many joins share it at once, and it
# conflicts with the engine's FOR UPDATE at start, so a join either commits before the drop goes LIVE or sees
# it LIVE (B16e's rename takes it too). From the start time on (B20a, D1), a join takes FOR UPDATE instead,
# like a bid: a new FOR SHARE is granted ahead of a waiting FOR UPDATE, so share-locking live joins could keep
# the bids, the close and the start waiting for as long as they kept coming, where FOR UPDATE requests queue
# in turn.
_JOIN_COLS: Final = (
    "SELECT id, status, registration_opens_at, start_at, entry_fee_santim, last_seq, started_at, "
    "deadline_at, greatest(time_floor_at, started_at) AS floor_at FROM drops WHERE id = :id "
)
_LOCK_SHARE: Final = text(_JOIN_COLS + "FOR SHARE")
_LOCK_JOIN_EXCLUSIVE: Final = text(_JOIN_COLS + "FOR UPDATE")
# Unlocked pre-check for join/leave (no lock, so a burst of joins that are sure to fail never queues on the
# drop row: at the start before B20a, at 0:00 and while paused since): status, window, deadline and entry fee,
# with the DB clock in the same statement.
_PEEK: Final = text(
    "SELECT status, registration_opens_at, start_at, deadline_at, entry_fee_santim, "
    "date_trunc('milliseconds', clock_timestamp()) AS now FROM drops WHERE id = :id"
)
# B09: the drops whose clock is running or frozen (PRD §7.2: no top-ups in the final phase), and product names
# for wallet history labels.
_RUNNING: Final = text(
    "SELECT id, phases, started_at, paused_at, paused_total_ms, status FROM drops "
    "WHERE status IN ('LIVE', 'PAUSED') AND started_at IS NOT NULL"
)
# B16e: the drops that haven't ended (one may still be or become LIVE), unlocked: the rename reads them, then
# the user's ACTIVE registrations among them (`registrations.registered_among`).
_NOT_ENDED: Final = text(
    "SELECT id, status FROM drops WHERE status IN ('SCHEDULED', 'POSTPONED', 'LIVE', 'PAUSED')"
)
_PRODUCT_NAMES: Final = text(
    "SELECT d.id, p.name FROM drops d JOIN products p ON p.id = d.product_id WHERE d.id = ANY(:ids)"
)
_PRODUCT: Final = text("SELECT id, images FROM products WHERE id = :id FOR SHARE")  # held until commit
# B29: the catalogue for admins. `reference_evidence` (not in the contract) is written `{}`.
_PRODUCT_COLS: Final = (
    "p.id, p.name, p.specs, p.condition, p.category, p.cost_santim, p.reference_price_santim, "
    "p.reference_source, p.retailer_reference, p.images, p.image_small, p.image_medium, p.warranty, "
    "p.delivery_terms, p.stock, p.created_at, p.kind, p.items, "
    "p.spec_order, p.description, p.key_facts, p.highlights, p.business_ideas, p.images_small, "  # B36
    "(SELECT count(*) FROM drops d WHERE d.product_id = p.id) AS drop_count"
)
_INSERT_PRODUCT: Final = text(
    "INSERT INTO products (id, name, specs, condition, category, kind, items, cost_santim, "
    "reference_price_santim, reference_evidence, reference_source, retailer_reference, images, image_small, "
    "image_medium, warranty, delivery_terms, stock, spec_order, description, key_facts, highlights, "
    "business_ideas, images_small) VALUES (:id, :name, CAST(:specs AS jsonb), :condition, "
    ":category, :kind, CAST(:items AS jsonb), :cost, CAST(:reference_price AS bigint), '{}'::jsonb, "
    ":reference_source, :retailer_reference, CAST(:images AS text[]), :image_small, :image_medium, "
    ":warranty, :delivery_terms, :stock, CAST(:spec_order AS text[]), :description, "
    "CAST(:key_facts AS jsonb), CAST(:highlights AS jsonb), CAST(:business_ideas AS jsonb), "
    "CAST(:images_small AS text[]))"
)
_PRODUCTS_FROM: Final = " FROM products p "
# B36 contract-keeper MINOR 2: a replayed answer's key order (products are add-only: it never changes)
_SPEC_ORDER: Final = text("SELECT spec_order FROM products WHERE id = :id")
_GET_PRODUCT: Final = text(f"SELECT {_PRODUCT_COLS}{_PRODUCTS_FROM}WHERE p.id = :id")
_LIST_PRODUCTS: Final = text(
    f"SELECT {_PRODUCT_COLS}{_PRODUCTS_FROM}ORDER BY p.created_at DESC, p.id DESC LIMIT :limit"
)
# The bid lock (TDD §5.2, B06): FOR UPDATE serialises every bid and the close on this row.
_LOCK_BID: Final = text(
    "SELECT id, status, start_at, fee_ladder_santim, phases, max_duration_s, started_at, deadline_at, "
    "paused_total_ms, last_seq, leader_user_id, last_bid_hash, genesis_hash, "
    "greatest(time_floor_at, started_at) AS floor_at FROM drops WHERE id = :id FOR UPDATE"
)
# The bid's projection update. `last_seq = :prev` and LIVE: the caller holds the row, so this guards against a
# caller bug, not a race. The genesis hash is filled once (the first bid computes it from the frozen terms
# when the start didn't set it: B06 plan D6). B21f: the floor moves to the bid's time; neither it nor the
# deadline ever moves back (plan D2: a miss is a caller bug, as a wrong status is).
_RECORD_BID: Final = text(
    "UPDATE drops SET last_seq = :seq, leader_user_id = :u, deadline_at = :dl, last_bid_hash = :h, "
    "genesis_hash = coalesce(genesis_hash, :g), time_floor_at = :at, version = version + 1 "
    "WHERE id = :id AND last_seq = :prev AND status = 'LIVE' AND deadline_at <= :dl "
    "AND (time_floor_at IS NULL OR time_floor_at <= :at)"
)
# B26c: `max_duration_s` takes its column default (10800, unused since B26a: no hard stop) and
# `min_registrations` is 0, no minimum (decides nothing since B25a; 0001 gives it no default). Admin create
# takes neither since contract 0.13.36.
_INSERT: Final = text(
    "INSERT INTO drops (id, product_id, status, registration_opens_at, start_at, fee_ladder_santim, phases, "
    "min_registrations, entry_fee_santim) VALUES (:id, :product_id, 'DRAFT', :opens, :start, "
    ":ladder, CAST(:phases AS jsonb), 0, :entry_fee)"
)
_PUBLISH: Final = text(
    "UPDATE drops SET status = 'SCHEDULED', version = version + 1 WHERE id = :id AND status = 'DRAFT'"
)


async def get_public(conn: AsyncConnection, drop_id: uuid.UUID, *, content: bool = False) -> Row[Any] | None:
    """`content`: with the prize content and the key order of `specs` (B36: the drop detail only)."""
    stmt = _GET_PUBLIC_DETAIL if content else _GET_PUBLIC
    return (await conn.execute(stmt, {"id": drop_id})).first()


async def get_public_by_code(conn: AsyncConnection, code: str, *, content: bool = False) -> Row[Any] | None:
    stmt = _GET_PUBLIC_BY_CODE_DETAIL if content else _GET_PUBLIC_BY_CODE
    return (await conn.execute(stmt, {"code": code})).first()


async def get_any(conn: AsyncConnection, drop_id: uuid.UUID, *, content: bool = False) -> Row[Any] | None:
    stmt = _GET_ANY_DETAIL if content else _GET_ANY
    return (await conn.execute(stmt, {"id": drop_id})).first()


async def lock_for_update(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_LOCK_UPDATE, {"id": drop_id})).first()


async def lock_for_join(conn: AsyncConnection, drop_id: uuid.UUID, *, exclusive: bool) -> Row[Any] | None:
    stmt = _LOCK_JOIN_EXCLUSIVE if exclusive else _LOCK_SHARE
    return (await conn.execute(stmt, {"id": drop_id})).first()


async def peek(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_PEEK, {"id": drop_id})).first()


async def list_public(
    conn: AsyncConnection,
    statuses: tuple[str, ...],
    *,
    descending: bool,
    after: tuple[datetime, uuid.UUID] | None,
    limit: int,
    kind: str | None = None,
) -> list[Row[Any]]:
    """`kind`: `products.kind` (PRODUCT or KIT), or None for every drop (B33)."""
    params: dict[str, Any] = {"statuses": list(statuses), "limit": limit}
    if after is not None:
        params["after_start"], params["after_id"] = after
    if kind is not None:
        params["kind"] = kind
    stmt = _LIST[("desc" if descending else "asc", after is not None, kind is not None)]
    return list((await conn.execute(stmt, params)).all())


async def list_all(conn: AsyncConnection) -> list[Row[Any]]:
    return list((await conn.execute(_ADMIN_LIST)).all())


async def product_images(conn: AsyncConnection, product_id: uuid.UUID) -> list[str] | None:
    """The product's images, or None when there is no such product."""
    row = (await conn.execute(_PRODUCT, {"id": product_id})).first()
    return None if row is None else list(row.images)


async def insert_product(conn: AsyncConnection, values: dict[str, Any]) -> None:
    """B29: `values` holds `_INSERT_PRODUCT`'s parameters (`specs` already JSON text)."""
    await conn.execute(_INSERT_PRODUCT, values)


async def get_product(conn: AsyncConnection, product_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_GET_PRODUCT, {"id": product_id})).first()


async def spec_order(conn: AsyncConnection, product_id: uuid.UUID) -> list[str] | None:
    """The product's `spec_order`; None when it is NULL (made before 0028) or there is no such product."""
    order = (await conn.execute(_SPEC_ORDER, {"id": product_id})).scalar_one_or_none()
    return None if order is None else [str(k) for k in order]


async def list_products(conn: AsyncConnection, limit: int) -> list[Row[Any]]:
    return list((await conn.execute(_LIST_PRODUCTS, {"limit": limit})).all())


async def insert_draft(
    conn: AsyncConnection,
    *,
    drop_id: uuid.UUID,
    product_id: uuid.UUID,
    registration_opens_at: datetime,
    start_at: datetime,
    ladder: list[int],
    phases: list[tuple[int, int, PhaseKind]],
    entry_fee_santim: int,
) -> None:
    """A DRAFT drop. `phases` are `(from_s, reset_s, kind)`: the kind is stored beside the clock's two numbers
    (B26b's shape, as `make seed`), never hashed."""
    await conn.execute(
        _INSERT,
        {
            "id": drop_id,
            "product_id": product_id,
            "opens": registration_opens_at,
            "start": start_at,
            "ladder": ladder,
            "phases": json.dumps([{"from_s": f, "reset_s": r, "kind": k} for f, r, k in phases]),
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
    at: datetime,
) -> bool:
    params = {
        "id": drop_id,
        "seq": seq,
        "prev": seq - 1,
        "u": leader,
        "dl": deadline,
        "h": last_hash,
        "g": genesis,
        "at": at,
    }
    return (await conn.execute(_RECORD_BID, params)).rowcount == 1


# ------------------------------------------------------------------ B07: lifecycle (engine, admin commands)
# The lifecycle lock (TDD §5.3): FOR UPDATE, like a bid, so a transition and a bid never both decide. Read
# the DB clock in the next statement: a column of this one could be evaluated before the lock wait ends.
_LOCK_LIFECYCLE: Final = text(
    "SELECT id, status, registration_opens_at, start_at, fee_ladder_santim, phases, max_duration_s, "
    "min_registrations, entry_fee_santim, started_at, deadline_at, paused_at, paused_total_ms, last_seq, "
    "leader_user_id, last_bid_hash, genesis_hash, closed_at, phase_soon_index, "
    "greatest(time_floor_at, started_at) AS floor_at, postponed_from_start_at FROM drops WHERE id = :id "
    "FOR UPDATE"
)
# Unlocked, with the DB clock: for an admin's request (the approval re-checks everything under the lock).
_PEEK_COMMAND: Final = text(
    "SELECT status, deadline_at, start_at, registration_opens_at, "
    "date_trunc('milliseconds', clock_timestamp()) AS now FROM drops WHERE id = :id"
)
# The sweep (ADR-012): every LIVE drop (deadlines, phase.soon) and the SCHEDULED ones whose start falls before
# `:limit` (B25a: no funding gate). Both halves use a partial index.
_DUE_WORK: Final = text(
    "SELECT id, status, start_at, started_at, deadline_at, paused_total_ms, phases, "
    "max_duration_s, phase_soon_index FROM drops WHERE status = 'LIVE' "
    "UNION ALL "
    "SELECT id, status, start_at, started_at, deadline_at, paused_total_ms, phases, "
    "max_duration_s, phase_soon_index FROM drops WHERE status = 'SCHEDULED' AND start_at <= :limit"
)
# Each writer names the status it leaves: the caller holds the row lock, so a miss is a caller bug.
_MARK_LIVE: Final = text(
    "UPDATE drops SET status = 'LIVE', started_at = :started, deadline_at = :deadline, "
    "genesis_hash = coalesce(genesis_hash, :g), phase_soon_index = 0, time_floor_at = :started, "
    "version = version + 1 WHERE id = :id AND status = 'SCHEDULED'"
)
_MARK_CLOSED: Final = text(
    "UPDATE drops SET status = :status, closed_at = deadline_at, version = version + 1 "
    "WHERE id = :id AND status = 'LIVE' AND deadline_at <= :now RETURNING closed_at"
)
_MARK_PHASE_ANNOUNCED: Final = text(
    "UPDATE drops SET phase_soon_index = :i, version = version + 1 "
    "WHERE id = :id AND status = 'LIVE' AND phase_soon_index < :i"
)
# B21f: a pause and a resume move the floor to their own time, never back; a resume never lowers the deadline
# (plan D2).
_MARK_PAUSED: Final = text(
    "UPDATE drops SET status = 'PAUSED', paused_at = :at, time_floor_at = :at, version = version + 1 "
    "WHERE id = :id AND status = 'LIVE' AND deadline_at > :at "
    "AND (time_floor_at IS NULL OR time_floor_at <= :at)"
)
_MARK_RESUMED: Final = text(
    "UPDATE drops SET status = 'LIVE', paused_at = NULL, paused_total_ms = :total, deadline_at = :deadline, "
    "phase_soon_index = :i, time_floor_at = :at, version = version + 1 "
    "WHERE id = :id AND status = 'PAUSED' AND deadline_at <= :deadline "
    "AND (time_floor_at IS NULL OR time_floor_at <= :at)"
)
# B25: an admin's postpone moves a SCHEDULED drop whose start hasn't come to a later start. The first start is
# kept (0023's guard lets it be set once, to the start of that moment). B25a: no funding gate to settle any
# more (`funding_checked_at` is written by nothing now; old POSTPONED rows keep theirs).
_MOVE_START: Final = text(
    "UPDATE drops SET start_at = :start, "
    "postponed_from_start_at = coalesce(postponed_from_start_at, start_at), version = version + 1 "
    "WHERE id = :id AND status = 'SCHEDULED' AND start_at > :now AND start_at < :start "
    "RETURNING postponed_from_start_at"
)
# A LIVE drop past its deadline is being closed (plan D10): its last bidder wins, and a late cancel can't take
# that away.
_MARK_CANCELLED: Final = text(
    "UPDATE drops SET status = 'CANCELLED', cancel_reason = :reason, version = version + 1 "
    "WHERE id = :id AND status IN ('SCHEDULED', 'LIVE', 'PAUSED') "
    "AND (status <> 'LIVE' OR deadline_at > :now)"
)


# B08: the live snapshot, unlocked, inside the gateway's REPEATABLE READ snapshot, with the DB clock of this
# statement. Public drops only, by the REST rule (no DRAFT; a product with an image).
_LIVE_VIEW: Final = text(
    "SELECT d.id, d.status, d.start_at, d.fee_ladder_santim, d.phases, d.max_duration_s, d.entry_fee_santim, "
    "d.started_at, d.deadline_at, d.paused_at, d.paused_total_ms, d.last_seq, d.leader_user_id, d.closed_at, "
    f"date_trunc('milliseconds', clock_timestamp()) AS now{_FROM}WHERE d.id = :id AND {_PUBLIC}"
)


async def live_view(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_LIVE_VIEW, {"id": drop_id})).first()


async def lock_for_lifecycle(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_LOCK_LIFECYCLE, {"id": drop_id})).first()


async def peek_command(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_PEEK_COMMAND, {"id": drop_id})).first()


async def due_work(conn: AsyncConnection, limit: datetime) -> list[Row[Any]]:
    return list((await conn.execute(_DUE_WORK, {"limit": limit})).all())


async def mark_live(
    conn: AsyncConnection, drop_id: uuid.UUID, started: datetime, deadline: datetime, genesis: bytes
) -> bool:
    params = {"id": drop_id, "started": started, "deadline": deadline, "g": genesis}
    return (await conn.execute(_MARK_LIVE, params)).rowcount == 1


async def mark_closed(
    conn: AsyncConnection, drop_id: uuid.UUID, status: str, now: datetime
) -> datetime | None:
    row = (await conn.execute(_MARK_CLOSED, {"id": drop_id, "status": status, "now": now})).first()
    return None if row is None else row.closed_at


async def mark_phase_announced(conn: AsyncConnection, drop_id: uuid.UUID, index: int) -> bool:
    return (await conn.execute(_MARK_PHASE_ANNOUNCED, {"id": drop_id, "i": index})).rowcount == 1


async def mark_paused(conn: AsyncConnection, drop_id: uuid.UUID, now: datetime) -> bool:
    return (await conn.execute(_MARK_PAUSED, {"id": drop_id, "at": now})).rowcount == 1


async def mark_resumed(
    conn: AsyncConnection,
    drop_id: uuid.UUID,
    *,
    paused_total_ms: int,
    deadline: datetime,
    phase_soon_index: int,
    at: datetime,
) -> bool:
    params = {"id": drop_id, "total": paused_total_ms, "deadline": deadline, "i": phase_soon_index, "at": at}
    return (await conn.execute(_MARK_RESUMED, params)).rowcount == 1


async def move_start(
    conn: AsyncConnection, drop_id: uuid.UUID, start_at: datetime, now: datetime
) -> datetime | None:
    params = {"id": drop_id, "start": start_at, "now": now}
    row = (await conn.execute(_MOVE_START, params)).first()
    return None if row is None else row.postponed_from_start_at


async def mark_cancelled(conn: AsyncConnection, drop_id: uuid.UUID, reason: str, now: datetime) -> bool:
    return (await conn.execute(_MARK_CANCELLED, {"id": drop_id, "reason": reason, "now": now})).rowcount == 1


async def running(conn: AsyncConnection) -> list[Row[Any]]:
    return list((await conn.execute(_RUNNING)).all())


async def not_ended(conn: AsyncConnection) -> list[Row[Any]]:
    return list((await conn.execute(_NOT_ENDED)).all())


async def product_names(conn: AsyncConnection, drop_ids: list[uuid.UUID]) -> list[Row[Any]]:
    return list((await conn.execute(_PRODUCT_NAMES, {"ids": drop_ids})).all())


# ------------------------------------------------------------------ B10: claims and notifications
# The claim flow's drop lock (rule 3: drop → award → claim). Only AWARDED / FULFILLED / FORFEITED drops have
# an award, and they take no bids, so this never waits on the bid path: a row that doesn't match the status
# (a LIVE drop, a wrong id) is never locked (B10 reviews).
_LOCK_AWARDED: Final = text(
    "SELECT d.id, d.status, p.name AS product_name FROM drops d JOIN products p ON p.id = d.product_id "
    "WHERE d.id = :id AND d.status IN ('AWARDED','FULFILLED','FORFEITED') FOR UPDATE OF d"
)
_MARK_CLAIM_ENDED: Final = text(
    "UPDATE drops SET status = :s, version = version + 1 WHERE id = :id AND status = 'AWARDED'"
)
_NOTICE_INFO: Final = text(
    "SELECT d.id, d.status, d.start_at, d.entry_fee_santim, p.name AS product_name, d.code, "
    "d.postponed_from_start_at "
    "FROM drops d JOIN products p ON p.id = d.product_id WHERE d.id = ANY(:ids)"
)
# SCHEDULED drops starting within `lead` (the reminders' scan; drops_scheduled_start_idx from 0005)
_STARTING_SOON: Final = text(
    "SELECT d.id, d.start_at FROM drops d WHERE d.status = 'SCHEDULED' AND d.start_at > :now "
    "AND d.start_at <= :until ORDER BY d.start_at"
)


async def lock_awarded(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_LOCK_AWARDED, {"id": drop_id})).first()


async def mark_claim_ended(conn: AsyncConnection, drop_id: uuid.UUID, status: str) -> bool:
    return (await conn.execute(_MARK_CLAIM_ENDED, {"id": drop_id, "s": status})).rowcount == 1


async def notice_info(conn: AsyncConnection, drop_ids: list[uuid.UUID]) -> list[Row[Any]]:
    return list((await conn.execute(_NOTICE_INFO, {"ids": drop_ids})).all())


async def starting_soon(conn: AsyncConnection, now: datetime, until: datetime) -> list[Row[Any]]:
    return list((await conn.execute(_STARTING_SOON, {"now": now, "until": until})).all())

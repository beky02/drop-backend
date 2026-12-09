"""SQL of the public log, the results and the daily roots (B11). Fixed statements only (bandit B608).

Reads only, except `insert_root` (`daily_roots` / `daily_root_drops`, owned here). The tables of other modules
are read the way `modules/invariants` reads them (plan D5): never written, and every read runs inside the
caller's REPEATABLE READ snapshot. Public drops follow the REST rule: no DRAFT, a product with an image.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Final, Literal

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

_DROP: Final = text(
    "SELECT d.id, d.code, d.status, d.start_at, d.fee_ladder_santim, d.phases, d.last_seq, d.genesis_hash, "
    "d.last_bid_hash, d.closed_at, d.cancel_reason FROM drops d JOIN products p ON p.id = d.product_id "
    "WHERE d.id = :id AND d.status <> 'DRAFT' AND cardinality(p.images) > 0"
)
# UNIQUE (drop_id, seq) serves every page: oldest first forwards, newest first backwards (B19b). B38: each
# bid with its `deadline_after` and the previous bid's (`prev_deadline`, NULL for seq 1 or a missing one), by
# the same index, so the first row of any page has it too (its clock: `core.bidlog`).
_PAGE_COLUMNS: Final = (
    "SELECT b.seq, b.user_id, b.handle, b.bid_number, b.accepted_at, b.prev_hash, b.hash, b.deadline_after, "
    "p.deadline_after AS prev_deadline FROM bids b "
    "LEFT JOIN bids p ON p.drop_id = b.drop_id AND p.seq = b.seq - 1 "
)
_BIDS_PAGE: Final = text(_PAGE_COLUMNS + "WHERE b.drop_id = :d AND b.seq > :after ORDER BY b.seq LIMIT :n")
_BIDS_PAGE_DESC: Final = text(
    _PAGE_COLUMNS + "WHERE b.drop_id = :d AND b.seq <= :upto ORDER BY b.seq DESC LIMIT :n"
)
# B38: the deadlines the engine's start and each resume set, from their audit rows (`audit_log_entity_idx`, as
# `_CANCELLED_AT`): the two values only, so no admin id, reason or note leaves the database. The start: the
# ENGINE's `drop.started` row (`lifecycle.start_drop`, the only way to LIVE since B07); a resume: every
# `drop.resumed` row with its writer (`lifecycle.write_command_audit`'s ADMIN; any other nulls the drop's
# clocks: fail closed, B38 review), its `deadlineAt` and `lastSeq` (since B21f; NULL on older rows). Each
# resume needs a pause and two admins, so a drop has few.
_CLOCK_MARKS: Final = text(
    "SELECT action, actor_type, data->>'lastSeq' AS last_seq, data->>'deadlineAt' AS deadline_at "
    "FROM audit_log "
    "WHERE entity = 'drop' AND entity_id = :d AND (action = 'drop.resumed' "
    "OR (action = 'drop.started' AND actor_type = 'ENGINE')) ORDER BY id"
)
_ALL_BIDS: Final = text(
    "SELECT seq, handle, bid_number, accepted_at, prev_hash, hash FROM bids WHERE drop_id = :d ORDER BY seq"
)
# The award, its bid and the winner's registration (B19b: `winningBid`, `winnerBidsUsed`,
# `winnerSpentSantim`). Every winner has a registration (a bid needs one); the LEFT JOIN keeps `winnerHandle`
# even on a broken row. The bid is the winner's own, in this drop (B23c, B23a security NIT 3, as `/winners`'
# join): a winning bid of another user or drop (only with the guards off; `award_winner_wrong` reports it)
# reads as no award, never another bidder's handle beside the winner's figures.
_AWARD: Final = text(
    "SELECT a.winner_user_id, b.handle, b.seq, b.accepted_at, "
    "r.bids_used, r.entry_fee_santim, r.spent_santim FROM awards a JOIN bids b ON b.id = a.winning_bid_id "
    "AND b.drop_id = a.drop_id AND b.user_id = a.winner_user_id "
    "LEFT JOIN registrations r ON r.drop_id = a.drop_id AND r.user_id = a.winner_user_id "
    "WHERE a.drop_id = :d"
)
# B19b: distinct bidders (`bids_drop_user_idx`, index only), read only for a drop with bids; the cancel's
# time by the daily roots' own rule (`_ENDED_IN`: the first `drop.cancelled` audit row;
# `audit_log_entity_idx`), read only for a drop cancelled after its start (security review MINOR 1: the
# result read is uncapped).
_BIDDER_COUNT: Final = text("SELECT count(DISTINCT user_id) FROM bids WHERE drop_id = :d")
_CANCELLED_AT: Final = text(
    "SELECT min(at) FROM audit_log WHERE entity = 'drop' AND entity_id = :d AND action = 'drop.cancelled'"
)
_REGISTRATION: Final = text(
    "SELECT bids_used, entry_fee_santim, spent_santim FROM registrations WHERE drop_id = :d AND user_id = :u"
)
_MY_BIDS: Final = text("SELECT id FROM bids WHERE drop_id = :d AND user_id = :u")

# B23a: `GET /winners`. Drops won (O23: forfeited ones too; B23c: the drop's status for 022's
# `deliveryStatus`), with their product (B33: its kind), the award (never `public_photo_url`), its bid (the
# handle hashed with it) and the winner's registration (the result's figures, B19b; B33: its entry fee, the
# drop's once paid: 0003's `registrations_write_guard` binds it when linked, the `entry_paid` CHECK keeps an
# unlinked one at 0, the invariant `entry_fee_wrong` reports the rest); newest `closed_at`
# first, ties by id. The inner join leaves out a broken award without a registration (the invariants report
# it). `q` reads only the product's name and the drop's code, never a `users` column (O23: no search by
# phone). Four fixed statements (with or without the cursor, with or without `q`), as `drops/repo.py`'s
# `_LIST`. No index serves the order: fine at demo scale (plan §5). Money review NITs 5, 6: a broken row (a
# winning bid of another user or drop, a won drop without `closed_at`; only with the guards off, and the
# invariants `award_winner_wrong` / `close_time_wrong` report it) is left out, never a 500 or a mixed row.
# The transaction's own statement time limit (B23a security review MINOR 2): `SET LOCAL` ends with the
# snapshot's transaction, so the pooled connection keeps its own setting.
_STATEMENT_TIMEOUT: Final = text("SELECT set_config('statement_timeout', :ms, true)")
# B37: the FROM and WHERE every winners read shares, so the chips count exactly the rows the list shows.
_WINNERS_FROM: Final = (
    "FROM drops d JOIN products p ON p.id = d.product_id "
    "JOIN awards a ON a.drop_id = d.id "
    "JOIN bids b ON b.id = a.winning_bid_id AND b.drop_id = a.drop_id AND b.user_id = a.winner_user_id "
    "JOIN registrations r ON r.drop_id = a.drop_id AND r.user_id = a.winner_user_id "
    "WHERE d.status IN ('AWARDED', 'FULFILLED', 'FORFEITED') AND cardinality(p.images) > 0 "
    "AND d.closed_at IS NOT NULL "
)
_WINNERS_HEAD: Final = (
    "SELECT d.id, d.code, d.status, d.closed_at, p.name, p.images[1] AS image, p.image_small, "
    "p.image_medium, p.reference_price_santim, p.category, p.kind, a.winner_user_id, b.handle, r.bids_used, "
    "r.entry_fee_santim, r.spent_santim " + _WINNERS_FROM
)
_WINNERS_AFTER: Final = "AND (d.closed_at, d.id) < (:after_closed, :after_id) "
_WINNERS_Q: Final = "AND (p.name ILIKE :pattern ESCAPE '\\' OR d.code = :code) "
# B37: one chip at a time. A kit is under the Kits chip only, never under its category (a game-zone kit is
# GAMING), so no winner is counted under two chips.
_WINNERS_FILTER: Final = {
    None: "",
    "kind": "AND p.kind = 'KIT' ",
    "category": "AND p.kind = 'PRODUCT' AND p.category = :category ",
}
_WINNERS_TAIL: Final = "ORDER BY d.closed_at DESC, d.id DESC LIMIT :n"
WinnersFilter = tuple[Literal["category", "kind"], str] | None
# Twelve fixed statements (with or without the cursor, with or without `q`, no filter / kind / category).
_WINNERS: Final = {
    (after, search, chip): text(
        _WINNERS_HEAD
        + (_WINNERS_AFTER if after else "")
        + (_WINNERS_Q if search else "")
        + _WINNERS_FILTER[chip]
        + _WINNERS_TAIL
    )
    for after in (False, True)
    for search in (False, True)
    for chip in _WINNERS_FILTER
}
# B37: the first page's chips and stats, one statement over the same rows, ignoring `q` and the filter: per
# (kind, category), the rows shown (AWARDED, FULFILLED, FORFEITED) and, over AWARDED and FULFILLED only (the
# owner: "Awarded + delivered only"), how many, their reference prices (a null one left out) and the winners'
# entries and bid fees (summed apart: `gross_spend` stays the one formula). The sums are cast to bigint, so
# they come back as `int`, never a Decimal (rule 1). A sequential pass over the won drops, as the list's sort
# already is (plan §5).
_DELIVERED: Final = "FILTER (WHERE d.status IN ('AWARDED', 'FULFILLED'))"
_WINNER_GROUPS: Final = text(
    "SELECT p.kind, p.category, count(*) AS shown, "
    f"count(*) {_DELIVERED} AS won, "
    f"CAST(coalesce(sum(p.reference_price_santim) {_DELIVERED}, 0) AS bigint) AS value_santim, "
    f"CAST(coalesce(sum(r.entry_fee_santim) {_DELIVERED}, 0) AS bigint) AS entry_santim, "
    f"CAST(coalesce(sum(r.spent_santim) {_DELIVERED}, 0) AS bigint) AS spent_santim "
    + _WINNERS_FROM
    + "GROUP BY p.kind, p.category"
)


async def public_drop(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_DROP, {"id": drop_id})).first()


async def bids_page(conn: AsyncConnection, drop_id: uuid.UUID, after_seq: int, limit: int) -> list[Row[Any]]:
    return list((await conn.execute(_BIDS_PAGE, {"d": drop_id, "after": after_seq, "n": limit})).all())


async def bids_page_desc(conn: AsyncConnection, drop_id: uuid.UUID, upto: int, limit: int) -> list[Row[Any]]:
    """Bids with seq <= `upto`, newest first."""
    return list((await conn.execute(_BIDS_PAGE_DESC, {"d": drop_id, "upto": upto, "n": limit})).all())


async def clock_marks(conn: AsyncConnection, drop_id: uuid.UUID) -> list[Row[Any]]:
    """B38: the drop's ENGINE `drop.started` and its `drop.resumed` audit rows: (action, actor_type, lastSeq,
    deadlineAt)."""
    return list((await conn.execute(_CLOCK_MARKS, {"d": drop_id})).all())


async def all_bids(conn: AsyncConnection, drop_id: uuid.UUID) -> list[Row[Any]]:
    return list((await conn.execute(_ALL_BIDS, {"d": drop_id})).all())


async def award(conn: AsyncConnection, drop_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_AWARD, {"d": drop_id})).first()


async def bidder_count(conn: AsyncConnection, drop_id: uuid.UUID) -> int:
    return int((await conn.execute(_BIDDER_COUNT, {"d": drop_id})).scalar_one())


async def cancelled_at(conn: AsyncConnection, drop_id: uuid.UUID) -> datetime | None:
    found: datetime | None = (await conn.execute(_CANCELLED_AT, {"d": drop_id})).scalar_one()
    return found


async def registration(conn: AsyncConnection, drop_id: uuid.UUID, user_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_REGISTRATION, {"d": drop_id, "u": user_id})).first()


async def my_bid_ids(conn: AsyncConnection, drop_id: uuid.UUID, user_id: uuid.UUID) -> list[uuid.UUID]:
    return [r.id for r in await conn.execute(_MY_BIDS, {"d": drop_id, "u": user_id})]


async def limit_statements(conn: AsyncConnection, timeout_ms: int) -> None:
    """Every later statement of the caller's transaction may run for `timeout_ms` at most (57014 after)."""
    await conn.execute(_STATEMENT_TIMEOUT, {"ms": str(int(timeout_ms))})


async def winners(
    conn: AsyncConnection,
    *,
    after: tuple[datetime, uuid.UUID] | None,
    search: tuple[str, str | None] | None,
    limit: int,
    chip: WinnersFilter = None,
) -> list[Row[Any]]:
    """At most `limit` won drops, newest `closed_at` first, after the `(closed_at, id)` keyset position; with
    `search` = (an ILIKE pattern of the product name, the canonical code or None), those matching either; with
    `chip` (B37) = ("kind", "kit") the kits only, ("category", X) the PRODUCTs of category X only."""
    params: dict[str, Any] = {"n": limit}
    if after is not None:
        params |= {"after_closed": after[0], "after_id": after[1]}
    if search is not None:
        params |= {"pattern": search[0], "code": search[1]}
    if chip is not None and chip[0] == "category":
        params["category"] = chip[1]
    statement = _WINNERS[(after is not None, search is not None, None if chip is None else chip[0])]
    return list((await conn.execute(statement, params)).all())


async def winner_groups(conn: AsyncConnection) -> list[Row[Any]]:
    """B37: every won drop the list shows, counted per (kind, category) (`_WINNER_GROUPS`)."""
    return list((await conn.execute(_WINNER_GROUPS)).all())


# ------------------------------------------------------------------ daily roots (plan §2.2)
# The drops that ended in [start, end) and have a chain (D1): closed ones by `closed_at`, and cancelled ones
# that had started, by the time of their `drop.cancelled` audit row (written in the cancel's own transaction).
# `ended_at` is millisecond-aligned (closed_at is; the audit `at` is too, 0001).
_ENDED_IN: Final = text(
    "SELECT * FROM ("
    "  SELECT d.id, d.status, d.closed_at AS ended_at FROM drops d "
    "  WHERE d.status IN ('AWARDED', 'NO_WINNER', 'FULFILLED', 'FORFEITED') AND d.genesis_hash IS NOT NULL "
    "    AND d.closed_at >= :start AND d.closed_at < :end "
    "  UNION ALL "
    "  SELECT d.id, d.status, c.at AS ended_at FROM drops d "
    "  JOIN LATERAL (SELECT min(a.at) AS at FROM audit_log a WHERE a.entity = 'drop' AND a.entity_id = d.id "
    "    AND a.action = 'drop.cancelled') c ON true "
    "  WHERE d.status = 'CANCELLED' AND d.genesis_hash IS NOT NULL AND c.at >= :start AND c.at < :end"
    ") ended ORDER BY ended_at, id"
)
_CHAIN_TERMS: Final = text(
    "SELECT id, start_at, fee_ladder_santim, phases, last_seq, genesis_hash, last_bid_hash FROM drops "
    "WHERE id = ANY(:ids)"
)
_CHAIN_BIDS: Final = text(
    "SELECT seq, handle, bid_number, accepted_at, prev_hash, hash FROM bids WHERE drop_id = :d ORDER BY seq"
)
# A LIVE drop whose deadline is before `end` will close into that day (D2): the day waits for it. CLOSED is
# reserved (never stored today) but the 0005 guard allows LIVE → CLOSED → AWARDED, so it waits too.
_OVERDUE_LIVE: Final = text(
    "SELECT id FROM drops WHERE status IN ('LIVE', 'CLOSED') AND deadline_at < :end ORDER BY id"
)
# Review C1: a transaction of this role (the API, the engine, the workers) still open since before `end` may
# be a cancel, a resume or a start that read its clock inside the day and hasn't committed. No locks taken.
_OPEN_SINCE: Final = text(
    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND usename = current_user "
    "AND backend_type = 'client backend' AND pid <> pg_backend_pid() AND xact_start < :end"
)
# The first day to publish: the Addis day of the earliest drop that ended with a chain.
_FIRST_ENDED: Final = text(
    "SELECT min(t) FROM ("
    "  SELECT min(closed_at) AS t FROM drops "
    "  WHERE status IN ('AWARDED', 'NO_WINNER', 'FULFILLED', 'FORFEITED') AND genesis_hash IS NOT NULL "
    "  UNION ALL "
    "  SELECT min(a.at) FROM audit_log a JOIN drops d ON d.id = a.entity_id "
    "  WHERE a.entity = 'drop' AND a.action = 'drop.cancelled' AND d.status = 'CANCELLED' "
    "    AND d.genesis_hash IS NOT NULL"
    ") firsts"
)
_LAST_DAY: Final = text("SELECT max(day) FROM daily_roots")
_FIRST_DAY: Final = text("SELECT min(day) FROM daily_roots")
_ROOT: Final = text("SELECT day, root_hash, drop_count, published_at FROM daily_roots WHERE day = :day")
_ROOT_DROPS: Final = text(
    "SELECT drop_id, final_hash, status, ended_at FROM daily_root_drops WHERE day = :day ORDER BY final_hash"
)
_INSERT_ROOT: Final = text(
    "INSERT INTO daily_roots (day, root_hash, drop_count) VALUES (:day, :root, :n) "
    "ON CONFLICT (day) DO NOTHING RETURNING published_at"
)
_INSERT_ROOT_DROP: Final = text(
    "INSERT INTO daily_root_drops (day, drop_id, final_hash, status, ended_at) "
    "SELECT :day, unnest(CAST(:ids AS uuid[])), unnest(CAST(:hashes AS bytea[])), "
    "unnest(CAST(:statuses AS text[])), unnest(CAST(:ended AS timestamptz[]))"
)
_ROOTS_BETWEEN: Final = text(
    "SELECT day, root_hash FROM daily_roots WHERE day >= :first AND day <= :last ORDER BY day"
)


async def ended_in(conn: AsyncConnection, start: datetime, end: datetime) -> list[Row[Any]]:
    return list((await conn.execute(_ENDED_IN, {"start": start, "end": end})).all())


async def chain_terms(conn: AsyncConnection, drop_ids: list[uuid.UUID]) -> list[Row[Any]]:
    return list((await conn.execute(_CHAIN_TERMS, {"ids": drop_ids})).all())


async def chain_bids(conn: AsyncConnection, drop_id: uuid.UUID) -> list[Row[Any]]:
    return list((await conn.execute(_CHAIN_BIDS, {"d": drop_id})).all())


async def overdue_live(conn: AsyncConnection, end: datetime) -> list[uuid.UUID]:
    return [r.id for r in await conn.execute(_OVERDUE_LIVE, {"end": end})]


async def open_transactions_since(conn: AsyncConnection, end: datetime) -> int:
    return int((await conn.execute(_OPEN_SINCE, {"end": end})).scalar_one())


async def first_ended(conn: AsyncConnection) -> datetime | None:
    found: datetime | None = (await conn.execute(_FIRST_ENDED)).scalar_one()
    return found


async def last_published_day(conn: AsyncConnection) -> date | None:
    found: date | None = (await conn.execute(_LAST_DAY)).scalar_one()
    return found


async def first_published_day(conn: AsyncConnection) -> date | None:
    found: date | None = (await conn.execute(_FIRST_DAY)).scalar_one()
    return found


async def root(conn: AsyncConnection, day: date) -> Row[Any] | None:
    return (await conn.execute(_ROOT, {"day": day})).first()


async def root_drops(conn: AsyncConnection, day: date) -> list[Row[Any]]:
    return list((await conn.execute(_ROOT_DROPS, {"day": day})).all())


async def insert_root(
    conn: AsyncConnection,
    day: date,
    root_hash: bytes,
    drops: list[tuple[uuid.UUID, bytes, str, datetime]],
) -> bool:
    """The day and its drops, in the caller's transaction. False when the day was already published."""
    published = (await conn.execute(_INSERT_ROOT, {"day": day, "root": root_hash, "n": len(drops)})).first()
    if published is None:
        return False
    if drops:
        await conn.execute(
            _INSERT_ROOT_DROP,
            {
                "day": day,
                "ids": [d[0] for d in drops],
                "hashes": [d[1] for d in drops],
                "statuses": [d[2] for d in drops],
                "ended": [d[3] for d in drops],
            },
        )
    return True


async def roots_between(conn: AsyncConnection, first: date, last: date) -> list[Row[Any]]:
    return list((await conn.execute(_ROOTS_BETWEEN, {"first": first, "last": last})).all())

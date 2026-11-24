"""The public bid log, the drop result and the daily roots (B11, TDD §7.4, §8.1; plan §2.1–2.2).

Reads run in the caller's REPEATABLE READ, READ ONLY snapshot (`app.shared.db.snapshot`), so a page, a CSV or
a result is one consistent view. Hashes leave as lowercase hex (the columns are bytea: B02 C5). No personal
data: handles are the snapshot hashed with each bid, and a phone mask only for a bidder who opted in (their
current choice, as the live snapshot shows it: `users.public_identities`).
"""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.clock import Phase
from app.core.hashchain import ChainRow, daily_root, iso_ms, verify_chain
from app.core.limits import addis_date
from app.core.money import Santim
from app.core.reports import addis_day_bounds
from app.modules.public_log import repo
from app.modules.users.interface import public_identities
from app.modules.wallet.interface import drop_refunds
from app.shared.db import db_now_ms, tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.logging import get_logger

PAGE_MAX: Final = 500
CSV_COLUMNS: Final = ("seq", "handle", "bid_number", "accepted_at", "prev_hash", "hash")
RESULT_STATUSES: Final = frozenset(
    {"AWARDED", "NO_WINNER", "FULFILLED", "FORFEITED", "CANCELLED", "POSTPONED"}
)
REFUND_STATUSES: Final = frozenset({"CANCELLED", "POSTPONED"})
WON_STATUSES: Final = frozenset({"AWARDED", "FULFILLED", "FORFEITED"})

log = get_logger(__name__)


def _hex(value: bytes | memoryview | None) -> str | None:
    return None if value is None else bytes(value).hex()


@dataclass(frozen=True, slots=True)
class PublicDrop:
    id: uuid.UUID
    status: str
    start_at: datetime
    ladder: tuple[Santim, ...]
    phases: tuple[Phase, ...]
    last_seq: int
    genesis_hash: str | None
    last_bid_hash: str | None
    closed_at: datetime | None
    cancel_reason: str | None

    @property
    def final_hash(self) -> str | None:
        """The chain's head: the last bid's hash, else the genesis (NO_WINNER), else None (never started)."""
        return self.last_bid_hash or self.genesis_hash


def phases_of(raw: Any) -> tuple[Phase, ...]:
    return tuple(Phase(int(p["from_s"]), int(p["reset_s"])) for p in raw)


async def public_drop(conn: AsyncConnection, drop_id: uuid.UUID) -> PublicDrop:
    """The drop if the public may see it, else 404 (unknown, DRAFT, no product image)."""
    row = await repo.public_drop(conn, drop_id)
    if row is None:
        raise ProblemError(ErrorCode.NOT_FOUND, 404)
    return PublicDrop(
        id=row.id,
        status=row.status,
        start_at=row.start_at,
        ladder=tuple(Santim(int(f)) for f in row.fee_ladder_santim),
        phases=phases_of(row.phases),
        last_seq=int(row.last_seq),
        genesis_hash=_hex(row.genesis_hash),
        last_bid_hash=_hex(row.last_bid_hash),
        closed_at=row.closed_at,
        cancel_reason=row.cancel_reason,
    )


# ------------------------------------------------------------------ the log
async def bids_page(
    conn: AsyncConnection, drop_id: uuid.UUID, after_seq: int, limit: int
) -> list[dict[str, Any]]:
    """`PublicBid` JSON for bids with seq > `after_seq`, in seq order, at most `limit` (1..500)."""
    if not 1 <= limit <= PAGE_MAX or after_seq < 0:
        raise ValueError("after_seq >= 0 and 1 <= limit <= 500")
    await public_drop(conn, drop_id)
    rows = await repo.bids_page(conn, drop_id, after_seq, limit)
    masks = await public_identities(conn, (r.user_id for r in rows))
    return [
        {
            "seq": int(r.seq),
            "handle": r.handle,
            "bidNumber": int(r.bid_number),
            "acceptedAt": iso_ms(r.accepted_at),
            "prevHash": bytes(r.prev_hash).hex(),
            "hash": bytes(r.hash).hex(),
            "phoneMask": ident.phone_mask if (ident := masks.get(r.user_id)) is not None else None,
        }
        for r in rows
    ]


async def log_csv(conn: AsyncConnection, drop_id: uuid.UUID) -> str:
    """`log.csv` (contract): the header, the genesis as row 0, then every bid; the header only before the
    start."""
    drop = await public_drop(conn, drop_id)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    if drop.genesis_hash is not None:
        writer.writerow((0, "", "", "", "", drop.genesis_hash))
        for r in await repo.all_bids(conn, drop_id):
            writer.writerow(
                (
                    int(r.seq),
                    r.handle,
                    int(r.bid_number),
                    iso_ms(r.accepted_at),
                    bytes(r.prev_hash).hex(),
                    bytes(r.hash).hex(),
                )
            )
    return out.getvalue()


# ------------------------------------------------------------------ the result (D1–D4)
async def result(conn: AsyncConnection, drop_id: uuid.UUID, user_id: uuid.UUID | None) -> dict[str, Any]:
    """`DropResult` JSON. 404 like every public read; 409 INVALID_STATE before the drop is over (D4)."""
    drop = await public_drop(conn, drop_id)
    if drop.status not in RESULT_STATUSES:
        raise ProblemError(ErrorCode.INVALID_STATE, 409, "the drop isn't over yet")
    award = await repo.award(conn, drop_id)
    mine: dict[str, Any] | None = None
    refunded: int | None = None
    if user_id is not None:
        reg = await repo.registration(conn, drop_id, user_id)
        if reg is not None:
            mine = {
                "won": award is not None and award.winner_user_id == user_id and drop.status in WON_STATUSES,
                "bidsUsed": int(reg.bids_used),
                "spentSantim": int(reg.entry_fee_santim) + int(reg.spent_santim),
            }
        if drop.status in REFUND_STATUSES:
            bids = await repo.my_bid_ids(conn, drop_id, user_id)
            refunded = int((await drop_refunds(conn, drop_id, [user_id], bids)).get(user_id, 0))
    return {
        "dropId": str(drop.id),
        "status": drop.status,
        "winnerHandle": None if award is None else award.handle,
        "closedAt": None if drop.closed_at is None else iso_ms(drop.closed_at),
        "totalBids": drop.last_seq,
        "finalHash": drop.final_hash,
        "cancelReason": drop.cancel_reason,
        "refundedSantim": refunded,
        "mine": mine,
    }


# ------------------------------------------------------------------ the daily root, as published
async def daily_root_view(conn: AsyncConnection, day: date) -> dict[str, Any]:
    """The published root of an Addis day (contract), or 404 while it isn't published."""
    row = await repo.root(conn, day)
    if row is None:
        raise ProblemError(ErrorCode.NOT_FOUND, 404, "that day isn't published")
    return {
        "date": day.isoformat(),
        "rootHash": bytes(row.root_hash).hex(),
        "publishedAt": iso_ms(row.published_at),
        "drops": [
            {
                "dropId": str(d.drop_id),
                "finalHash": bytes(d.final_hash).hex(),
                "status": d.status,
                "endedAt": iso_ms(d.ended_at),
            }
            for d in await repo.root_drops(conn, day)
        ],
    }


# ------------------------------------------------------------------ publishing roots (plan §2.2, D1, D2)
PUBLISH_DELAY: Final = timedelta(minutes=5)  # a day is published from 00:05 Addis the next day
DAILY_ROOT_LOCK: Final = 4_204_011  # pg advisory lock key: one publishing run at a time across workers
MAX_DAYS_PER_RUN: Final = 31


@dataclass(frozen=True, slots=True)
class EndedDrop:
    drop_id: uuid.UUID
    status: str
    ended_at: datetime


@dataclass(frozen=True, slots=True)
class PublishRun:
    """What a run did: the days it published (oldest first), and the day it stopped at, with why."""

    published: tuple[date, ...]
    waiting: date | None
    reason: str | None
    bad_drops: tuple[str, ...] = ()


def _sentry_alert(message: str) -> None:
    import sentry_sdk

    sentry_sdk.capture_message(message, level="error")  # no-op when Sentry isn't initialised


async def day_drops(conn: AsyncConnection, day: date) -> list[EndedDrop]:
    """The drops that ended in an Addis day and have a chain (D1), in end order."""
    start, end = addis_day_bounds(day)
    return [EndedDrop(r.id, r.status, r.ended_at) for r in await repo.ended_in(conn, start, end)]


async def verified_heads(
    conn: AsyncConnection, drop_ids: list[uuid.UUID]
) -> tuple[dict[uuid.UUID, str], list[str]]:
    """Each drop's chain recomputed from its frozen terms and bids (`core.hashchain.verify_chain`): the heads
    of the good ones, and the ids of those that fail or whose stored head (`last_bid_hash` / `genesis_hash`,
    `last_seq`) disagrees."""
    if not drop_ids:
        return {}, []
    bids: dict[uuid.UUID, list[ChainRow]] = {d: [] for d in drop_ids}
    for r in await repo.chain_bids(conn, drop_ids):
        bids[r.drop_id].append(
            ChainRow(
                int(r.seq),
                r.handle,
                int(r.bid_number),
                iso_ms(r.accepted_at),
                bytes(r.prev_hash).hex(),
                bytes(r.hash).hex(),
            )
        )
    heads: dict[uuid.UUID, str] = {}
    bad: list[str] = []
    for d in await repo.chain_terms(conn, drop_ids):
        genesis = _hex(d.genesis_hash)
        stored = _hex(d.last_bid_hash) or genesis
        check = verify_chain(
            drop_id=str(d.id),
            start_at_iso=iso_ms(d.start_at),
            ladder_santim=tuple(Santim(int(f)) for f in d.fee_ladder_santim),
            phases=phases_of(d.phases),
            genesis_hash=genesis or "",
            rows=bids[d.id],
        )
        if check.ok and check.final_hash == stored and len(bids[d.id]) == int(d.last_seq):
            heads[d.id] = str(check.final_hash)
        else:
            bad.append(str(d.id))
    return heads, sorted(bad)


async def _publish_next(
    conn: AsyncConnection, alert: Callable[[str], None], now: datetime | None
) -> PublishRun:
    """One day: the day after the last published one (or the first drop's day). Waits while it isn't over plus
    `PUBLISH_DELAY`, while a LIVE drop is due to end in it, or while a chain doesn't verify."""
    now = now or await db_now_ms(conn)
    last = await repo.last_published_day(conn)
    if last is None:
        first = await repo.first_ended(conn)
        if first is None:
            return PublishRun((), None, "no drop has ended yet")
        day = addis_date(first)
    else:
        day = last + timedelta(days=1)
    _, end = addis_day_bounds(day)
    if now < end + PUBLISH_DELAY:
        return PublishRun((), day, "the day isn't over")
    if await repo.overdue_live(conn, end):  # checked before the drops are read: one that closes now is seen
        return PublishRun((), day, "a LIVE drop is due to end in it")
    ended = await day_drops(conn, day)
    heads, bad = await verified_heads(conn, [e.drop_id for e in ended])
    if bad:
        log.error("daily_root_chain_failed", day=day.isoformat(), drop_ids=bad)
        alert(f"daily root {day.isoformat()} not published: {len(bad)} drop chain(s) don't verify")
        return PublishRun((), day, "a drop's chain doesn't verify", tuple(bad))
    root = daily_root(heads[e.drop_id] for e in ended)
    rows = [(e.drop_id, bytes.fromhex(heads[e.drop_id]), e.status, e.ended_at) for e in ended]
    if await repo.insert_root(conn, day, bytes.fromhex(root), rows):
        log.info("daily_root_published", day=day.isoformat(), drops=len(rows), root=root)
    return PublishRun((day,), None, None)


async def publish_daily_roots(
    engine: AsyncEngine,
    *,
    alert: Callable[[str], None] = _sentry_alert,
    max_days: int = MAX_DAYS_PER_RUN,
    now: datetime | None = None,
) -> PublishRun:
    """Publish every past Addis day that is due, oldest first, one transaction each, until one has to wait.
    A session advisory lock keeps two runs from racing; the PRIMARY KEY on the day backs it. Needs two pool
    connections. `now` is the DB clock (production); a test passes the moment it plays."""
    async with engine.connect() as lock_conn:
        locked = (
            await lock_conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": DAILY_ROOT_LOCK})
        ).scalar_one()
        await lock_conn.commit()
        if not locked:
            return PublishRun((), None, "another run holds the lock")
        try:
            published: list[date] = []
            for _ in range(max_days):
                async with tx(engine) as conn:
                    step = await _publish_next(conn, alert, now)
                published.extend(step.published)
                if not step.published:
                    return PublishRun(tuple(published), step.waiting, step.reason, step.bad_drops)
            return PublishRun(tuple(published), None, "the run's day limit")
        finally:
            await lock_conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": DAILY_ROOT_LOCK})
            await lock_conn.commit()

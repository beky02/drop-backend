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
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.clock import Phase
from app.core.hashchain import iso_ms
from app.core.money import Santim
from app.modules.public_log import repo
from app.modules.users.interface import public_identities
from app.modules.wallet.interface import drop_refunds
from app.shared.errors import ErrorCode, ProblemError

PAGE_MAX: Final = 500
CSV_COLUMNS: Final = ("seq", "handle", "bid_number", "accepted_at", "prev_hash", "hash")
RESULT_STATUSES: Final = frozenset(
    {"AWARDED", "NO_WINNER", "FULFILLED", "FORFEITED", "CANCELLED", "POSTPONED"}
)
REFUND_STATUSES: Final = frozenset({"CANCELLED", "POSTPONED"})
WON_STATUSES: Final = frozenset({"AWARDED", "FULFILLED", "FORFEITED"})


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

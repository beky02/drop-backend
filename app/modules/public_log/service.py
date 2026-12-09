"""The public bid log, the drop result and the daily roots (B11, TDD §7.4, §8.1; plan §2.1–2.2).

Reads run in the caller's REPEATABLE READ, READ ONLY snapshot (`app.shared.db.snapshot`), so a page, a CSV or
a result is one consistent view. Hashes leave as lowercase hex (the columns are bytea: B02 C5). No personal
data: handles are the snapshot hashed with each bid, and a phone mask only for a bidder who opted in (their
current choice, as the live snapshot shows it: `users.public_identities`).
"""

from __future__ import annotations

import base64
import binascii
import csv
import io
import json
import time
import unicodedata
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Final, get_args

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.bidlog import ResumeMark, clock_left_ms, read_resumes, read_start_deadline, reset_s
from app.core.clock import Phase, from_ms, to_ms
from app.core.drop_codes import parse as parse_code
from app.core.fees import gross_spend  # B22b: moved to app/core (one formula with My drops)
from app.core.hashchain import ChainRow, daily_root, iso_ms, verify_chain
from app.core.limits import addis_date
from app.core.money import Santim, require_int
from app.core.reports import addis_day_bounds, mean_half_up
from app.modules.drops.interface import ProductCategory, get_public_by_code
from app.modules.public_log import repo, share_page
from app.modules.public_log.repo import WinnersFilter
from app.modules.public_log.share_page import SharedDrop
from app.modules.registrations.interface import counts, registered_among
from app.modules.users.interface import public_identities
from app.modules.wallet.interface import drop_refunds
from app.shared.db import db_now_ms, sqlstate_of, tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.logging import get_logger

PAGE_MAX: Final = 500
SEQ_MAX: Final = 2**63 - 1  # bigint: the newest page's bound (B19b)
CSV_COLUMNS: Final = ("seq", "handle", "bid_number", "accepted_at", "prev_hash", "hash")
RESULT_STATUSES: Final = frozenset(
    {"AWARDED", "NO_WINNER", "FULFILLED", "FORFEITED", "CANCELLED", "POSTPONED"}
)
REFUND_STATUSES: Final = frozenset({"CANCELLED", "POSTPONED"})
ADMIN_ACTOR: Final = "ADMIN"  # B38: the writer of `drop.resumed` (`lifecycle.write_command_audit`)
WON_STATUSES: Final = frozenset({"AWARDED", "FULFILLED", "FORFEITED"})
CLOSED_STATUSES: Final = WON_STATUSES | {"NO_WINNER"}  # ended by the clock: `closed_at` (B19b's `endedAt`)
# B21b (ADR-019 §4, O5): the bid log is public before the start and once the drop ends, and `log.csv` once
# it ends (the result's statuses). Allow-lists: any other status (LIVE, PAUSED, and one added later) is its
# players' and 409 (security review NIT 1: fail closed).
PUBLIC_BID_LOG_STATUSES: Final = RESULT_STATUSES | {"SCHEDULED"}
LOG_CSV_STATUSES: Final = RESULT_STATUSES

# Who reads the bid log (B21b): the user whose session verified, the problem the Authorization header raised
# (kept: it counts only while the drop runs), or None without a header.
Reader = uuid.UUID | ProblemError | None

log = get_logger(__name__)


def _hex(value: bytes | memoryview | None) -> str | None:
    return None if value is None else bytes(value).hex()


@dataclass(frozen=True, slots=True)
class PublicDrop:
    id: uuid.UUID
    code: str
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
        code=row.code,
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
async def check_reader(conn: AsyncConnection, drop: PublicDrop, reader: Reader) -> None:
    """B21b (ADR-019 §4): while the drop is LIVE or PAUSED (any status but SCHEDULED or ended) only its
    players read the bid log: no header 401 `UNAUTHENTICATED`, the header's own problem (401, or 403
    `FORBIDDEN` for an account that isn't active), no ACTIVE registration 403 `NOT_REGISTERED`. Before the
    start and once it ends the reader is ignored (a header that doesn't verify too). In the caller's
    snapshot, so the status that decides is the page's."""
    if drop.status in PUBLIC_BID_LOG_STATUSES:
        return
    if reader is None:
        raise ProblemError(ErrorCode.UNAUTHENTICATED, 401, "the bid log of a running drop is for its players")
    if isinstance(reader, ProblemError):
        raise reader
    if drop.id not in await registered_among(conn, reader, [drop.id]):
        raise ProblemError(ErrorCode.NOT_REGISTERED, 403, "the bid log of a running drop is for its players")


async def bids_page(
    conn: AsyncConnection,
    drop_id: uuid.UUID,
    after_seq: int,
    limit: int,
    *,
    reader: Reader,
    newest_first: bool = False,
    before_seq: int | None = None,
) -> list[dict[str, Any]]:
    """`PublicBid` JSON, at most `limit` (1..500): oldest first, bids with seq > `after_seq`; newest first
    (B19b), bids with seq < `before_seq` (exclusive; None: the newest page). The router answers a mix with 422
    before this runs: here it is a caller bug. While the drop runs, `reader` must be one of its players
    (`check_reader`, B21b)."""
    if not 1 <= limit <= PAGE_MAX or after_seq < 0:
        raise ValueError("after_seq >= 0 and 1 <= limit <= 500")
    if newest_first and after_seq != 0:
        raise ValueError("after_seq is for oldest first only")
    if before_seq is not None and (not newest_first or not 1 <= before_seq <= SEQ_MAX):
        raise ValueError("before_seq is for newest first only, 1..2**63-1")
    await check_reader(conn, await public_drop(conn, drop_id), reader)
    if newest_first:
        upto = SEQ_MAX if before_seq is None else before_seq - 1
        rows = await repo.bids_page_desc(conn, drop_id, upto, limit)
    else:
        rows = await repo.bids_page(conn, drop_id, after_seq, limit)
    masks = await public_identities(conn, (r.user_id for r in rows))
    start, resumes = await _clock_marks(conn, drop_id) if rows else (None, ())
    return [
        {
            "seq": int(r.seq),
            "handle": r.handle,
            "bidNumber": int(r.bid_number),
            "acceptedAt": iso_ms(r.accepted_at),
            **_bid_clock(r, start, resumes),
            "prevHash": bytes(r.prev_hash).hex(),
            "hash": bytes(r.hash).hex(),
            "phoneMask": ident.phone_mask if (ident := masks.get(r.user_id)) is not None else None,
        }
        for r in rows
    ]


async def _clock_marks(
    conn: AsyncConnection, drop_id: uuid.UUID
) -> tuple[int | None, tuple[ResumeMark, ...] | None]:
    """B38: the first deadline the engine's start set and the drop's resumes (`core.bidlog`), from their audit
    rows, in the page's snapshot. A resume row not written by the admin command (`ADMIN_ACTOR`) is read as
    unreadable, so it nulls the drop's clocks rather than being skipped (fail closed, B38 review)."""
    rows = await repo.clock_marks(conn, drop_id)
    start = read_start_deadline([r.deadline_at for r in rows if r.action == "drop.started"])
    resumes = read_resumes(
        (r.last_seq if r.actor_type == ADMIN_ACTOR else None, r.deadline_at)
        for r in rows
        if r.action == "drop.resumed"
    )
    return start, resumes


def _bid_clock(row: Any, start: int | None, resumes: tuple[ResumeMark, ...] | None) -> dict[str, int | None]:
    """B38: `resetS` and `clockLeftMs` of one page row (null where they can't be exact: `core.bidlog`)."""
    seq, accepted = int(row.seq), to_ms(row.accepted_at)
    prev_row = None if row.prev_deadline is None else to_ms(row.prev_deadline)
    prev = start if seq == 1 else prev_row
    return {
        "resetS": reset_s(accepted, to_ms(row.deadline_after)),
        "clockLeftMs": clock_left_ms(seq=seq, accepted_ms=accepted, prev_deadline_ms=prev, resumes=resumes),
    }


LogRow = tuple[int, str, int, str, str, str]


async def log_rows(conn: AsyncConnection, drop_id: uuid.UUID) -> tuple[str | None, list[LogRow]]:
    """The genesis and every bid of the log, as text cells. Only the read: the caller formats the CSV after
    the connection is back in the pool (security review S1). 409 `INVALID_STATE` until the drop ends (B21b,
    ADR-019 §4): its players read the bid log meanwhile. A drop that ended without starting has no genesis:
    the header alone."""
    drop = await public_drop(conn, drop_id)
    if drop.status not in LOG_CSV_STATUSES:
        raise ProblemError(ErrorCode.INVALID_STATE, 409, "the log is published once the drop ends")
    if drop.genesis_hash is None:
        return None, []
    rows = [
        (
            int(r.seq),
            r.handle,
            int(r.bid_number),
            iso_ms(r.accepted_at),
            bytes(r.prev_hash).hex(),
            bytes(r.hash).hex(),
        )
        for r in await repo.all_bids(conn, drop_id)
    ]
    return drop.genesis_hash, rows


def format_log_csv(genesis: str | None, rows: list[LogRow]) -> str:
    """`log.csv` (contract): the header, the genesis as row 0, then every bid; the header only before the
    start. Pure CPU: the router runs it in a thread, off the event loop."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    if genesis is not None:
        writer.writerow((0, "", "", "", "", genesis))
        writer.writerows(rows)
    return out.getvalue()


# ------------------------------------------------------------------ the result (D1–D4; B19b)
def has_cancel_time(drop: PublicDrop) -> bool:
    """A drop cancelled after its start (it has a chain): its `endedAt` is the cancel's audit time."""
    return drop.status == "CANCELLED" and drop.genesis_hash is not None


def ended_at(drop: PublicDrop, cancelled_at: datetime | None) -> datetime | None:
    """`DropResult.endedAt` (B19b), the daily roots' rule (`repo._ENDED_IN`), for drops with a chain only:
    `closed_at` for a drop the clock ended; the first `drop.cancelled` audit time for one cancelled after its
    start; else None (POSTPONED, or cancelled before the start)."""
    if drop.genesis_hash is None:
        return None
    if drop.status in CLOSED_STATUSES:
        return drop.closed_at
    return cancelled_at if has_cancel_time(drop) else None


WINNER_FIELDS: Final = ("winningBid", "winnerBidsUsed", "winnerSpentSantim", "winnerPhoneMask")


def _winner(award: Any | None, mask: str | None) -> dict[str, Any]:
    """The winner's public fields (B19b), all None without an award. The bid figures are the winner's
    registration, as their own `mine` shows them: entry fee + bid fees, gross (`spent_santim` never goes
    down). No cancel or postpone refund reaches a won drop (only SCHEDULED, LIVE or PAUSED drops are
    cancelled); a later dispute refund isn't subtracted (money review MINOR 1, 2). A winner without a
    registration (a broken row) leaves the two figures None: the invariants `bid_without_registration` and
    `award_winner_wrong` report it, not this uncapped public read (security review NIT 1)."""
    if award is None:
        return dict.fromkeys(WINNER_FIELDS)
    registered = award.bids_used is not None
    bid = {"seq": int(award.seq), "handle": award.handle, "acceptedAt": iso_ms(award.accepted_at)}
    return {
        "winningBid": bid,
        "winnerBidsUsed": int(award.bids_used) if registered else None,
        "winnerSpentSantim": gross_spend(award.entry_fee_santim, award.spent_santim) if registered else None,
        "winnerPhoneMask": mask,
    }


async def result(conn: AsyncConnection, drop_id: uuid.UUID, user_id: uuid.UUID | None) -> dict[str, Any]:
    """`DropResult` JSON. 404 like every public read; 409 INVALID_STATE before the drop is over (D4). The
    winner's mask is read now (`public_identities`: their current opt-in, rule 11), never from a copy."""
    drop = await public_drop(conn, drop_id)
    if drop.status not in RESULT_STATUSES:
        raise ProblemError(ErrorCode.INVALID_STATE, 409, "the drop isn't over yet")
    award = await repo.award(conn, drop_id)
    bidders = await repo.bidder_count(conn, drop_id) if drop.last_seq > 0 else 0
    cancel_time = await repo.cancelled_at(conn, drop_id) if has_cancel_time(drop) else None
    mask: str | None = None
    if award is not None:
        ident = (await public_identities(conn, [award.winner_user_id])).get(award.winner_user_id)
        mask = None if ident is None else ident.phone_mask
    mine: dict[str, Any] | None = None
    refunded: int | None = None
    if user_id is not None:
        reg = await repo.registration(conn, drop_id, user_id)
        if reg is not None:
            mine = {
                "won": award is not None and award.winner_user_id == user_id and drop.status in WON_STATUSES,
                "bidsUsed": int(reg.bids_used),
                "spentSantim": gross_spend(reg.entry_fee_santim, reg.spent_santim),
            }
        if drop.status in REFUND_STATUSES:
            bids = await repo.my_bid_ids(conn, drop_id, user_id)
            refunded = int((await drop_refunds(conn, drop_id, [user_id], bids)).get(user_id, 0))
    ended = ended_at(drop, cancel_time)
    return {
        "dropId": str(drop.id),
        "code": drop.code,
        "status": drop.status,
        "winnerHandle": None if award is None else award.handle,
        "endedAt": None if ended is None else iso_ms(ended),
        **_winner(award, mask),
        "bidderCount": bidders,
        "closedAt": None if drop.closed_at is None else iso_ms(drop.closed_at),
        "totalBids": drop.last_seq,
        "finalHash": drop.final_hash,
        "cancelReason": drop.cancel_reason,
        "refundedSantim": refunded,
        "mine": mine,
    }


# ------------------------------------------------------------------ shared answers (B31)
SHARE_BLOCKERS: Final = ("winnerPhoneMask", "deliveryPhotoUrl")


def shareable(body: dict[str, Any]) -> bool:
    """B31 (plan D4): a result or a winners page may be shared (the same answer for everyone for N seconds)
    only while it shows no winner's phone mask and no delivery photo, in the body or any of its items: an
    opt-out must hide them at once (contract), and a shared answer may be N seconds old. Masks are opt-in, so
    most are."""
    rows: list[dict[str, Any]] = body.get("items", [body])
    return not any(row.get(name) is not None for row in rows for name in SHARE_BLOCKERS)


# ------------------------------------------------------------------ winners (B23a)
WINNERS_PAGE: Final = 20
WINNERS_STATEMENT_TIMEOUT_MS: Final = 2000  # far above the read at demo scale (security review MINOR 2)
CURSOR_MAX_LEN: Final = 200  # the contract's maxLength
Q_MAX_LEN: Final = 60
_CURSOR_MS_MAX: Final = 4_102_444_800_000  # 2100-01-01: no `closed_at` in a cursor is later
_LIKE_SPECIALS: Final = str.maketrans({"\\": "\\\\", "%": "\\%", "_": "\\_"})
_UNSEARCHABLE: Final = frozenset({"Cc", "Cf"})  # control and format characters
QUERY_CANCELED: Final = "57014"  # the read's `statement_timeout` ran out (the router answers 503)


def _invalid(name: str, msg: str, kind: str) -> ProblemError:
    return ProblemError(
        ErrorCode.VALIDATION, 422, msg, errors=[{"loc": ["query", name], "msg": msg, "type": kind}]
    )


def _chip_token(chip: WinnersFilter) -> str | None:
    """B37: the filter as the cursor spells it (`kind:kit`, `category:PHONE`), None without one."""
    return None if chip is None else f"{chip[0]}:{chip[1]}"


def encode_winners_cursor(closed_at: datetime, drop_id: uuid.UUID, chip: WinnersFilter = None) -> str:
    """The page's last item as an opaque keyset position. `closed_at` is millisecond-aligned (the closer sets
    it so), so the position is exact. B37: a filtered page's cursor carries its filter (`f`); an unfiltered
    one writes none, as every cursor before 0.13.46 did, so those keep paging."""
    data: dict[str, Any] = {"c": to_ms(closed_at), "i": str(drop_id)}
    if (token := _chip_token(chip)) is not None:
        data["f"] = token
    raw = json.dumps(data, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).rstrip(b"=").decode("ascii")


def decode_winners_cursor(cursor: str, chip: WinnersFilter = None) -> tuple[datetime, uuid.UUID]:
    """The keyset position, or 422 `VALIDATION` (`loc: [query, cursor]`) for anything this server didn't
    make, or (B37) a cursor of another filter or of none: its `f` must be this request's, absent without one
    (as `/drops`' `kind`)."""
    bad = _invalid("cursor", "cursor is malformed or from another category or kind", "cursor")
    if len(cursor) > CURSOR_MAX_LEN:
        raise bad
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        if not isinstance(data, dict) or set(data) - {"f"} != {"c", "i"} or type(data["c"]) is not int:
            raise ValueError("cursor fields")
        if not 0 <= data["c"] <= _CURSOR_MS_MAX or type(data["i"]) is not str:
            raise ValueError("cursor values")
        if data.get("f") != _chip_token(chip):
            raise ValueError("cursor from another filter")
        decoded = from_ms(data["c"]), uuid.UUID(data["i"])
    except (ValueError, TypeError, OverflowError, binascii.Error, UnicodeDecodeError):
        raise bad from None
    if encode_winners_cursor(*decoded, chip) != cursor:  # only this server's own spelling (security NIT 1)
        raise bad
    return decoded


def winners_chip(category: str | None, kind: str | None) -> WinnersFilter:
    """B37: the one chip of a request, or 422 `VALIDATION` (`loc: [query, kind]`) for both."""
    if category is not None and kind is not None:
        raise _invalid("kind", "category and kind are one filter at a time: send one", "one_filter")
    if kind is not None:
        return ("kind", kind)
    return None if category is None else ("category", category)


def winners_search(q: str) -> tuple[str, str | None]:
    """`q` as (an ILIKE pattern of the product name, the canonical drop code or None), or 422 `VALIDATION`
    (`loc: [query, q]`) when it is empty after trimming, too long or holds a control or format character
    (Postgres can't take a NUL: it would be a 500; Cf as `redaction.public_text_problem`, security NIT 2).
    The pattern escapes `\\`, `%` and `_` so they match themselves; the code is read as
    `GET /drops/by-code/{code}` reads it. Nothing here can reach a phone number (O23)."""
    text_ = q.strip()
    if not text_ or len(text_) > Q_MAX_LEN or any(unicodedata.category(c) in _UNSEARCHABLE for c in text_):
        raise _invalid("q", "q must be 1-60 characters with no control or format character", "q")
    return f"%{text_.translate(_LIKE_SPECIALS)}%", parse_code(text_)


def _winner_item(row: Any, mask: str | None, registered_count: int) -> dict[str, Any]:
    return {
        "dropId": str(row.id),
        "code": row.code,
        "productName": row.name,
        "image": row.image,
        "imageSmall": row.image_small,
        "imageMedium": row.image_medium,
        "referencePriceSantim": None
        if row.reference_price_santim is None
        else int(row.reference_price_santim),
        "category": row.category,
        "kind": row.kind,  # B33: a kit's win says so (its items are on the drop)
        "registeredCount": registered_count,  # B33: as `DropSummary.registeredCount`
        "entryFeeSantim": int(row.entry_fee_santim),  # B33: the winner's paid entry, the drop's fee
        "winnerHandle": row.handle,
        "winnerPhoneMask": mask,
        "winnerBidsUsed": int(row.bids_used),
        "winnerSpentSantim": gross_spend(row.entry_fee_santim, row.spent_santim),  # as `DropResult`'s
        "closedAt": iso_ms(row.closed_at),
        "deliveryPhotoUrl": None,  # B23f: the publishable photo, only while the winner consents
        # request 022, the owner's B (B23c): handed over or not, nothing else (no "booked", no date or place)
        "deliveryStatus": "DELIVERED" if row.status == "FULFILLED" else None,
    }


# B37: the stats row and the chips (`stats`, `filters`) of the first page
STATS_MIN_WINNERS: Final = 10  # the owner (8 Dec 2026): "From 10 winners"; null below
OVERVIEW_TTL_S: Final = 10.0  # as `/winners`' shared answer's N (`shared_reads.SHARED_READS`)
_CHIP_ORDER: Final[dict[tuple[str, str], int]] = {
    **{("category", c): i for i, c in enumerate(get_args(ProductCategory))},
    ("kind", "kit"): len(get_args(ProductCategory)),
}  # ties: the contract's `ProductCategory` order, then `kit` (plan D3)
Overview = tuple[dict[str, int] | None, list[dict[str, Any]] | None]


def winners_overview(groups: list[Any]) -> Overview:
    """(`stats`, `filters`) from `repo.winner_groups`' rows (per kind and category: `shown`, `won`,
    `value_santim`, `entry_santim`, `spent_santim`). Chips count every row shown, a kit under `kind` only;
    most first, ties in `_CHIP_ORDER`, zeros left out. Stats count the AWARDED and FULFILLED rows (`won`),
    null below `STATS_MIN_WINNERS`; the average is `gross_spend` of the sums ÷ `won`, half up (rule 1)."""
    chips: dict[tuple[str, str], int] = {}
    won = value = entry = spent = 0
    for g in groups:
        key = ("kind", "kit") if g.kind == "KIT" else ("category", g.category)
        # require_int, never int(): a lost bigint cast (a Decimal from `sum`) fails loudly (money NIT 1)
        chips[key] = chips.get(key, 0) + require_int(g.shown, "shown")
        won += require_int(g.won, "won")
        value += require_int(g.value_santim, "value_santim")
        entry += require_int(g.entry_santim, "entry_santim")
        spent += require_int(g.spent_santim, "spent_santim")
    filters = [
        {name: chip, "count": count}
        for (name, chip), count in sorted(
            chips.items(), key=lambda kc: (-kc[1], _CHIP_ORDER.get(kc[0], len(_CHIP_ORDER)), kc[0][1])
        )
        if count > 0
    ]
    if won < STATS_MIN_WINNERS:
        return None, filters
    stats = {
        "prizesWon": won,
        "totalPrizeValueSantim": value,
        "averageSpentSantim": mean_half_up(gross_spend(entry, spent), won),
    }
    return stats, filters


class OverviewCopy:
    """B37 (plan D1): this process's copy of the first page's (`stats`, `filters`), kept `ttl_s` seconds so a
    first page that isn't shared (`q`, an Authorization header, a mask) doesn't recount. Read and filled
    inside the caller's snapshot; concurrent misses each count (one cheap statement), and an older count never
    replaces a newer one. The count runs in a savepoint: past the read's time limit (57014; security review
    MINOR 1) the page keeps its items with both null (the contract's "couldn't count in time"; never an older
    copy: contract review MAJOR 1), and nobody recounts for `ttl_s`, so a slow count can't hold the cap on
    every first page. No clock but the one given."""

    def __init__(self, ttl_s: float = OVERVIEW_TTL_S, clock: Callable[[], float] = time.monotonic) -> None:
        self._ttl_s, self._clock = ttl_s, clock
        self._kept: tuple[float, Overview] | None = None
        self._failed_at: float | None = None

    async def get(self, conn: AsyncConnection) -> Overview:
        now = self._clock()
        if self._kept is not None and now - self._kept[0] < self._ttl_s:
            return self._kept[1]
        if self._failed_at is not None and now - self._failed_at < self._ttl_s:
            return None, None
        try:
            async with conn.begin_nested():
                groups = await repo.winner_groups(conn)
        except DBAPIError as exc:
            if sqlstate_of(exc) != QUERY_CANCELED:
                raise
            self._failed_at = now
            log.warning("winners_overview_timed_out")
            return None, None
        overview = winners_overview(groups)
        if self._kept is None or now >= self._kept[0]:  # security NIT 3: never older over newer
            self._kept, self._failed_at = (now, overview), None
        return overview


async def winners(
    conn: AsyncConnection,
    *,
    after: tuple[datetime, uuid.UUID] | None = None,
    search: tuple[str, str | None] | None = None,
    chip: WinnersFilter = None,
    overview: OverviewCopy | None = None,
    limit: int = WINNERS_PAGE,
) -> dict[str, Any]:
    """`GET /winners`' page: `Winner` items newest `closedAt` first and the next cursor (null on the last
    page). The figures are the result's (B19b: the registration's gross spend, before any refund; B33: its
    entry fee, so entry + the bid fees = `winnerSpentSantim`); the drop's ACTIVE registrations (B33, as the
    drop lists count them: `registrations.counts`, batched); the mask is read now through `public_identities`
    (the winner's current opt-in, rule 11); never a photo yet (B23f); `deliveryStatus` from the drop's status
    (B23c, request 022). B37: `chip` narrows the items (its cursor carries it); the first page (no `after`)
    carries `stats` and `filters` over the whole list, from `overview` (a fresh count without one), later
    pages null."""
    if not 1 <= limit <= WINNERS_PAGE:
        raise ValueError("1 <= limit <= 20")
    await repo.limit_statements(conn, WINNERS_STATEMENT_TIMEOUT_MS)
    rows = await repo.winners(conn, after=after, search=search, limit=limit + 1, chip=chip)
    page = rows[:limit]
    masks = await public_identities(conn, (r.winner_user_id for r in page))
    registered = await counts(conn, [r.id for r in page])  # B33: one batched count, in this snapshot
    items = [
        _winner_item(
            r,
            ident.phone_mask if (ident := masks.get(r.winner_user_id)) is not None else None,
            registered[r.id],
        )
        for r in page
    ]
    last = page[-1] if len(rows) > limit else None
    stats: dict[str, int] | None = None
    filters: list[dict[str, Any]] | None = None
    if after is None:
        stats, filters = await (overview or OverviewCopy(ttl_s=0)).get(conn)
    return {
        "items": items,
        "nextCursor": None if last is None else encode_winners_cursor(last.closed_at, last.id, chip),
        "stats": stats,
        "filters": filters,
    }


# ------------------------------------------------------------------ B23e: the share page's drop
async def shared_drop(conn: AsyncConnection, code: str) -> SharedDrop | None:
    """The drop a crawler's share page shows (`code` canonical: `core.drop_codes.parse`), read through
    `drops.interface` (a published drop with an image; a DRAFT looks like an unknown code), or None."""
    try:
        view = await get_public_by_code(conn, code)
    except ProblemError as exc:
        if exc.code is not ErrorCode.NOT_FOUND:
            raise
        return None
    return share_page.shared_drop(
        code=view.code,
        status=view.status,
        start_at=view.start_at,
        entry_fee_santim=view.entry_fee_santim,
        product_name=view.product.name,
        images=view.product.images,
        image_medium=view.product.image_medium,
    )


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
ALERT_AFTER: Final = timedelta(
    hours=1
)  # a due day still unpublished this long after it was due alerts, hourly
DAILY_ROOT_LOCK: Final = (
    4_204_011  # pg advisory lock key: one publishing transaction at a time across workers
)
MAX_DAYS_PER_RUN: Final = 31
BUSY_SQLSTATES: Final = frozenset({"57014", "55P03"})  # statement or lock timeout: wait, try next run
NOT_DUE: Final = frozenset({"the day isn't over", "no drop has ended yet", "another run holds the lock"})


@dataclass(frozen=True, slots=True)
class EndedDrop:
    drop_id: uuid.UUID
    status: str
    ended_at: datetime


@dataclass(frozen=True, slots=True)
class PublishRun:
    """What a run did: the days it published (oldest first), and the day it stopped at, with why. `bad_drops`:
    drops whose chain doesn't verify; `blocking`: LIVE drops due to end in the waiting day."""

    published: tuple[date, ...]
    waiting: date | None
    reason: str | None
    bad_drops: tuple[str, ...] = ()
    blocking: tuple[str, ...] = ()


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
    `last_seq`) disagrees. One drop's bids at a time (a heavy day stays under the statement timeout)."""
    heads: dict[uuid.UUID, str] = {}
    bad: list[str] = []
    for d in await repo.chain_terms(conn, drop_ids) if drop_ids else []:
        rows = [
            ChainRow(
                int(r.seq),
                r.handle,
                int(r.bid_number),
                iso_ms(r.accepted_at),
                bytes(r.prev_hash).hex(),
                bytes(r.hash).hex(),
            )
            for r in await repo.chain_bids(conn, d.id)
        ]
        genesis = _hex(d.genesis_hash)
        stored = _hex(d.last_bid_hash) or genesis
        check = verify_chain(
            drop_id=str(d.id),
            start_at_iso=iso_ms(d.start_at),
            ladder_santim=tuple(Santim(int(f)) for f in d.fee_ladder_santim),
            phases=phases_of(d.phases),
            genesis_hash=genesis or "",
            rows=rows,
        )
        if check.ok and check.final_hash == stored and len(rows) == int(d.last_seq):
            heads[d.id] = str(check.final_hash)
        else:
            bad.append(str(d.id))
    return heads, sorted(bad)


async def _publish_next(conn: AsyncConnection, now: datetime | None) -> PublishRun:
    """One day, in the caller's transaction: the day after the last published one (or the first drop's day).

    Waits while: another run's transaction holds the lock; the day isn't over plus `PUBLISH_DELAY`; a
    transaction of this role that began before the day's end is still open (it may be a cancel, a resume or a
    start that read its clock inside the day: review C1); a LIVE drop is due to end in the day; a chain
    doesn't verify. The open-transaction and overdue checks run before the drops are read, so whatever they
    let through has committed and is seen."""
    locked = (
        await conn.execute(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": DAILY_ROOT_LOCK})
    ).scalar()
    if not locked:
        return PublishRun((), None, "another run holds the lock")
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
    if await repo.open_transactions_since(conn, end):
        return PublishRun((), day, "a transaction from before the day's end is still open")
    overdue = await repo.overdue_live(conn, end)
    if overdue:
        return PublishRun((), day, "a LIVE drop is due to end in it", blocking=tuple(str(d) for d in overdue))
    ended = await day_drops(conn, day)
    heads, bad = await verified_heads(conn, [e.drop_id for e in ended])
    if bad:
        return PublishRun((), day, "a drop's chain doesn't verify", tuple(bad))
    root = daily_root(heads[e.drop_id] for e in ended)
    rows = [(e.drop_id, bytes.fromhex(heads[e.drop_id]), e.status, e.ended_at) for e in ended]
    if await repo.insert_root(conn, day, bytes.fromhex(root), rows):
        log.info("daily_root_published", day=day.isoformat(), drops=len(rows), root=root)
    return PublishRun((day,), None, None)


async def overdue_days(conn: AsyncConnection) -> list[date]:
    """Review C2: once publishing has started, every Addis day from the first published one that has been due
    for `ALERT_AFTER` is published (no gap, no stall). On the DB clock; for the nightly invariant."""
    first = await repo.first_published_day(conn)
    if first is None:
        return []
    last_due = addis_date(await db_now_ms(conn) - PUBLISH_DELAY - ALERT_AFTER) - timedelta(days=1)
    if last_due < first:
        return []
    published = {r.day for r in await repo.roots_between(conn, first, last_due)}
    return [
        d for i in range((last_due - first).days + 1) if (d := first + timedelta(days=i)) not in published
    ]


def _report_waiting(run: PublishRun, now: datetime, alert: Callable[[str], None]) -> None:
    """A due day that can't be published is never silent (review C2): a warning every run with the day, the
    reason and drop ids only, and an alert once an hour (the run in the first 5 minutes of the hour) once it
    is `ALERT_AFTER` late."""
    if run.waiting is None or run.reason in NOT_DUE:
        return
    late = now - (addis_day_bounds(run.waiting)[1] + PUBLISH_DELAY)
    log.warning(
        "daily_root_waiting",
        day=run.waiting.isoformat(),
        reason=run.reason,
        late_s=int(late.total_seconds()),
        bad_drop_ids=list(run.bad_drops),
        blocking_drop_ids=list(run.blocking),
    )
    if (run.bad_drops or late >= ALERT_AFTER) and now.minute < 5:
        alert(f"daily root {run.waiting.isoformat()} not published: {run.reason}")


async def publish_daily_roots(
    engine: AsyncEngine,
    *,
    alert: Callable[[str], None] = _sentry_alert,
    max_days: int = MAX_DAYS_PER_RUN,
    now: datetime | None = None,
) -> PublishRun:
    """Publish every past Addis day that is due, oldest first, one transaction each, until one has to wait.
    Each transaction takes a transaction advisory lock first (it ends with the transaction, so a dead worker
    can't keep it); the PRIMARY KEY on the day backs it. A statement or lock timeout is a wait, retried next
    run. `now` is the DB clock (production); a test passes the moment it plays."""
    published: list[date] = []
    run = PublishRun((), None, "the run's day limit")
    for _ in range(max_days):
        try:
            async with tx(engine) as conn:
                step = await _publish_next(conn, now)
                clock = now or await db_now_ms(conn)
        except DBAPIError as exc:
            if sqlstate_of(exc) not in BUSY_SQLSTATES:
                raise
            run = PublishRun((), None, "busy: a statement or lock timed out")
            break
        published.extend(step.published)
        if not step.published:
            run = step
            _report_waiting(step, clock, alert)
            break
    return PublishRun(tuple(published), run.waiting, run.reason, run.bad_drops, run.blocking)

"""The notifications inbox (B22a; joint plan A8; contract `Notification`): the IN_APP channel.

Rows live in `inbox_notifications` (0019). The drop notices are written by the worker from committed rows,
never in the request that caused them (rule 6's spirit: commit first, notify second); a claim's change and a
demo credit write theirs in the transaction that commits them (B22f), before its audit row, so neither is seen
before its change commits:

- **OUTBID** (`outbid_pass`, the `inbox_outbid` job, every 5 s; plan D2, D7). For each LIVE or PAUSED drop
  whose `last_seq` is past its `inbox_outbid_progress` row: in one transaction, the progress row `FOR UPDATE
  SKIP LOCKED` (an overlapping pass skips the drop), the bids after it (at most `OUTBID_BATCH`, by seq: a
  seq is given under the drop's lock, so a drop's bids commit in seq order and nothing is missed),
  `core.inbox.outbids`, then one upsert per user and drop: `{handle, nextFeeSantim}`, unread again,
  `createdAt` now, only with a higher seq. A pass that starts after the drop stopped running writes nothing
  (the result notice follows); one racing the close writes, in the upsert's own statement, only while it still
  runs. The bids, registrations and the drop are read without a lock; no foreign key holds a drop row (D4).
  B22c (B22a NIT 9): none for a player on a break or excluded, nor a suspended or closed account
  (`nudge_recipients`, at the database clock in the pass's transaction); the progress still moves past those
  bids.
- **PRIZE_WAITING / WINNER_ANNOUNCED** (`result_rows`) and **DROP_CANCELLED** (`cancel_rows`), in B10's event
  transaction for that drop, after its fan-out mark (once per drop, retried with the event; plan D8, D9).
- **DROP_STARTING** (`starting_rows`, B22c), in B10's 15-minute reminder fan-out for that drop, after its
  mark: `{startAt}` to each ACTIVE registrant `nudge_recipients` keeps, whatever their SMS and push switches
  (the in-app channel; plan D4). Written once: a break taken after it leaves the row (no send-time check, as
  for any inbox row).
- **CLAIM_UPDATE** (`claim_update_row`, B22f): `{status}`, the new `Claim.status`, to the winner, one per
  change of the status after the award (`claims.service._follow`, under the claim's locks), whoever made it.
  Its reference is a fresh id per change (a claim can go back to a status it had); a replayed request never
  re-runs the change (its Idempotency-Key), nor a second run of the 14-day job (the status is checked again
  under the locks).
- **DEMO_CREDIT** (`demo_credit_row`, B22f): `{amountSantim}`, the booked credit's amount, `drop_id` NULL, in
  the credit's transaction (sign-up's, an admin's). Its reference is the credit's: once per credit. The dev
  seed tools' `TEST_CREDIT`s (`tools/seed.py`, `tools/seed_drop.py`) write none.
- Neither is a nudge: written whatever a break, an exclusion or a switch says (as PRIZE_WAITING).
- **The 90 days** (`purge`, hourly; plan D6): reads hide older rows at once, the job deletes them (0019's
  guard allows nothing younger).

Reads (`page`, `unread_count`) and marks (`mark_read`) serve `GET /me/notifications`, `POST
/me/notifications/read` and `Me.unreadNotifications` (`modules/users/router.py`). Rows hold a public handle
and amounts only, never a phone number or a mask (rule 11; 0019 CHECKs the keys). Logs carry counts and
error types.
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.claims import ROW_STATUSES
from app.core.clock import from_ms, to_ms
from app.core.fees import next_fee
from app.core.hashchain import iso_ms
from app.core.inbox import PAGE_SIZE, RETENTION_MS, outbids
from app.core.money import Santim, require_int
from app.modules.drops.interface import notice_info
from app.modules.limits.interface import restricted_user_ids
from app.modules.notifications import inbox_repo as repo
from app.modules.notifications.schemas import InboxOut, NotificationOut, NotificationParamsOut
from app.modules.users.interface import active_user_ids
from app.shared.db import db_now_ms, tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.ids import uuid7
from app.shared.logging import get_logger

log = get_logger("notifications.inbox")

RUNNING: Final = frozenset({"LIVE", "PAUSED"})
OUTBID_BATCH: Final = 1000  # bids read per drop and pass (the rest the next pass)
PURGE_BATCH: Final = 1000
CURSOR_MAX_LEN: Final = 200  # the contract's `cursor` maxLength
_CURSOR_MS_MAX: Final = 4_102_444_800_000  # 2100-01-01: no OverflowError → 500 (as drops' cursor)


def cut_of(now: datetime) -> datetime:
    """The oldest `createdAt` still kept at `now` (the database clock)."""
    return from_ms(to_ms(now) - RETENTION_MS)


# ---------------------------------------------------------------- the cursor (plan D11)
def encode_cursor(unread: bool, created_at: datetime, row_id: uuid.UUID) -> str:
    raw = json.dumps({"u": unread, "c": to_ms(created_at), "i": str(row_id)}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).rstrip(b"=").decode("ascii")


def decode_cursor(unread: bool, cursor: str) -> tuple[datetime, uuid.UUID]:
    bad = ProblemError(
        ErrorCode.VALIDATION,
        422,
        "cursor is malformed or from the other filter",
        errors=[{"loc": ["query", "cursor"], "msg": "bad cursor", "type": "cursor"}],
    )
    if len(cursor) > CURSOR_MAX_LEN:
        raise bad
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        if not isinstance(data, dict) or set(data) != {"u", "c", "i"} or data["u"] is not unread:
            raise ValueError("cursor fields")
        if type(data["c"]) is not int or not 0 <= data["c"] <= _CURSOR_MS_MAX:
            raise ValueError("cursor time out of range")
        row_id = uuid.UUID(str(data["i"]))
        if str(row_id) != data["i"]:  # exactly the form `encode_cursor` writes
            raise ValueError("cursor id")
        return from_ms(data["c"]), row_id
    except (ValueError, TypeError, KeyError, OverflowError, binascii.Error, UnicodeDecodeError):
        raise bad from None


# ---------------------------------------------------------------- reads and marks
async def unread_count(conn: AsyncConnection, user_id: uuid.UUID, now: datetime) -> int:
    """The bell: the caller's unread notices of the last 90 days."""
    return await repo.unread_count(conn, user_id, cut_of(now))


async def page(
    conn: AsyncConnection, user_id: uuid.UUID, now: datetime, *, unread: bool, cursor: str | None
) -> InboxOut:
    """One page of the caller's inbox, newest `createdAt` first, in the caller's snapshot."""
    after = None if cursor is None else decode_cursor(unread, cursor)
    cut = cut_of(now)
    rows = await repo.page(conn, user_id, cut=cut, unread=unread, after=after, limit=PAGE_SIZE + 1)
    more = len(rows) > PAGE_SIZE
    rows = rows[:PAGE_SIZE]
    drops = await notice_info(conn, {r.drop_id for r in rows if r.drop_id is not None})
    items = []
    for r in rows:
        drop = drops.get(r.drop_id) if r.drop_id is not None else None
        stored = r.params if isinstance(r.params, dict) else json.loads(r.params)
        items.append(
            NotificationOut(
                id=r.id,
                type=r.type,
                created_at=r.created_at,
                read_at=r.read_at,
                drop_id=r.drop_id,
                drop_code=None if drop is None else drop.code,
                product_name=None if drop is None else drop.product_name,
                params=NotificationParamsOut.of(stored),
            )
        )
    last = rows[-1] if more else None
    return InboxOut(
        items=items,
        next_cursor=None if last is None else encode_cursor(unread, last.created_at, last.id),
        unread_count=await repo.unread_count(conn, user_id, cut),
    )


async def mark_read(
    conn: AsyncConnection, user_id: uuid.UUID, *, ids: Collection[uuid.UUID] | None, up_to: uuid.UUID | None
) -> int:
    """`{ids}`: those of the caller's (others' ignored); `{all, upTo}`: every one at or before `upTo`'s
    `createdAt` (an unknown, foreign or expired `upTo` marks nothing: plan D5). Returns the rows marked."""
    if ids is not None:
        return await repo.mark_ids(conn, user_id, sorted(set(ids)))
    if up_to is None:  # pragma: no cover - `ReadIn` sends one of the two
        raise ValueError("ids or up_to")
    return await repo.mark_up_to(conn, user_id, up_to)


# ---------------------------------------------------------------- the worker's writes
async def nudge_recipients(
    conn: AsyncConnection, users: Sequence[uuid.UUID], now: datetime
) -> list[uuid.UUID]:
    """Of `users` (in their order), those a nudge may reach (B22c): an ACTIVE account (as the SMS path's
    USER_INACTIVE), not on a break or excluded at `now`, whatever `SAFER_PLAY_ENABLED` says. Read
    `repo.INSERT_CHUNK` users per statement (each stays small: the jobs' statement timeout)."""
    kept: list[uuid.UUID] = []
    for start in range(0, len(users), repo.INSERT_CHUNK):
        chunk = list(users[start : start + repo.INSERT_CHUNK])
        active = await active_user_ids(conn, chunk)
        restricted = await restricted_user_ids(conn, chunk, now)
        kept += [u for u in chunk if u in active and u not in restricted]
    return kept


async def result_rows(
    conn: AsyncConnection,
    drop_id: uuid.UUID,
    *,
    winner: uuid.UUID,
    handle: str,
    players: Collection[uuid.UUID],
) -> int:
    """An awarded drop (plan D8): PRIZE_WAITING for the winner, WINNER_ANNOUNCED `{handle}` (the winning
    bid's, as `DropResult.winnerHandle`: `repo.bid_handle`) for every other player in `players` (the drop's
    ACTIVE registrants), and nobody else."""
    rows = [repo.NewNotice(uuid7(), winner, drop_id, "PRIZE_WAITING", drop_id, {})]
    rows += [
        repo.NewNotice(uuid7(), u, drop_id, "WINNER_ANNOUNCED", drop_id, {"handle": handle})
        for u in players
        if u != winner
    ]
    return await repo.insert(conn, rows)


async def starting_rows(
    conn: AsyncConnection,
    drop_id: uuid.UUID,
    *,
    start_at: datetime,
    players: Collection[uuid.UUID],
    ref_id: uuid.UUID | None = None,
) -> int:
    """The drop starts in 15 minutes (B22c): DROP_STARTING `{startAt}` (the contract's date-time string; 0019
    CHECKs a string) for each player in `players` (the drop's ACTIVE registrants not on a break or excluded).
    Its reference is the reminder's (`service.reminder_ref`): the drop, or for a postponed drop one per start
    (B25), so a player gets one per start."""
    params = {"startAt": iso_ms(start_at)}
    ref = drop_id if ref_id is None else ref_id
    rows = [repo.NewNotice(uuid7(), u, drop_id, "DROP_STARTING", ref, params) for u in players]
    return await repo.insert(conn, rows)


async def cancel_rows(conn: AsyncConnection, drop_id: uuid.UUID, refunds: Mapping[uuid.UUID, int]) -> int:
    """A cancelled drop (plan D9, request 023): DROP_CANCELLED `{amountSantim}` for each player in `refunds`
    (the drop's REFUNDED registrants → what came back to their balance, 0 included)."""
    rows = [
        repo.NewNotice(uuid7(), u, drop_id, "DROP_CANCELLED", drop_id, {"amountSantim": int(amount)})
        for u, amount in refunds.items()
    ]
    return await repo.insert(conn, rows)


async def postponed_rows(
    conn: AsyncConnection,
    drop_id: uuid.UUID,
    *,
    ref_id: uuid.UUID,
    start_at: datetime,
    previous_start_at: datetime,
    players: Collection[uuid.UUID],
) -> int:
    """An admin moved the drop's start (B25): DROP_POSTPONED `{startAt, previousStartAt}` (the contract's
    date-time strings: the new start and the one it replaced) for each player in `players` (the drop's ACTIVE
    registrants), in the postpone's transaction. Its reference is the approval that applied it (`ref_id`): one
    per postpone, so a second postpone writes its own rows. Not a nudge: a break or an exclusion doesn't stop
    it (it is about the player's entry)."""
    params = {"startAt": iso_ms(start_at), "previousStartAt": iso_ms(previous_start_at)}
    rows = [repo.NewNotice(uuid7(), u, drop_id, "DROP_POSTPONED", ref_id, params) for u in players]
    return await repo.insert(conn, rows)


async def claim_update_row(conn: AsyncConnection, user_id: uuid.UUID, drop_id: uuid.UUID, status: str) -> int:
    """A prize claim's status changed (B22f): CLAIM_UPDATE `{status}` to its winner, in the change's
    transaction. `params` is this literal only, one of the claim row's statuses (never UNCLAIMED: the award is
    PRIZE_WAITING), never a field of the claim row (its name, phone, slot or proof: rule 11). A fresh
    reference per change: the change itself happens once (its key, its locks)."""
    if status not in ROW_STATUSES:
        raise ValueError("not a claim status a change can reach")
    row = repo.NewNotice(uuid7(), user_id, drop_id, "CLAIM_UPDATE", uuid7(), {"status": status})
    return await repo.insert(conn, [row])


async def demo_credit_row(
    conn: AsyncConnection, user_id: uuid.UUID, *, amount_santim: Santim, ref_id: uuid.UUID
) -> int:
    """Demo money was booked (B22f): DEMO_CREDIT `{amountSantim}`, no drop, in the credit's transaction.
    `ref_id` is the credit's (the ledger entry's `ref_id`): one row per credit. The amount is the booked
    credit's, an integer above 0 (rule 1: a float, a bool or a debit is a programming error, and the credit's
    transaction rolls back with it)."""
    amount = require_int(amount_santim, "amount_santim")
    if amount <= 0:
        raise ValueError("a demo credit's amount is above 0")
    params = {"amountSantim": amount}
    return await repo.insert(conn, [repo.NewNotice(uuid7(), user_id, None, "DEMO_CREDIT", ref_id, params)])


@dataclass(frozen=True, slots=True)
class OutbidResult:
    drops: int = 0
    written: int = 0
    failed: int = 0


async def outbid_pass(engine: AsyncEngine, *, batch: int = OUTBID_BATCH) -> OutbidResult:
    """`inbox_outbid`: the OUTBID rows of every running drop with unread bids, one transaction per drop. A
    failing drop is logged (its error type) and tried again by the next pass; the others go on."""
    async with engine.connect() as conn:
        due = await repo.outbid_due(conn)
    drops = written = failed = 0
    for drop_id, started in due:
        try:
            if not started:
                async with tx(engine) as conn:
                    await repo.start_progress(conn, drop_id)
            async with tx(engine) as conn:
                count = await _outbid_drop(conn, drop_id, batch)
        except Exception as exc:
            log.warning("inbox.outbid_failed", drop_id=str(drop_id), error=type(exc).__name__)
            failed += 1
            continue
        if count is not None:
            drops += 1
            written += count
    return OutbidResult(drops, written, failed)


async def _outbid_drop(conn: AsyncConnection, drop_id: uuid.UUID, batch: int) -> int | None:
    done = await repo.lock_progress(conn, drop_id)
    if done is None:
        return None  # another pass is reading this drop
    drop = await repo.running(conn, drop_id)
    if drop is None or drop.status not in RUNNING or drop.last_seq <= done:
        return None  # ended (no OUTBID once a drop ended: D7), or nothing new
    read = await repo.bids(conn, drop_id, max(done, 1), min(drop.last_seq, done + batch))
    if done > 0 and (not read or read[0].seq != done):  # pragma: no cover - bids are never deleted
        raise RuntimeError("the drop's last read bid is missing")
    previous, run = (read[0], read[1:]) if done > 0 else (None, read)
    if not run:  # pragma: no cover - last_seq is set in the bid's own transaction
        return None
    found = outbids(previous, run)
    if found:  # B22c (NIT 9): none on a break or an exclusion (the database clock), nor to a closed account
        reach = set(await nudge_recipients(conn, sorted({o.user_id for o in found}), await db_now_ms(conn)))
        found = [o for o in found if o.user_id in reach]
    used = await repo.bids_used(conn, drop_id, [o.user_id for o in found]) if found else {}
    ladder = [Santim(f) for f in drop.ladder]
    rows: list[repo.NewNotice] = []
    for o in found:
        if o.user_id not in used:  # pragma: no cover - every bidder holds a registration
            continue
        fee = next_fee(used[o.user_id], ladder)
        params: dict[str, Any] = {"handle": o.handle, "nextFeeSantim": None if fee is None else int(fee)}
        rows.append(repo.NewNotice(uuid7(), o.user_id, drop_id, "OUTBID", drop_id, params, o.seq))
    written = await repo.upsert_outbids(conn, drop_id, rows)
    await repo.advance(conn, drop_id, run[-1].seq)
    return written


@dataclass(frozen=True, slots=True)
class PurgeResult:
    notices: int = 0
    progress: int = 0


async def purge(engine: AsyncEngine, *, batch: int = PURGE_BATCH, max_batches: int = 100) -> PurgeResult:
    """`purge_inbox`: delete notices 90 days old, and the progress rows of drops that ended 90 days ago, in
    transactions of `batch` rows (each statement stays small: the jobs' statement timeout)."""
    notices = progress = 0
    for _ in range(max_batches):
        async with tx(engine) as conn:
            deleted = await repo.purge(conn, batch)
        notices += deleted
        if deleted < batch:
            break
    for _ in range(max_batches):
        async with tx(engine) as conn:
            deleted = await repo.purge_progress(conn, batch)
        progress += deleted
        if deleted < batch:
            break
    return PurgeResult(notices, progress)

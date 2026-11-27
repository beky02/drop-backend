"""B16e: the handle rename (`PATCH /me/handle`), in the router's transaction after its key lock and replay.

O13: at most once per 30 days on the database clock, never while the user is registered (ACTIVE) in a LIVE or
PAUSED drop. The order (plan §1), so that no drop of the user can go LIVE under a rename and no join slips
past it:

1. unlocked: the drops not ended (`drops.not_ended`) and the user's ACTIVE registrations among them
   (`registrations.registered_among`); one LIVE or PAUSED → 409 `HANDLE_LOCKED_LIVE`, nothing locked;
1b. unlocked too (security review M1): the user's handle and last rename, the DB clock, and the handle's
   holder: your own handle, the 30 days (5's checks) and another account's handle refuse here, so a rename
   that is sure to fail never takes a drop lock (a loop of them can't starve a go-LIVE). A refusal here
   answers for the moment it was read; only acceptance needs the locks;
2. the others (SCHEDULED, POSTPONED) `FOR SHARE` in id order (`drops.lock_for_registration`, the join's lock:
   drop first, rule 3), each status re-checked: a go-LIVE, pause or cancel waits for the rename from here;
3. `users FOR UPDATE` (the key update's lock, taken first): the user's join, bid and session inserts (their
   foreign-key KEY SHARE) wait for the commit from here, so the re-read in 6 is final;
4. `now`, the DB clock, after the locks (ADR-002); a held drop starting within `START_MARGIN_MS` (a minute) →
   409 `HANDLE_LOCKED_LIVE` (a bid at the start reads its identity before its drop lock: see the constant);
5. exactly the current handle → 409 `HANDLE_TAKEN`; the 30 days (`core.handles.next_handle_change`) → 409
   `HANDLE_CHANGE_TOO_SOON` + `nextChangeAt`;
6. 1's reads again: an ACTIVE registration in a drop not held in 2 (a join that committed between 1 and 3) →
   503 + `Retry-After`, nothing changed;
7. the UPDATE: a unique violation (another account, any case) → 409 `HANDLE_TAKEN`; the transaction rolls
   back.

A change of case only of the user's own handle passes the unique indexes (the same row) and counts as the
rename (B16d's D2). Nothing else is written: past bids keep `bids.handle` and the public log its hashes.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.clock import from_ms, to_ms
from app.core.handles import handle_changeable_at, next_handle_change
from app.core.hashchain import iso_ms
from app.modules.drops.interface import lock_for_registration, not_ended
from app.modules.registrations.interface import registered_among
from app.modules.users import repo
from app.modules.users.service import AuditEvent
from app.shared.db import constraint_of, db_now_ms, sqlstate_of
from app.shared.errors import ErrorCode, ProblemError

LOCKING: Final = frozenset({"LIVE", "PAUSED"})
# concurrency review MINOR 1: a bid reads its identity before its drop lock (`bids.service`), so a rename that
# commits while a bid waits on the drop at its start would let that bid hash the old handle. A rename is
# refused while a SCHEDULED drop of the user starts within this margin: far more than a bid's identity read
# and its drop lock are apart (one lock wait, 2 s), and longer than a rename can hold the drop (a few lock
# waits), so the go-LIVE never waits on a rename either.
START_MARGIN_MS: Final = 60_000
DEADLOCK: Final = "40P01"
HANDLE_UNIQUE: Final = frozenset({"users_handle_lower_uq", "users_handle_key"})  # 0014, 0001
JOINED_MEANWHILE: Final = "you joined a drop while the rename ran: retry shortly"


@dataclass(frozen=True, slots=True)
class Renamed:
    handle: str
    changeable_at: datetime
    event: AuditEvent  # `user.handle_changed`, for the router to write last


async def _registered_not_ended(conn: AsyncConnection, user_id: uuid.UUID) -> dict[uuid.UUID, str]:
    statuses = await not_ended(conn)
    mine = await registered_among(conn, user_id, sorted(statuses))
    return {drop_id: statuses[drop_id] for drop_id in mine}


LIVE_DETAIL: Final = "you can't change your handle while a drop you joined is live"


def _locked_live(detail: str = LIVE_DETAIL) -> ProblemError:
    return ProblemError(ErrorCode.HANDLE_LOCKED_LIVE, 409, detail)


def _starting() -> ProblemError:
    return _locked_live("a drop you joined starts within a minute: change your handle after it ends")


def _taken() -> ProblemError:
    return ProblemError(ErrorCode.HANDLE_TAKEN, 409, "this handle is taken")


def _refuse(current: Any, handle: str, now: datetime) -> None:
    """Your own handle → 409 `HANDLE_TAKEN`; within 30 days of the last rename → 409
    `HANDLE_CHANGE_TOO_SOON`."""
    if current.handle == handle:
        raise _taken()
    changed_at = current.handle_changed_at
    wait_until = next_handle_change(None if changed_at is None else to_ms(changed_at), to_ms(now))
    if wait_until is not None:
        raise ProblemError(
            ErrorCode.HANDLE_CHANGE_TOO_SOON,
            409,
            "you can change your handle once every 30 days",
            nextChangeAt=iso_ms(from_ms(wait_until)),
        )


async def rename(conn: AsyncConnection, user_id: uuid.UUID, handle: str) -> Renamed:
    """Rename the user to `handle` (already past the O13 rule, `core.handles.handle_reason`). Raises 409
    `HANDLE_LOCKED_LIVE`, `HANDLE_TAKEN`, `HANDLE_CHANGE_TOO_SOON` (+ `nextChangeAt`) or 503 (module doc)."""
    mine = await _registered_not_ended(conn, user_id)
    if not LOCKING.isdisjoint(mine.values()):
        raise _locked_live()
    _refuse(await repo.rename_state(conn, user_id), handle, await db_now_ms(conn))  # 1b: no lock yet
    holder = await repo.handle_holder(conn, handle)
    if holder is not None and holder.id != user_id:
        raise _taken()
    held: dict[uuid.UUID, datetime] = {}  # drop → its start
    for drop_id in sorted(mine):  # FOR SHARE never conflicts with FOR SHARE: the order is only tidy
        drop = await lock_for_registration(conn, drop_id)
        if drop.status in LOCKING:  # went LIVE before the lock
            raise _locked_live()
        held[drop_id] = drop.start_at
    current = await repo.lock_for_rename(conn, user_id)
    now = await db_now_ms(conn)  # after the locks (ADR-002): this check is the one that decides
    if any(to_ms(start) - to_ms(now) <= START_MARGIN_MS for start in held.values()):
        raise _starting()  # SCHEDULED, due within a minute (or due and not started yet)
    _refuse(current, handle, now)
    if not set(await _registered_not_ended(conn, user_id)) <= set(held):
        raise ProblemError(ErrorCode.INTERNAL, 503, JOINED_MEANWHILE, retry_after=1)
    try:
        await repo.set_handle(conn, user_id, handle, now)
    except IntegrityError as exc:
        if constraint_of(exc) in HANDLE_UNIQUE:
            raise _taken() from None
        raise
    except DBAPIError as exc:  # two users swapping handles at once can deadlock in the unique checks (NIT 5)
        if sqlstate_of(exc) == DEADLOCK:
            raise ProblemError(ErrorCode.INTERNAL, 503, "busy, retry shortly", retry_after=1) from None
        raise
    return Renamed(
        handle,
        from_ms(handle_changeable_at(to_ms(now))),
        AuditEvent("user.handle_changed", user_id, {"handle": handle, "previous": str(current.handle)}),
    )

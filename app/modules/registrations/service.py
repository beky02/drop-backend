"""Join and leave (TDD §5.5), my state in a drop, registration counts (B05).

`join` / `leave` run the whole request inside the caller's `tx()`, Idempotency-Key replay included, and
return the response to send. Any rejection is a `ProblemError` that rolls the transaction back, so a failed
join writes nothing (no registration row, no ledger entry, no counters, no outbox event, no stored key).

Join, in TDD §5.5 order:
0. the join gate (B09l, D1 = A): `repo.try_lock_join` on (drop, user), never waited for, the first lock taken.
   Held by another join of this user to this drop, whatever its key → 503 + Retry-After at once, nothing
   charged or stored, the drop never touched. Without it, that user's joins all share-lock the drop and queue
   (different keys on the INSERT, the same key on `lock_key`), each spending its own 50 ms on a busy wallet
   in turn, so the engine's start and the admin commands waited about N × 55 ms (B09c review finding 1;
   B09l review: the same key too, so the gate comes before `lock_key`);
0b. `lock_key` on (user, Idempotency-Key): one key on two drops (two gates) runs one after the other, and the
   second gets 422 from the replay. Without it two requests can both miss the replay, and the second loses
   `store` with 422 (concurrency review M1); for one drop the gate already keeps them apart;
1. replay a stored success for this key;
1b. an unlocked pre-check (`drops.peek_registration`, the DB clock in the same statement): a window that is
   already closed answers `JOIN_CLOSED` without touching the drop lock. A closed window never reopens, so this
   is final; without it, a burst of late join attempts at `start_at` keeps share-locking the drop row and
   starves the engine's start (`FOR UPDATE`), as the B05 race test showed;
2. `drops.lock_for_registration` (`FOR SHARE`; conflicts with the engine's `FOR UPDATE` at start), then read
   the DB clock **after** the lock;
3. open: SCHEDULED and `registration_opens_at <= now < start_at` (`core.schedule.registration_open`), else
   409 `JOIN_CLOSED`;
4. a paid entry needs `PAID_BIDDING_ENABLED` (409 `FLAG_OFF`; the ADR-009 trigger is the backstop);
5. `limits.assert_can_play`: 409 `EXCLUDED`, then `ON_BREAK` + `breakUntil`. No lock on `user_limits`
   (B04 decision 4);
6. `INSERT … ON CONFLICT DO NOTHING`. Existing row: a REFUNDED row is closed (plan D14); else 200
   `ALREADY_JOINED` with the existing registration (stored under this key);
7. fee > 0: `wallet.spend(ENTRY_FEE_DEBIT, REGISTRATION, drop_id, "entry:<drop_id>")` (wallet lock, then the
   spend counters: entry fees count toward the limits) and link the entry. The wallet wait is a true 50 ms
   (B09c, `JOIN_WALLET_WAIT_MS`), then 503 + Retry-After;
8. outbox `registered` with the ACTIVE count; store 201.

No audit row: the global audit lock would serialise every join; the ledger entry and the registration are the
record.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.clock import to_ms
from app.core.fees import next_fee
from app.core.hashchain import iso_ms
from app.core.money import Santim
from app.core.schedule import registration_open
from app.modules.drops.interface import DropForJoin, get_public, lock_for_registration, peek_registration
from app.modules.flags.interface import FlagKey, is_enabled
from app.modules.limits.interface import assert_can_play
from app.modules.registrations import repo
from app.modules.wallet.interface import LedgerType, RefType, get_balance, spend
from app.shared.db import db_now_ms
from app.shared.errors import ErrorCode, ProblemError
from app.shared.idempotency import StoredResponse, lock_key, replay, store
from app.shared.outbox import drop_topic, enqueue

ACTIVE: Final = "ACTIVE"
# B09c (R13 = A): how long a join may wait for its wallet while it holds the drop `FOR SHARE` (which the
# engine's start and the admin commands wait for), in all: a chain of writers can't renew it. Then 503 +
# Retry-After, nothing charged or stored.
JOIN_WALLET_WAIT_MS: Final = 50
# B09l: the 503 of a join while another join of the same user to the same drop holds the gate
JOIN_IN_PROGRESS: Final = "another join to this drop is in progress, retry shortly"
REFUNDED: Final = "REFUNDED"


@dataclass(frozen=True, slots=True)
class MyState:
    is_registered: bool
    entry_paid_santim: Santim
    bids_used: int
    spent_santim: Santim
    next_bid_number: int | None
    next_fee_santim: Santim | None
    is_leader: bool


def entry_key(drop_id: uuid.UUID) -> str:
    """The ledger idempotency key of an entry fee: one per user per drop (wallet README; plan D14)."""
    return f"entry:{drop_id}"


def _join_result(drop_id: uuid.UUID, fee: int, balance: int, registered_at: datetime) -> dict[str, Any]:
    return {
        "dropId": str(drop_id),
        "entryFeeSantim": int(fee),
        "balanceAfterSantim": int(balance),
        "registeredAt": iso_ms(registered_at),
    }


def _is_open(status: str, opens_at: datetime, start_at: datetime, now: datetime) -> bool:
    return status == "SCHEDULED" and registration_open(to_ms(opens_at), to_ms(start_at), to_ms(now))


def _closed(status: str, opens_at: datetime, now: datetime) -> ProblemError:
    if status == "SCHEDULED" and to_ms(now) < to_ms(opens_at):
        detail = f"registration opens at {iso_ms(opens_at)}"
    else:
        detail = "registration for this drop is closed"
    return ProblemError(ErrorCode.JOIN_CLOSED, 409, detail)


def _closed_for_leave() -> ProblemError:
    return ProblemError(ErrorCode.JOIN_CLOSED, 409, "registration for this drop is closed")


async def _registered_event(conn: AsyncConnection, drop: DropForJoin) -> None:
    count = await repo.count_active(conn, drop.id)
    await enqueue(
        conn,
        drop_topic(drop.id),
        {"type": "registered", "dropId": str(drop.id), "seq": drop.last_seq, "registeredCount": count},
    )


async def join(
    conn: AsyncConnection, user_id: uuid.UUID, drop_id: uuid.UUID, key: str, req_hash: bytes
) -> StoredResponse:
    if not await repo.try_lock_join(conn, drop_id, user_id):  # B09l: one join of a user to a drop at a time
        raise ProblemError(ErrorCode.INTERNAL, 503, JOIN_IN_PROGRESS, retry_after=1)
    await lock_key(conn, user_id, key)  # one key on two drops: one after the other (before any row lock)
    stored = await replay(conn, user_id, key, req_hash)
    if stored is not None:
        return stored
    peek = await peek_registration(conn, drop_id)  # no lock: final if closed
    if not _is_open(peek.status, peek.registration_opens_at, peek.start_at, peek.now):
        raise _closed(peek.status, peek.registration_opens_at, peek.now)
    drop = await lock_for_registration(conn, drop_id)
    now = await db_now_ms(conn)  # after the lock (ADR-002); this check is the one that decides
    if not _is_open(drop.status, drop.registration_opens_at, drop.start_at, now):
        raise _closed(drop.status, drop.registration_opens_at, now)
    if drop.entry_fee_santim > 0 and not await is_enabled(conn, FlagKey.PAID_BIDDING_ENABLED):
        raise ProblemError(ErrorCode.FLAG_OFF, 409, "paid entry is switched off")
    await assert_can_play(conn, user_id, now)

    if not await repo.insert(conn, drop_id, user_id, now):
        return await _already_joined(conn, user_id, drop, key, req_hash)

    fee = drop.entry_fee_santim
    if fee > 0:
        paid = await spend(
            conn,
            user_id,
            fee,
            LedgerType.ENTRY_FEE_DEBIT,
            RefType.REGISTRATION,
            drop_id,
            entry_key(drop_id),
            now,
            wallet_wait_ms=JOIN_WALLET_WAIT_MS,  # the drop is held FOR SHARE (B09c): 503 after a true 50 ms
        )
        if paid.entry.replayed:  # a paid registration can't be deleted, so this means corrupted data
            raise RuntimeError("entry fee already booked for a registration that no longer exists")
        await repo.set_entry(conn, drop_id, user_id, fee, paid.entry.id)
        balance = int(paid.entry.balance_after_santim)
    else:
        balance = int(await get_balance(conn, user_id))
    await _registered_event(conn, drop)
    row = await repo.get(conn, drop_id, user_id)
    if row is None:  # pragma: no cover - inserted above in this transaction
        raise RuntimeError("registration vanished")
    body = _join_result(drop_id, fee, balance, row.registered_at)
    await store(conn, user_id, key, req_hash, 201, body)
    return StoredResponse(201, body)


async def _already_joined(
    conn: AsyncConnection, user_id: uuid.UUID, drop: DropForJoin, key: str, req_hash: bytes
) -> StoredResponse:
    row = await repo.get(conn, drop.id, user_id)
    if row is None:  # the conflicting row was left (deleted) between the INSERT and this read
        raise ProblemError(ErrorCode.INTERNAL, 503, "busy, retry shortly", retry_after=1)
    if row.status == REFUNDED:  # plan D14: a refunded registration (postponed/cancelled) never comes back
        raise ProblemError(ErrorCode.JOIN_CLOSED, 409, "registration for this drop is closed")
    body = _join_result(
        drop.id, int(row.entry_fee_santim), int(await get_balance(conn, user_id)), row.registered_at
    )
    await store(conn, user_id, key, req_hash, 200, body)
    return StoredResponse(200, body)


async def leave(
    conn: AsyncConnection, user_id: uuid.UUID, drop_id: uuid.UUID, key: str, req_hash: bytes
) -> StoredResponse:
    """`DELETE …/registrations`: only while open and only unpaid (TDD §5.5; plan D11)."""
    await lock_key(conn, user_id, key)
    stored = await replay(conn, user_id, key, req_hash)
    if stored is not None:
        return stored
    peek = await peek_registration(conn, drop_id)  # no lock: final if closed
    if peek.status != "SCHEDULED" or to_ms(peek.now) >= to_ms(peek.start_at):
        raise _closed_for_leave()
    drop = await lock_for_registration(conn, drop_id)
    now = await db_now_ms(conn)
    if drop.status != "SCHEDULED" or to_ms(now) >= to_ms(drop.start_at):
        raise _closed_for_leave()
    row = await repo.get(conn, drop_id, user_id, for_update=True)
    if row is not None:
        if row.entry_ledger_entry_id is not None or int(row.bids_used) > 0:
            raise ProblemError(ErrorCode.CANNOT_LEAVE_PAID, 409, "the entry fee is non-refundable once paid")
        await repo.delete(conn, drop_id, user_id)
        await _registered_event(conn, drop)
    await store(conn, user_id, key, req_hash, 204, None)
    return StoredResponse(204, None)


async def my_state(conn: AsyncConnection, user_id: uuid.UUID, drop_id: uuid.UUID) -> MyState:
    """`GET /drops/{id}/me`. A REFUNDED registration (postponed/cancelled) counts as not registered."""
    drop = await get_public(conn, drop_id)
    row = await repo.get(conn, drop_id, user_id)
    is_leader = drop.leader_user_id == user_id and drop.status != "CANCELLED"  # nobody wins a cancelled drop
    if row is None or row.status != ACTIVE:
        return MyState(False, Santim(0), 0, Santim(0), None, None, is_leader)
    used = int(row.bids_used)
    fee = next_fee(used, drop.ladder)
    entry = int(row.entry_fee_santim)
    return MyState(
        is_registered=True,
        entry_paid_santim=Santim(entry),
        bids_used=used,
        spent_santim=Santim(entry + int(row.spent_santim)),
        next_bid_number=None if fee is None else used + 1,
        next_fee_santim=fee,
        is_leader=is_leader,
    )


@dataclass(frozen=True, slots=True)
class MemberForBid:
    """The registration as the bid transaction sees it under `FOR UPDATE` (B06). A REFUNDED registration
    (postponed/cancelled drop) is not a member: `registered` is False."""

    registered: bool
    bids_used: int
    spent_santim: Santim  # bid fees paid from the balance (entry excluded)
    entry_fee_santim: Santim


async def lock_for_bid(
    conn: AsyncConnection, drop_id: uuid.UUID, user_id: uuid.UUID
) -> tuple[MemberForBid, datetime, datetime | None]:
    """`FOR UPDATE` on the registration, the second lock of a bid (drop → registration → token/wallet →
    spend_counters), **the DB clock** (ms) and **the drop's last bid time** (None before the first bid), read
    in the same statement under the caller's drop lock: the bid's one `now` comes from them (ADR-002, B15),
    without a round trip of its own. Not registered → `registered=False`."""
    row = await repo.lock_for_bid(conn, drop_id, user_id)
    if row.status != ACTIVE:  # no row (status NULL) or REFUNDED
        return MemberForBid(False, 0, Santim(0), Santim(0)), row.now, row.last_bid_at
    member = MemberForBid(
        True, int(row.bids_used), Santim(int(row.spent_santim)), Santim(int(row.entry_fee_santim))
    )
    return member, row.now, row.last_bid_at


async def record_bid(
    conn: AsyncConnection, drop_id: uuid.UUID, user_id: uuid.UUID, bid_number: int, balance_fee: Santim
) -> None:
    """After an accepted bid, in its transaction: `bids_used = bid_number`, and `spent_santim += balance_fee`
    (0 for a token bid: `registration_spent_mismatch` counts BALANCE bids only, B06 plan D4)."""
    if not await repo.record_bid(conn, drop_id, user_id, bid_number, int(balance_fee)):
        raise RuntimeError("registration changed under its own lock (caller bug)")


async def member_state(
    conn: AsyncConnection, drop_id: uuid.UUID, user_id: uuid.UUID, ladder: tuple[Santim, ...]
) -> MyState:
    """`my_state` without re-reading the drop (B06 `you` events): the caller passes the frozen ladder and
    sets `is_leader` itself."""
    row = await repo.get(conn, drop_id, user_id)
    if row is None or row.status != ACTIVE:
        return MyState(False, Santim(0), 0, Santim(0), None, None, False)
    used = int(row.bids_used)
    fee = next_fee(used, ladder)
    entry = int(row.entry_fee_santim)
    return MyState(
        is_registered=True,
        entry_paid_santim=Santim(entry),
        bids_used=used,
        spent_santim=Santim(entry + int(row.spent_santim)),
        next_bid_number=None if fee is None else used + 1,
        next_fee_santim=fee,
        is_leader=False,
    )


async def counts(conn: AsyncConnection, drop_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    """ACTIVE registrations per drop (missing → 0)."""
    found = await repo.counts(conn, drop_ids) if drop_ids else {}
    return {d: found.get(d, 0) for d in drop_ids}


async def registered_among(
    conn: AsyncConnection, user_id: uuid.UUID, drop_ids: list[uuid.UUID]
) -> set[uuid.UUID]:
    return await repo.registered_among(conn, user_id, drop_ids) if drop_ids else set()


async def admin_stats(conn: AsyncConnection, drop_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[int, int]]:
    """(ACTIVE registrations, entry + bid fees collected) per drop (missing → (0, 0))."""
    found = await repo.stats(conn, drop_ids) if drop_ids else {}
    return {d: found.get(d, (0, 0)) for d in drop_ids}


# ------------------------------------------------------------------ B07: postpone / cancel refunds
@dataclass(frozen=True, slots=True)
class RegistrationForRefund:
    """An ACTIVE registration locked for a postpone or cancel. `registered_at` is when its entry fee was
    charged to the spend limits (the join's `now`), so a refund gives the room back in that day and month."""

    user_id: uuid.UUID
    registered_at: datetime
    entry_fee_santim: Santim
    entry_ledger_entry_id: uuid.UUID | None


async def lock_for_refund(conn: AsyncConnection, drop_id: uuid.UUID) -> list[RegistrationForRefund]:
    """The drop's ACTIVE registrations `FOR UPDATE`, in user-id order (lock order drop → registration →
    wallet → spend_counters, and every refunding transaction takes users in the same order)."""
    return [
        RegistrationForRefund(
            user_id=r.user_id,
            registered_at=r.registered_at,
            entry_fee_santim=Santim(int(r.entry_fee_santim)),
            entry_ledger_entry_id=r.entry_ledger_entry_id,
        )
        for r in await repo.lock_for_refund(conn, drop_id)
    ]


async def mark_refunded(conn: AsyncConnection, drop_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """ACTIVE → REFUNDED (final). For a paid registration, book its `ENTRY_FEE_REFUND` first (0003 guard).
    `bids_used` and `spent_santim` stay as they are: they never go down."""
    if not await repo.mark_refunded(conn, drop_id, user_id):
        raise RuntimeError("registration to refund is missing or not ACTIVE (caller bug)")


async def count_active(conn: AsyncConnection, drop_id: uuid.UUID) -> int:
    """ACTIVE registrations of one drop (the funding gate counts these)."""
    return await repo.count_active(conn, drop_id)


# ------------------------------------------------------------------ B10: who to notify
async def registrant_ids(
    conn: AsyncConnection, drop_id: uuid.UUID, *, status: Literal["ACTIVE", "REFUNDED"]
) -> list[uuid.UUID]:
    """The users with a registration of this status in the drop, by id (reminders and results: ACTIVE;
    postpone and cancel notices: REFUNDED). Reads no PII."""
    return await repo.user_ids(conn, drop_id, status)

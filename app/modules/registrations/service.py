"""Join and leave (TDD §5.5), my state in a drop, registration counts (B05).

`join` owns its transactions (B20a: a busy try rolls back and is tried again, as a bid is); `leave` runs
inside the caller's `tx()`. Both handle the Idempotency-Key replay and return the response to send. Any
rejection is a `ProblemError` that rolls the transaction back, so a failed join writes nothing (no
registration row, no ledger entry, no counters, no outbox event, no stored key).

**Joining is open until the end** (ADR-019 §1, O3; B20a): SCHEDULED from `registration_opens_at` (also past
the start until the engine starts the drop), LIVE before `deadline_at`; closed while PAUSED, CANCELLED, over
(`core.schedule.join_open`). A join, one try, in TDD §5.5 order:
0. the join gate (B09l, D1 = A): `repo.try_lock_join` on (drop, user), never waited for, the first lock taken.
   Held by another join of this user to this drop, whatever its key → 503 + Retry-After at once, nothing
   charged or stored, the drop never touched (B09c review finding 1; B09l review: before `lock_key`);
0b. `lock_key` on (user, Idempotency-Key): one key on two drops (two gates) runs one after the other, and the
   second gets 422 from the replay (concurrency review M1);
1. replay a stored success for this key;
1b. (B20a) the user's registration, unlocked: ACTIVE → 200 `ALREADY_JOINED` (stored under this key), before
   any other check, as the contract orders them. A REFUNDED one goes on: its drop is over, so the checks below
   answer FLAG_OFF or JOIN_CLOSED, and the INSERT's `ON CONFLICT` (REFUNDED → `JOIN_CLOSED`, plan D14) is the
   backstop. Unlocked, so a 200 here is the answer as of that read: a leave or a refund committing meanwhile
   isn't seen (both orders are valid; a share lock here would bring share lockers back onto live drops);
1c. the unlocked pre-check (`drops.peek_registration`, the DB clock in the same statement): a paid entry while
   `PAID_BIDDING_ENABLED` is off → 409 `FLAG_OFF` (first: the ADR-009 trigger stays the backstop for a flag
   switched after this read), then (B20d) a paid entry where paid play isn't allowed (production with safer
   play off, `paid_play_allowed`) → 409 `FLAG_OFF`, then a closed window → `JOIN_CLOSED`, all without touching
   the drop lock, so a burst of joins that are sure to fail (at 0:00, while paused) never queues on the drop
   row;
1d. (B20b) the account's entry-fee tick, unlocked (`users.entry_fee_acknowledged`), still before the drop
   lock: a set tick never changes (0018's guard), so "ticked" is final; "not yet" can be stale by a concurrent
   join of the same user to another drop that ticks it, and this join then asks for it once more. Not ticked
   and no `{acknowledgeNonRefundable: true}`: sure to fail, so it is answered here, as 1c's are, without the
   drop lock (ledger-money review MINOR): `limits.assert_can_play` at the peek's clock (409 `EXCLUDED`, then
   `ON_BREAK`: they come first), then 409 `ENTRY_FEE_ACK_REQUIRED`, a free entry's too (plan D2). The answer
   is as of the peek: a drop closed or paused since gets the tick's 409, not `JOIN_CLOSED` (both write
   nothing, and the ticked retry then meets the close);
2. `drops.lock_for_registration`: **`FOR SHARE` before the start time, `FOR UPDATE` from it**
   (`core.schedule.join_exclusive`, B20a D1). A new `FOR SHARE` is granted ahead of a waiting `FOR UPDATE`, so
   share-locking live joins could keep the bids, the close and the start waiting for as long as they kept
   coming; `FOR UPDATE` requests queue in turn, and a live join decides against the deadline the close and the
   bids decide against. (B20d) The locked row's fee decides the guard: paid, where paid play isn't allowed →
   `FLAG_OFF` (the peek's fee can't let it through);
3. the decision time, read **after** the lock (ADR-002): exclusive, or a share lock that found the drop LIVE
   (it peeked before the start and the start committed meanwhile), `core.clock.bid_now` (B15: the later of the
   clock and the drop's last bid, or `started_at`) in one statement that also takes the user's row
   `FOR KEY SHARE NOWAIT` (`repo.join_clock`); else the clock;
4. `join_open` again: the one that decides. A join that lost to the closer (or to a pause) → `JOIN_CLOSED`,
   nothing charged (O31);
5. `limits.assert_can_play`: 409 `EXCLUDED`, then `ON_BREAK` + `breakUntil` (not while safer play is off,
   B20c). No lock on `user_limits` (B04 decision 4);
6. `INSERT … ON CONFLICT DO NOTHING RETURNING registered_at`; an existing row (a race with 1b) → as 1b;
6b. (B20b) not ticked: record the tick with this registration, at its `registered_at`
   (`users.acknowledge_entry_fee`: the user's row `FOR NO KEY UPDATE NOWAIT`, once per account). It rolls back
   with any later refusal (plan D3), so only a join that registers records it;
7. fee > 0: `wallet.spend(ENTRY_FEE_DEBIT, REGISTRATION, drop_id, "entry:<drop_id>")` (wallet lock, then the
   spend counters: entry fees count toward the limits, and are counted while safer play is off, B20c, when no
   limit refuses them) and link the entry. Shared: the wallet wait is a true
   50 ms (B09c, `JOIN_WALLET_WAIT_MS`), in a savepoint, then 503 + Retry-After. Exclusive (or LIVE under a
   share lock): `NOWAIT` and no savepoint, as a bid's (every refusal is raised before a write, and the try
   rolls back on any error);
8. outbox `registered` with the drop's `last_seq` and the ACTIVE count; store 201.

**A join holding the drop `FOR UPDATE` never waits for anything else.** A busy wallet or user row (B20a's
`FOR KEY SHARE`, or B20b's tick, held by the user's own login, consent, preferences or rename) rolls the
whole try back, so the drop is free during the pause, then it is tried again after 20 ms and 50 ms (the bid
path's `BID_WALLET_RETRY_PAUSES_MS`, B09c), each retry first taking a hit of the per-user join limit
(`may_retry`, B09l), then 503 + Retry-After with nothing charged or stored. A shared join's busy wallet is
that 503 at once (B09c); its INSERT may wait for the user's rename, which holds no drop a join needs (B16e).
Its tick never waits for the user's row either (NOWAIT, B20b plan D8): a busy row there is retried the same
way.

No audit row: the global audit lock would serialise every join; the ledger entry and the registration are the
record.

**Safer play** (B20c, ADR-021 §3): `join(…, safer_play=)` is the `SAFER_PLAY_ENABLED` setting, passed by
the router. Off: neither play gate (1d, 5) answers `ON_BREAK` (`EXCLUDED` still answers) and the entry fee is
counted in `spend_counters` but never `LIMIT_REACHED_*`. The default is True (everything checked), for
callers that don't pass it.

**The production guard** (B20d, ADR-021 §4): `join(…, paid_play_allowed=)` is `Settings.paid_play_allowed`,
passed by the router on each request: False (production, fail closed, with safer play off) → a paid entry
answers 409 `FLAG_OFF` at 1c and again on the locked fee (2), after the key's replay and `ALREADY_JOINED` (a
stored answer moves nothing), with nothing written; a free entry goes through. The spend site, `_pay_entry`,
refuses too (its `paid_play_allowed` has no default). It reads neither the flag row
nor its cache, so it holds whichever changed first (a flag switched on later, or a restart with the setting
off). A refusal with the paid flag on (the misconfiguration) logs `paid_play.guard_refused` (route, drop id:
nothing personal). The default is True (allowed) for the tests that call the service; every caller in `app/`
passes it (a structural test, plan D8).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.clock import bid_now, from_ms, to_ms
from app.core.fees import MAX_BIDS, gross_spend, next_fee
from app.core.hashchain import iso_ms
from app.core.money import Santim
from app.core.schedule import join_exclusive, join_open
from app.modules.drops.interface import DropForJoin, get_public, lock_for_registration, peek_registration
from app.modules.flags.interface import FlagKey, is_enabled
from app.modules.limits.interface import assert_can_play
from app.modules.registrations import repo
from app.modules.users.interface import AckRowBusyError, acknowledge_entry_fee, entry_fee_acknowledged
from app.modules.wallet.interface import LedgerType, RefType, WalletBusyError, get_balance, spend
from app.shared.db import db_now_ms, tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.idempotency import StoredResponse, lock_key, replay, store
from app.shared.logging import get_logger
from app.shared.outbox import drop_topic, enqueue

log = get_logger(__name__)

ACTIVE: Final = "ACTIVE"
# B09c (R13 = A): how long a join before the start time may wait for its wallet while it holds the drop
# `FOR SHARE` (which the engine's start and the admin commands wait for), in all: a chain of writers can't
# renew it. Then 503 + Retry-After, nothing charged or stored. From the start time on it never waits (B20a).
JOIN_WALLET_WAIT_MS: Final = 50
# B20a: a join holding the drop `FOR UPDATE` that finds the wallet or the user's row busy lets the drop go and
# tries again after these pauses (the bid path's, B09c), then 503 + Retry-After.
JOIN_RETRY_PAUSES_MS: Final = (20, 50)
BUSY: Final = "busy, retry shortly"
# B09l: the 503 of a join while another join of the same user to the same drop holds the gate
JOIN_IN_PROGRESS: Final = "another join to this drop is in progress, retry shortly"
REFUNDED: Final = "REFUNDED"
# B20b: the 409 until the account has acknowledged once (ADR-019 §2, ADR-003's amendment)
ACK_REQUIRED: Final = "acknowledge once that entry fees aren't refunded ({acknowledgeNonRefundable: true})"
# The 409 detail of a paid entry while paid bidding is off, and (B20d, ADR-021 §4) while the guard refuses it:
# the same words, as the guard isn't something the app shows (ADR-021 §1)
PAID_ENTRY_OFF: Final = "paid entry is switched off"


@dataclass(frozen=True, slots=True)
class MyState:
    is_registered: bool
    entry_paid_santim: Santim
    bids_used: int
    spent_santim: Santim
    next_bid_number: int | None
    next_fee_santim: Santim | None
    is_leader: bool
    max_bids: int  # B20a: the ladder's length (NO_BIDS_LEFT once bids_used reaches it)


@dataclass(frozen=True, slots=True)
class BidReceipt:
    """B23b: one of the caller's accepted bids (`MyBidReceipt`), the values its `BidAccepted` gave."""

    bid_id: uuid.UUID
    seq: int
    bid_number: int
    fee_santim: Santim  # the ladder fee of `bid_number` as stored (also for an old token bid)
    paid_with: Literal["BALANCE", "FREE_TOKEN"]  # FREE_TOKEN: bids before 0.13.2 only (test data)
    accepted_at: datetime


@dataclass(frozen=True, slots=True)
class MyDrop:
    """B23b: `GET /drops/{id}/me`, the state and the caller's own receipts, oldest first, read in one
    snapshot. `MyState` alone stays what `member_state` gives the WS `you` (no receipts there: plan D5)."""

    state: MyState
    bids: tuple[BidReceipt, ...]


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


def _is_open(status: str, opens_at: datetime, deadline_at: datetime | None, now: datetime) -> bool:
    return join_open(status, to_ms(opens_at), None if deadline_at is None else to_ms(deadline_at), to_ms(now))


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


RetryGate = Callable[[], Awaitable[bool]]  # B20a (as B09l's): asked before each retry; False → 503 now


class _Busy(Exception):  # noqa: N818 - control flow: an exclusive try met a busy wallet or user row
    """Raised inside the try's transaction, so it rolls back and the drop is free before the pause."""


async def join(
    engine: AsyncEngine,
    user_id: uuid.UUID,
    drop_id: uuid.UUID,
    key: str,
    req_hash: bytes,
    *,
    acknowledge: bool = False,
    may_retry: RetryGate | None,
    safer_play: bool = True,
    paid_play_allowed: bool = True,
) -> StoredResponse:
    """Join the drop: at most 3 tries, each its own transaction (module docstring). `acknowledge` (B20b):
    the join carries `{acknowledgeNonRefundable: true}`. `may_retry` (B09l's rule for bids): asked after a
    busy try, before the pause, outside any transaction; False → the busy 503 at once. It has no default, so a
    new caller can't leave the count out by accident; None retries uncounted (tests). `safer_play` (B20c): the
    setting; False checks no break or limit (module docstring). `paid_play_allowed` (B20d): False → a paid
    entry answers 409 `FLAG_OFF` (module docstring)."""
    for pause_ms in (*JOIN_RETRY_PAUSES_MS, None):
        try:
            async with tx(engine) as conn:
                return await _join_once(
                    conn,
                    user_id,
                    drop_id,
                    key,
                    req_hash,
                    acknowledge=acknowledge,
                    safer_play=safer_play,
                    paid_play_allowed=paid_play_allowed,
                )
        except _Busy:
            if pause_ms is None or (may_retry is not None and not await may_retry()):
                raise ProblemError(ErrorCode.INTERNAL, 503, BUSY, retry_after=1) from None
        await asyncio.sleep(pause_ms / 1000)
    raise RuntimeError("unreachable: the last try returns or raises")  # pragma: no cover


async def _join_once(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    drop_id: uuid.UUID,
    key: str,
    req_hash: bytes,
    *,
    acknowledge: bool,
    safer_play: bool,
    paid_play_allowed: bool,
) -> StoredResponse:
    if not await repo.try_lock_join(conn, drop_id, user_id):  # B09l: one join of a user to a drop at a time
        raise ProblemError(ErrorCode.INTERNAL, 503, JOIN_IN_PROGRESS, retry_after=1)
    await lock_key(conn, user_id, key)  # one key on two drops: one after the other (before any row lock)
    stored = await replay(conn, user_id, key, req_hash)
    if stored is not None:
        return stored
    existing = await repo.get(conn, drop_id, user_id)  # B20a: ALREADY_JOINED answers before every check
    if existing is not None and existing.status == ACTIVE:  # REFUNDED: the checks below (its drop is over)
        return await _already_joined(conn, user_id, drop_id, existing, key, req_hash)
    peek = await peek_registration(conn, drop_id)  # no lock
    if peek.entry_fee_santim > 0 and not await is_enabled(conn, FlagKey.PAID_BIDDING_ENABLED):
        raise ProblemError(ErrorCode.FLAG_OFF, 409, PAID_ENTRY_OFF)
    if peek.entry_fee_santim > 0 and not paid_play_allowed:  # B20d: production with safer play off
        raise _guard_refused(drop_id)
    if not _is_open(peek.status, peek.registration_opens_at, peek.deadline_at, peek.now):
        raise _closed(peek.status, peek.registration_opens_at, peek.now)
    ticked = await entry_fee_acknowledged(conn, user_id)  # B20b: unlocked, before the drop lock (1d)
    if not ticked and not acknowledge:  # sure to fail: never queues on the drop row (1d)
        # EXCLUDED / ON_BREAK come first (ADR-019 §2); ON_BREAK only while safer play is on (B20c)
        await assert_can_play(conn, user_id, peek.now, safer_play=safer_play)
        raise ProblemError(ErrorCode.ENTRY_FEE_ACK_REQUIRED, 409, ACK_REQUIRED)
    exclusive = join_exclusive(peek.status, to_ms(peek.start_at), to_ms(peek.now))
    drop = await lock_for_registration(conn, drop_id, exclusive=exclusive)
    if drop.entry_fee_santim > 0 and not paid_play_allowed:  # B20d: the locked fee decides
        raise _guard_refused(drop_id)
    # A join that peeked before the start time and got its share lock after the start committed holds a LIVE
    # drop: it follows the live rules too (never wait while it holds it), its share lock still conflicting
    # with every bid's and the close's `FOR UPDATE` (concurrency-clock review MINOR 1)
    live = exclusive or drop.status == "LIVE"
    now = await _decision_time(conn, drop, user_id, live=live)
    if not _is_open(drop.status, drop.registration_opens_at, drop.deadline_at, now):  # this one decides
        raise _closed(drop.status, drop.registration_opens_at, now)
    await assert_can_play(conn, user_id, now, safer_play=safer_play)

    registered_at = await repo.insert(conn, drop_id, user_id, now)
    if registered_at is None:  # defensive: 1b found none, and the gate keeps this user's other joins out
        row = await repo.get(conn, drop_id, user_id)
        if row is None:  # the conflicting row was left (deleted) between the INSERT and this read
            raise ProblemError(ErrorCode.INTERNAL, 503, BUSY, retry_after=1)
        return await _already_joined(conn, user_id, drop_id, row, key, req_hash)
    if not ticked:  # B20b (6b): with the registration, at its time; rolled back by any later refusal
        await _record_tick(conn, user_id, registered_at)

    fee = drop.entry_fee_santim
    if fee > 0:
        balance = await _pay_entry(
            conn,
            user_id,
            drop_id,
            fee,
            now,
            live=live,
            safer_play=safer_play,
            paid_play_allowed=paid_play_allowed,
        )
    else:
        balance = int(await get_balance(conn, user_id))
    await _registered_event(conn, drop)
    body = _join_result(drop_id, fee, balance, registered_at)
    await store(conn, user_id, key, req_hash, 201, body)
    return StoredResponse(201, body)


def _guard_refused(drop_id: uuid.UUID) -> ProblemError:
    """B20d: the guard's 409 and its line for ops (route and drop id only). At the peek the paid flag's own
    refusal comes first, so there the line means the flag is on while safer play is off: the
    misconfiguration."""
    log.warning("paid_play.guard_refused", route="join", drop_id=str(drop_id))
    return ProblemError(ErrorCode.FLAG_OFF, 409, PAID_ENTRY_OFF)


async def _record_tick(conn: AsyncConnection, user_id: uuid.UUID, at: datetime) -> None:
    """B20b: the account's one-time tick. Never waits for the user's row (the try holds the drop): a busy row
    is `_Busy`, so the try rolls back and is tried again (plan D8). A tick set meanwhile by a join of the same
    user to another drop is kept as it is (the first time wins)."""
    try:
        await acknowledge_entry_fee(conn, user_id, at)
    except AckRowBusyError:
        raise _Busy from None


async def _decision_time(
    conn: AsyncConnection, drop: DropForJoin, user_id: uuid.UUID, *, live: bool
) -> datetime:
    """The join's `now`, read after the drop lock (ADR-002). Exclusive: on the drop's time floor (B15, B21f:
    never earlier than its last bid, pause or resume, or its start; read with the drop lock), with the user's
    row `FOR KEY SHARE NOWAIT`. Since a deadline is always later than the floor, the floor never changes the
    decision, only keeps `registered_at` in step with the drop's time. A join sets no floor (it is not on the
    bid chain)."""
    if not live:
        return await db_now_ms(conn)
    try:
        clock = await repo.join_clock(conn, user_id)
    except repo.UserRowBusyError:
        raise _Busy from None
    floor = drop.floor_at
    now_ms, behind_ms = bid_now(to_ms(clock), None if floor is None else to_ms(floor))
    if behind_ms:  # as `bids.clock_behind` (B15): a clock step stays visible
        log.warning("registrations.clock_behind", drop_id=str(drop.id), behind_ms=behind_ms)
    return from_ms(now_ms)


async def _pay_entry(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    drop_id: uuid.UUID,
    fee: Santim,
    now: datetime,
    *,
    live: bool,
    safer_play: bool,
    paid_play_allowed: bool,
) -> int:
    """Book the entry fee and link it; the balance after. Live (the drop held from its start time on):
    `NOWAIT`, no savepoint (a bid's options); a busy wallet is `_Busy`. Before: B09c's true 50 ms wait in a
    savepoint, then the 503. `safer_play` False (B20c): counted, never `LIMIT_REACHED_*`. `paid_play_allowed`
    (B20d) has no default: the spend site refuses too, so a caller that skipped the join's checks can't pay
    (B20d security review MAJOR 1)."""
    if not paid_play_allowed:
        raise _guard_refused(drop_id)
    try:
        paid = await spend(
            conn,
            user_id,
            fee,
            LedgerType.ENTRY_FEE_DEBIT,
            RefType.REGISTRATION,
            drop_id,
            entry_key(drop_id),
            now,
            savepoint=not live,  # live: the try rolls back on any error, as a bid's
            wallet_wait_ms=0 if live else JOIN_WALLET_WAIT_MS,
            safer_play=safer_play,
        )
    except WalletBusyError:
        if live:
            raise _Busy from None
        raise
    if paid.entry.replayed:  # a paid registration can't be deleted, so this means corrupted data
        raise RuntimeError("entry fee already booked for a registration that no longer exists")
    await repo.set_entry(conn, drop_id, user_id, fee, paid.entry.id)
    return int(paid.entry.balance_after_santim)


async def _already_joined(
    conn: AsyncConnection, user_id: uuid.UUID, drop_id: uuid.UUID, row: Any, key: str, req_hash: bytes
) -> StoredResponse:
    if row.status == REFUNDED:  # plan D14: a refunded registration (postponed/cancelled) never comes back
        raise ProblemError(ErrorCode.JOIN_CLOSED, 409, "registration for this drop is closed")
    body = _join_result(
        drop_id, int(row.entry_fee_santim), int(await get_balance(conn, user_id)), row.registered_at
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
        return MyState(False, Santim(0), 0, Santim(0), None, None, is_leader, len(drop.ladder))
    used = int(row.bids_used)
    fee = next_fee(used, drop.ladder)
    entry = int(row.entry_fee_santim)
    return MyState(
        is_registered=True,
        entry_paid_santim=Santim(entry),
        bids_used=used,
        spent_santim=gross_spend(entry, int(row.spent_santim)),
        next_bid_number=None if fee is None else used + 1,
        next_fee_santim=fee,
        is_leader=is_leader,
        max_bids=len(drop.ladder),
    )


async def my_drop(conn: AsyncConnection, user_id: uuid.UUID, drop_id: uuid.UUID) -> MyDrop:
    """`GET /drops/{id}/me` (B23b): `my_state` and the caller's receipts, both on `conn`, which must be one
    snapshot (the router's `snapshot()`, REPEATABLE READ): a bid writes its row in `bids` and the
    registration's `bids_used` / `spent_santim` in one transaction, so one snapshot sees both or neither, and
    the receipts are `bids_used` long. Empty without an ACTIVE registration (a REFUNDED one counts as none, as
    for every other field: plan D1) or before the first bid, without a query. `user_id` is the session's: the
    caller's own bids only."""
    state = await my_state(conn, user_id, drop_id)  # an unknown or DRAFT drop is 404 here, before any read
    if state.bids_used == 0:  # also every not-registered state (zeros)
        return MyDrop(state, ())
    rows = await repo.my_bids(conn, drop_id, user_id, MAX_BIDS)
    receipts = tuple(
        BidReceipt(
            bid_id=r.id,
            seq=int(r.seq),
            bid_number=int(r.bid_number),
            fee_santim=Santim(int(r.fee_santim)),
            paid_with=r.paid_with,
            accepted_at=r.accepted_at,
        )
        for r in rows
    )
    return MyDrop(state, receipts)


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
) -> tuple[MemberForBid, datetime]:
    """`FOR UPDATE` on the registration, the second lock of a bid (drop → registration → token/wallet →
    spend_counters), and **the DB clock** (ms), read in the same statement under the caller's drop lock: the
    bid's one `now` comes from it and the drop's time floor (ADR-002, B15, B21f), without a round trip of its
    own. Not registered → `registered=False`."""
    row = await repo.lock_for_bid(conn, drop_id, user_id)
    now: datetime = row.now
    if row.status != ACTIVE:  # no row (status NULL) or REFUNDED
        return MemberForBid(False, 0, Santim(0), Santim(0)), now
    member = MemberForBid(
        True, int(row.bids_used), Santim(int(row.spent_santim)), Santim(int(row.entry_fee_santim))
    )
    return member, now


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
        return MyState(False, Santim(0), 0, Santim(0), None, None, False, len(ladder))
    used = int(row.bids_used)
    fee = next_fee(used, ladder)
    entry = int(row.entry_fee_santim)
    return MyState(
        is_registered=True,
        entry_paid_santim=Santim(entry),
        bids_used=used,
        spent_santim=gross_spend(entry, int(row.spent_santim)),
        next_bid_number=None if fee is None else used + 1,
        next_fee_santim=fee,
        is_leader=False,
        max_bids=len(ladder),
    )


async def counts(conn: AsyncConnection, drop_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    """ACTIVE registrations per drop (missing → 0)."""
    found = await repo.counts(conn, drop_ids) if drop_ids else {}
    return {d: found.get(d, 0) for d in drop_ids}


async def detail_counts(conn: AsyncConnection, drop_id: uuid.UUID, now: datetime) -> tuple[int, int]:
    """B36: the drop detail's `(registeredCount, joinedLastHour)` from one statement: the drop's ACTIVE
    registrations, and those whose `registered_at` is in the 60 minutes up to `now` (the read's database
    clock, `db_now_ms`, read first). `joinedLastHour` is a bare count: no joiner is named."""
    return await repo.detail_counts(conn, drop_id, now)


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

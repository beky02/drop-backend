"""`POST /drops/{dropId}/bids`: the hot path of TDD §5.2 (B06). README has the full story; in short:

**Pre-checks, no transaction and no lock** (the router has already authenticated, consent-gated and rate
limited the request):
1. the 5 s flag cache: `PAID_BIDDING_ENABLED`, or `FREE_TOKENS_ENABLED` for `useFreeToken: true` → `FLAG_OFF`;
2. the per-process final-status cache: a drop this process saw CLOSED (or later) → `NOT_LIVE` (plan D9);
3. the bidder's handle and phone mask (`users.bid_identity`; handles never change) and the usable token
   count for the bidder's `you`, so neither read sits in the locked transaction.

**The locked transaction** (READ COMMITTED, `lock_timeout` 2 s), TDD §5.2 order:
0. the stored answer for this Idempotency-Key, if any (and the DB clock as `received_at`);
1. `drops.lock_for_bid` (`FOR UPDATE`; 404 for a missing/DRAFT drop);
2. `registrations.lock_for_bid` (`FOR UPDATE`) and, in the same statement, the DB clock and the drop's last
   bid time: `now` = `core.clock.bid_now`, the later of the clock and that time (`started_at` before the
   first bid; B15), once, under the drop lock, for every check, `accepted_at` and the new deadline (ADR-002).
   A clock that stepped back leaves the drop's time standing still: the timings and one log line, after the
   transaction, say by how many ms;
3. `core.bidding.check_drop`: NOT_LIVE → TOO_LATE (+ `lateByMs`) → ALREADY_LEADING;
4. `core.bidding.check_member`: NOT_REGISTERED → NO_BIDS_LEFT → FEE_CHANGED; the fee is the frozen ladder's;
5. `limits.read_for_bid` (one unlocked read of `user_limits`, B04 decision 4; under the drop lock, as the spec
   asks), then the play gate at `now`: EXCLUDED → ON_BREAK;
6. a token bid: `FREE_TOKENS_ENABLED` (uncached) then `free_tokens.use_one` (`SKIP LOCKED`); none usable →
   the balance, which needs `PAID_BIDDING_ENABLED` (uncached; else FLAG_OFF, never INSUFFICIENT_FUNDS);
7. the balance: `wallet.spend(BID_DEBIT, BID, bid_id, "bid:<bid_id>")` with those limits, no savepoint
   (this transaction rolls back on any error), no replay lookup (a fresh key) and no wait for the wallet
   (`NOWAIT`, B09c: a miss rolls back, freeing the drop, and the bid tries again after a pause, twice, then
   503 + Retry-After with nothing recorded; B09l: each retry first takes a hit of the per-user bid limit,
   `may_retry`, and if refused answers that 503 at once): wallet lock, ledger row,
   wallet, then the spend counters in one statement (INSUFFICIENT_FUNDS + `shortfallSantim`, LIMIT_REACHED_*;
   SQLSTATE DRF01 → FLAG_OFF);
8. `core.clock.new_deadline`, `core.hashchain.hn`; the registration and drop projections; the bid, its outbox
   `bid` event and its ACCEPTED attempt in one statement; COMMIT. Ten round trips while the drop is held.

No network call, no logging and no audit row inside it. **A rejection** rolls the whole transaction back
(nothing is charged), then a separate small transaction records the REJECTED attempt with its 409 body.
**A key's first decision is final** (plan D1): a retry returns the stored 201 or 409; the same key for another
request → 422. Concurrent same-key requests need no lock of their own: `UNIQUE (user_id, idempotency_key)`
decides, and the loser returns the winner's stored answer.

**The private `you` events** (plan D7): the bidder's is built from what the transaction knows and committed in
the bid's statement; the previous leader's in one small transaction after the response is sent (a failure
there is logged and never fails the bid). The timings go to `metrics` after the transaction.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.audit_hash import JsonValue
from app.core.bidding import BidSlot, check_drop, check_member, late_by_ms
from app.core.clock import bid_now, elapsed_since_start_ms, from_ms, new_deadline, phase_index, to_ms
from app.core.hashchain import h0, hn, iso_ms
from app.core.money import Santim
from app.modules.bids import metrics, repo
from app.modules.bids.status_cache import FINAL_SEEN
from app.modules.bids.you import bidder_you, you_payload
from app.modules.drops.interface import DropForBid, lock_for_bid, peek_registration
from app.modules.drops.interface import record_bid as record_drop_bid
from app.modules.flags.interface import FlagKey, is_enabled, is_enabled_cached
from app.modules.free_tokens.interface import count_usable_now, use_one
from app.modules.limits.interface import BidLimits, read_for_bid, spent_now
from app.modules.registrations.interface import MemberForBid
from app.modules.registrations.interface import lock_for_bid as lock_member
from app.modules.registrations.interface import record_bid as record_member_bid
from app.modules.users.interface import BidIdentity, bid_identity
from app.modules.wallet.interface import LedgerType, RefType, WalletBusyError, get_balance, spend
from app.shared.db import FLAG_OFF_SQLSTATE, constraint_of, db_now_ms, sqlstate_of, tx
from app.shared.errors import ErrorCode, ProblemError, safe_error_fields
from app.shared.idempotency import StoredResponse
from app.shared.ids import uuid7
from app.shared.logging import get_logger
from app.shared.outbox import checked, drop_topic, enqueue, user_topic

log = get_logger(__name__)

# B09c (R13 = A): a bid never waits for its bidder's wallet while it holds the drop (`NOWAIT`). On a miss it
# lets the drop go, pauses and tries again, once per pause; then 503 + Retry-After, nothing recorded, so the
# same key is judged again. Only that bidder waits: about 70 ms, the drop's other bids at most one attempt.
BID_WALLET_RETRY_PAUSES_MS: Final = (20, 50)
# B09l (finding 3): every try takes the drop, so the router counts each retry against the per-user bid limit
# (`may_retry`). Refused → the busy 503 at once, and that try's timing carries this reason.
RETRY_LIMITED: Final = "RETRY_LIMITED"

_DETAIL: Final[dict[ErrorCode, str]] = {
    ErrorCode.NOT_LIVE: "the drop is not live",
    ErrorCode.TOO_LATE: "the clock had already run out",
    ErrorCode.ALREADY_LEADING: "you are already the leader",
    ErrorCode.NOT_REGISTERED: "join the drop to bid",
    ErrorCode.NO_BIDS_LEFT: "you have used all your bids",
    ErrorCode.FEE_CHANGED: "the next bid number changed: refresh the fee",
    ErrorCode.FLAG_OFF: "bidding is switched off",
}
SECONDS_TO_MS: Final = 1000.0


@dataclass(frozen=True, slots=True)
class BidCommand:
    user_id: uuid.UUID
    drop_id: uuid.UUID
    key: str  # the Idempotency-Key, lower-case
    expected_bid_number: int
    use_free_token: bool
    request_hash: bytes


class _Rejected(Exception):  # noqa: N818 - control flow inside this module, never raised out of it
    def __init__(self, problem: ProblemError) -> None:
        super().__init__(problem.code.value)
        self.problem = problem


class _Replayed(Exception):  # noqa: N818 - control flow: leave the (read-only) transaction with the answer
    def __init__(self, response: StoredResponse) -> None:
        super().__init__("replay")
        self.response = response


Defer = Callable[[Callable[[], Awaitable[None]]], None]
RetryGate = Callable[[], Awaitable[bool]]  # B09l: asked before each retry of a busy bid; False → 503 now


def _problem(code: ErrorCode, **extra: Any) -> ProblemError:
    return ProblemError(code, 409, _DETAIL.get(code), **extra)


def _replay(stored: repo.StoredAttempt, cmd: BidCommand) -> StoredResponse:
    if stored.request_hash != cmd.request_hash:
        raise ProblemError(
            ErrorCode.VALIDATION, 422, "Idempotency-Key was already used for a different request"
        )
    return StoredResponse(stored.status_code, stored.body)


def _ms(seconds: float) -> float:
    return seconds * SECONDS_TO_MS


# ---------------------------------------------------------------- rejections (their own small transaction)
async def _record_rejection(
    engine: AsyncEngine,
    cmd: BidCommand,
    problem: ProblemError,
    *,
    received_at: datetime | None,
    decided_at: datetime | None,
) -> StoredResponse:
    body = problem.body()
    async with tx(engine) as conn:
        recorded = await repo.insert_rejected(
            conn,
            attempt_id=uuid7(),
            drop_id=cmd.drop_id,
            user_id=cmd.user_id,
            key=cmd.key,
            expected_bid_number=cmd.expected_bid_number,
            reason=problem.code.value,
            received_at=received_at,
            decided_at=decided_at,
            use_free_token=cmd.use_free_token,
            request_hash=cmd.request_hash,
            status_code=problem.status,
            body=body,
        )
        if not recorded:  # a same-key request was decided first: its answer is this key's answer
            stored = await repo.get(conn, cmd.user_id, cmd.key)
            if stored is None:  # pragma: no cover - the conflicting row is committed and append-only
                raise RuntimeError("bid attempt vanished")
            return _replay(stored, cmd)
    return StoredResponse(problem.status, body)


async def _replay_committed(engine: AsyncEngine, cmd: BidCommand) -> StoredResponse:
    async with engine.connect() as conn:
        stored = await repo.get(conn, cmd.user_id, cmd.key)
    if stored is None:  # pragma: no cover - only called after a unique violation on this key
        raise RuntimeError("bid attempt vanished")
    return _replay(stored, cmd)


# ---------------------------------------------------------------- the accepted bid
@dataclass(frozen=True, slots=True)
class _Accepted:
    body: dict[str, Any]
    drop: DropForBid
    seq: int
    previous_leader: uuid.UUID | None


def accepted_body(
    *,
    bid_id: uuid.UUID,
    seq: int,
    slot: BidSlot,
    paid_with: str,
    accepted_at: str,
    deadline_at: str,
    balance_after: int,
) -> dict[str, Any]:
    """`BidAccepted` (contract 0.4.0), stored with the attempt and returned on every replay."""
    return {
        "bidId": str(bid_id),
        "seq": seq,
        "bidNumber": slot.bid_number,
        "feeSantim": int(slot.fee_santim),
        "paidWith": paid_with,
        "acceptedAt": accepted_at,
        "deadlineAt": deadline_at,
        "balanceAfterSantim": int(balance_after),
    }


def _genesis(drop: DropForBid) -> bytes:
    """The chain's `hash_0` (TDD §8.1): set by the start (B07), else computed here from the frozen terms."""
    if drop.genesis_hash is not None:
        return drop.genesis_hash
    return bytes.fromhex(h0(str(drop.id), iso_ms(drop.start_at), drop.ladder, drop.phases))


async def _accept(
    conn: AsyncConnection,
    cmd: BidCommand,
    identity: BidIdentity,
    limits: BidLimits,
    tokens_before: int,
    member: MemberForBid,
    drop: DropForBid,
    slot: BidSlot,
    now: datetime,
    received_at: datetime,
) -> _Accepted:
    bid_id = uuid7()
    token_id: uuid.UUID | None = None
    if cmd.use_free_token:
        if not await is_enabled(conn, FlagKey.FREE_TOKENS_ENABLED):  # uncached: never charge money instead
            raise _Rejected(_problem(ErrorCode.FLAG_OFF))
        token_id = await use_one(conn, cmd.user_id, bid_id, now)
        if token_id is None and not await is_enabled(conn, FlagKey.PAID_BIDDING_ENABLED):
            raise _Rejected(_problem(ErrorCode.FLAG_OFF))  # the balance fallback needs paid bidding
    ledger_id: uuid.UUID | None = None
    balance_fee = Santim(0)
    if token_id is None:
        paid = await spend(
            conn,
            cmd.user_id,
            slot.fee_santim,
            LedgerType.BID_DEBIT,
            RefType.BID,
            bid_id,
            f"bid:{bid_id}",
            now,
            limits=limits.effective(now),  # settled at `now`: a matured raise counts
            savepoint=False,  # any error rolls this whole transaction back
            fresh_key=True,  # bid_id is a uuid7 made just above
            # the drop is held: never wait for the bidder's own wallet (B09c); a miss is WalletBusyError
            wallet_wait_ms=0,
        )
        if paid.entry.replayed:  # pragma: no cover - bid ids are fresh uuid7s
            raise RuntimeError("bid ledger key already booked")
        if paid.limits is None:  # pragma: no cover - only a replay has no snapshot, and the key is fresh
            raise RuntimeError("spend returned no limits snapshot")
        ledger_id, balance_fee, balance_after = (
            paid.entry.id,
            slot.fee_santim,
            int(paid.entry.balance_after_santim),
        )
        snap = paid.limits
        today, month = snap.today_spent_santim, snap.month_spent_santim
    else:  # a token moves no money: balance and spend counters as they are
        balance_after = int(await get_balance(conn, cmd.user_id))
        today, month = await spent_now(conn, cmd.user_id, now)
    effective = limits.effective(now)

    if drop.started_at is None or drop.deadline_at is None:  # pragma: no cover - check_drop refused it
        raise RuntimeError("a LIVE drop without started_at/deadline_at")
    now_ms, started_ms = to_ms(now), to_ms(drop.started_at)
    reset_s, deadline_ms = new_deadline(
        started_ms, drop.paused_total_ms, to_ms(drop.deadline_at), now_ms, drop.phases, drop.max_duration_s
    )
    phase = phase_index(elapsed_since_start_ms(started_ms, drop.paused_total_ms, now_ms), drop.phases)
    genesis = _genesis(drop)
    prev = drop.last_bid_hash or genesis
    seq = drop.last_seq + 1
    at_iso, deadline = iso_ms(now), from_ms(deadline_ms)
    digest = bytes.fromhex(hn(prev.hex(), str(drop.id), seq, identity.handle, slot.bid_number, at_iso))
    paid_with = "BALANCE" if token_id is None else "FREE_TOKEN"
    body = accepted_body(
        bid_id=bid_id,
        seq=seq,
        slot=slot,
        paid_with=paid_with,
        accepted_at=at_iso,
        deadline_at=iso_ms(deadline),
        balance_after=balance_after,
    )

    await record_member_bid(conn, drop.id, cmd.user_id, slot.bid_number, balance_fee)
    await record_drop_bid(
        conn, drop, seq=seq, leader=cmd.user_id, deadline=deadline, last_hash=digest, genesis=genesis
    )
    event: dict[str, JsonValue] = {
        "type": "bid",
        "dropId": str(drop.id),
        "seq": seq,
        "bid": {"seq": seq, "handle": identity.handle, "phoneMask": identity.phone_mask, "at": at_iso},
        "deadlineAt": iso_ms(deadline),
        "leaderHandle": identity.handle,
        "bidCount": seq,
        "phaseIndex": phase,
        "resetS": reset_s,
    }
    you = bidder_you(
        drop_id=drop.id,
        seq=seq,
        ladder=drop.ladder,
        entry_fee_santim=member.entry_fee_santim,
        bids_used=slot.bid_number,
        bid_fees_santim=Santim(member.spent_santim + balance_fee),
        balance_santim=balance_after,
        free_tokens=tokens_before - (0 if token_id is None else 1),
        today_spent_santim=today,
        daily_limit_santim=effective.daily_limit_santim,
        month_spent_santim=month,
        monthly_limit_santim=effective.monthly_limit_santim,
    )
    topic, mine = drop_topic(drop.id), user_topic(cmd.user_id)
    await repo.insert_accepted(
        conn,
        attempt_id=uuid7(),
        bid_id=bid_id,
        drop_id=drop.id,
        user_id=cmd.user_id,
        key=cmd.key,
        seq=seq,
        handle=identity.handle,
        bid_number=slot.bid_number,
        fee=int(slot.fee_santim),
        paid_with=paid_with,
        ledger_entry_id=ledger_id,
        free_token_id=token_id,
        accepted_at=now,
        deadline_after=deadline,
        prev_hash=prev,
        hash_=digest,
        received_at=received_at,
        use_free_token=cmd.use_free_token,
        request_hash=cmd.request_hash,
        body=body,
        event_topic=topic,
        event_json=checked(topic, event),
        you_topic=mine,
        you_json=checked(mine, you),
    )
    return _Accepted(body, drop, seq, drop.leader_user_id)


async def _previous_leader_you(engine: AsyncEngine, cmd: BidCommand, accepted: _Accepted) -> None:
    """Plan D7: the outbid user's `you` (the bidder's committed with the bid), after the commit in one small
    transaction. Losing it is harmless (the public `bid` event names the new leader, and a snapshot is exact),
    so a failure is logged and never fails the bid."""
    previous = accepted.previous_leader
    if previous is None or previous == cmd.user_id:
        return
    try:
        async with tx(engine) as conn:
            payload = await you_payload(
                conn,
                drop_id=accepted.drop.id,
                user_id=previous,
                ladder=accepted.drop.ladder,
                leader_user_id=cmd.user_id,
                seq=accepted.seq,
                now=await db_now_ms(conn),
            )
            await enqueue(conn, user_topic(previous), payload)
    except Exception as exc:
        log.warning("bids.you_event_failed", drop_id=str(cmd.drop_id), **safe_error_fields(exc))


# ---------------------------------------------------------------- the request
async def place_bid(
    engine: AsyncEngine, cmd: BidCommand, *, defer: Defer | None = None, may_retry: RetryGate | None
) -> StoredResponse:
    """Decide one bid. Returns the response to send (status + body), stored or fresh.

    `defer`: how to run the after-commit work (the previous leader's `you`) once the response is on its way
    (the router passes Starlette's background tasks, so the 201 isn't held up). Without it, it runs here.

    `may_retry` (B09l): asked after a busy try, before the pause, when tries are left; it runs outside any
    transaction. False → the busy 503 at once (`RETRY_LIMITED`). The router counts each retry against the
    per-user bid limit, so a busy wallet's tries take a drop no more often than that limit allows. It has no
    default, so a new caller can't leave the count out by accident (B09l review): None retries uncounted, as
    B09c did, for tests that call the service directly."""
    # pre-checks: no transaction, no lock
    flag = FlagKey.FREE_TOKENS_ENABLED if cmd.use_free_token else FlagKey.PAID_BIDDING_ENABLED
    if not await is_enabled_cached(engine, flag):  # first, as the contract orders FLAG_OFF
        async with engine.connect() as conn:  # a missing/DRAFT drop: 404, never recorded (security review M2)
            await peek_registration(conn, cmd.drop_id)
        return await _record_rejection(
            engine, cmd, _problem(ErrorCode.FLAG_OFF), received_at=None, decided_at=None
        )
    if FINAL_SEEN.get(cmd.drop_id) is not None:
        return await _record_rejection(
            engine, cmd, _problem(ErrorCode.NOT_LIVE), received_at=None, decided_at=None
        )
    async with engine.connect() as conn:
        identity = await bid_identity(conn, cmd.user_id)
        tokens_before = await count_usable_now(conn, cmd.user_id)  # for the bidder's `you` only

    received_at: datetime | None = None  # the first attempt's: when the request arrived
    now: datetime | None = None
    t_locked: float | None = None
    t_start = t_request = time.perf_counter()  # this try's start; the request's first try's (B09l)
    lock_wait: float | None = None
    behind_ms = 0  # B15: how far the DB clock was behind the drop's last bid
    try_number = 0

    def timings(outcome: str, reason: str | None, t_end: float | None = None) -> None:
        """After the transaction (never inside it): the timings, and a log line if the clock was behind.
        `t_end`: when the try ended, if something ran since (the retry gate)."""
        if t_end is None:
            t_end = time.perf_counter()
        metrics.emit(
            metrics.BidTimings(
                outcome=outcome,
                reason=reason,
                tx_ms=_ms(t_end - t_start),
                lock_wait_ms=None if lock_wait is None else _ms(lock_wait),
                hold_ms=None if t_locked is None else _ms(t_end - t_locked),
                clock_behind_ms=behind_ms,
                request_ms=_ms(t_end - t_request),
                try_number=try_number,
            )
        )
        if behind_ms:
            log.warning("bids.clock_behind", drop_id=str(cmd.drop_id), behind_ms=behind_ms, outcome=outcome)

    async def attempt() -> _Accepted:
        nonlocal received_at, now, t_locked, lock_wait, behind_ms
        async with tx(engine) as conn:
            found_at, stored = await repo.find(conn, cmd.user_id, cmd.key)
            received_at = received_at or found_at
            if stored is not None:
                raise _Replayed(_replay(stored, cmd))  # out of the transaction first, then the timings
            t_lock = time.perf_counter()
            drop = await lock_for_bid(conn, cmd.drop_id)
            t_locked = time.perf_counter()
            lock_wait = t_locked - t_lock
            # `now`: read with the registration lock, under the drop lock (ADR-002), never earlier than the
            # drop's last bid, or its start before the first bid (B15, D1 = A)
            member, clock_at, last_bid_at = await lock_member(conn, drop.id, cmd.user_id)
            floor = last_bid_at or drop.started_at
            now_ms, behind_ms = bid_now(to_ms(clock_at), None if floor is None else to_ms(floor))
            now = from_ms(now_ms)
            limits = await read_for_bid(conn, cmd.user_id)  # unlocked (B04 decision 4), under the drop lock
            deadline_ms = None if drop.deadline_at is None else to_ms(drop.deadline_at)
            verdict = check_drop(
                drop.status, now_ms, deadline_ms, leader_is_me=drop.leader_user_id == cmd.user_id
            )
            if verdict == "NOT_LIVE":
                FINAL_SEEN.remember(drop.id, drop.status)
            if verdict == "TOO_LATE" and deadline_ms is not None:
                raise _Rejected(_problem(ErrorCode.TOO_LATE, lateByMs=late_by_ms(now_ms, deadline_ms)))
            if verdict != "OK":
                raise _Rejected(_problem(ErrorCode(verdict)))
            slot = check_member(member.registered, member.bids_used, drop.ladder, cmd.expected_bid_number)
            if not isinstance(slot, BidSlot):
                raise _Rejected(_problem(ErrorCode(slot)))
            limits.check_play(now)  # 409 EXCLUDED / ON_BREAK
            return await _accept(
                conn, cmd, identity, limits, tokens_before, member, drop, slot, now, received_at
            )

    # B09c (R13 = A): the bidder's busy wallet lets the drop go (the transaction rolled back), then the bid
    # tries again after a pause, holding nothing. After the last miss: 503 + Retry-After, nothing recorded.
    # B09l: before each retry, `may_retry` (the per-user bid limit); refused → that 503 at once.
    for pause_ms in (*BID_WALLET_RETRY_PAUSES_MS, None):
        try_number += 1
        now, t_locked, lock_wait, behind_ms, t_start = None, None, None, 0, time.perf_counter()
        try:
            accepted = await attempt()
            break
        except WalletBusyError:
            if pause_ms is None:
                timings("BUSY", None)
                raise
            t_missed = time.perf_counter()
            if may_retry is not None and not await may_retry():
                timings("BUSY", RETRY_LIMITED, t_missed)
                raise
            timings("BUSY", None, t_missed)
        except _Replayed as replayed:
            timings("REPLAY", None)
            return replayed.response
        except _Rejected as rejected:
            timings("REJECTED", rejected.problem.code.value)
            return await _record_rejection(
                engine, cmd, rejected.problem, received_at=received_at, decided_at=now
            )
        except ProblemError as err:
            if err.status != 409:  # 404 (no such drop), 422 (key reused): not a bid decision, never recorded
                raise
            timings("REJECTED", err.code.value)
            return await _record_rejection(engine, cmd, err, received_at=received_at, decided_at=now)
        except DBAPIError as exc:
            if sqlstate_of(exc) == FLAG_OFF_SQLSTATE:  # a flag went OFF after the pre-check (ADR-009 trigger)
                timings("REJECTED", ErrorCode.FLAG_OFF.value)
                return await _record_rejection(
                    engine, cmd, _problem(ErrorCode.FLAG_OFF), received_at=received_at, decided_at=now
                )
            if constraint_of(exc) == repo.ATTEMPT_KEY_CONSTRAINT:  # a same-key request was decided first
                timings("REPLAY", None)
                return await _replay_committed(engine, cmd)
            raise
        await asyncio.sleep(pause_ms / SECONDS_TO_MS)
    timings("ACCEPTED", None)

    async def followup() -> None:
        await _previous_leader_you(engine, cmd, accepted)

    if defer is None:
        await followup()
    else:
        defer(followup)
    return StoredResponse(201, accepted.body)

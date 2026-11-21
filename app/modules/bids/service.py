"""`POST /drops/{dropId}/bids`: the hot path of TDD §5.2 (B06). README has the full story; in short:

**Pre-checks, no transaction and no lock** (the router has already authenticated, consent-gated and rate
limited the request):
1. the per-process final-status cache: a drop this process saw CLOSED (or later) → `NOT_LIVE` (plan D9);
2. the 5 s flag cache: `PAID_BIDDING_ENABLED`, or `FREE_TOKENS_ENABLED` for `useFreeToken: true` → `FLAG_OFF`;
3. the bidder's handle and phone mask (`users.bid_identity`): handles never change, so this read stays out of
   the locked transaction.

**The locked transaction** (READ COMMITTED, `lock_timeout` 2 s), TDD §5.2 order:
0. the stored answer for this Idempotency-Key, if any (and the DB clock as `received_at`);
1. `drops.lock_for_bid` (`FOR UPDATE`; 404 for a missing/DRAFT drop), then `now` = the DB clock, once, for
   every check, `accepted_at` and the new deadline (ADR-002);
2. `core.bidding.check_drop`: NOT_LIVE → TOO_LATE (+ `lateByMs`) → ALREADY_LEADING;
3. `registrations.lock_for_bid` (`FOR UPDATE`); `core.bidding.check_member`: NOT_REGISTERED → NO_BIDS_LEFT →
   FEE_CHANGED; the fee is the frozen ladder's;
4. `limits.assert_can_play`: EXCLUDED → ON_BREAK (no lock on `user_limits`: B04 decision 4);
5. a token bid: `FREE_TOKENS_ENABLED` (uncached) then `free_tokens.use_one` (`SKIP LOCKED`); none usable →
   the balance;
6. the balance: `wallet.spend(BID_DEBIT, BID, bid_id, "bid:<bid_id>")`: wallet lock, then the spend counters
   (INSUFFICIENT_FUNDS + `shortfallSantim`, LIMIT_REACHED_*; SQLSTATE DRF01 → FLAG_OFF);
7. `core.clock.new_deadline`, `core.hashchain.hn`; the registration and drop projections; the bid and its
   ACCEPTED attempt in one statement; the outbox `bid` event; COMMIT.

No network call, no logging and no audit row inside it. **A rejection** rolls the whole transaction back
(nothing is charged), then a separate small transaction records the REJECTED attempt with its 409 body.
**A key's first decision is final** (plan D1): a retry returns the stored 201 or 409; the same key for another
request → 422. Concurrent same-key requests need no lock of their own: `UNIQUE (user_id, idempotency_key)`
decides, and the loser returns the winner's stored answer.

**After commit** (plan D7): the private `you` events for the bidder and the previous leader, in one small
transaction; a failure there is logged and never fails the bid. Then the timings go to `metrics`.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.bidding import BidSlot, check_drop, check_member, late_by_ms
from app.core.clock import elapsed_since_start_ms, from_ms, new_deadline, phase_index, to_ms
from app.core.hashchain import h0, hn, iso_ms
from app.core.money import Santim
from app.modules.bids import metrics, repo
from app.modules.bids.status_cache import FINAL_SEEN
from app.modules.bids.you import you_payload
from app.modules.drops.interface import DropForBid, lock_for_bid
from app.modules.drops.interface import record_bid as record_drop_bid
from app.modules.flags.interface import FlagKey, is_enabled, is_enabled_cached
from app.modules.free_tokens.interface import use_one
from app.modules.limits.interface import assert_can_play
from app.modules.registrations.interface import lock_for_bid as lock_member
from app.modules.registrations.interface import record_bid as record_member_bid
from app.modules.users.interface import BidIdentity, bid_identity
from app.modules.wallet.interface import LedgerType, RefType, get_balance, spend
from app.shared.db import FLAG_OFF_SQLSTATE, constraint_of, db_now_ms, sqlstate_of, tx
from app.shared.errors import ErrorCode, ProblemError, safe_error_fields
from app.shared.idempotency import StoredResponse
from app.shared.ids import uuid7
from app.shared.logging import get_logger
from app.shared.outbox import drop_topic, enqueue, user_topic

log = get_logger(__name__)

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
        )
        if paid.entry.replayed:  # pragma: no cover - bid ids are fresh uuid7s
            raise RuntimeError("bid ledger key already booked")
        ledger_id, balance_fee, balance_after = (
            paid.entry.id,
            slot.fee_santim,
            int(paid.entry.balance_after_santim),
        )
    else:
        balance_after = int(await get_balance(conn, cmd.user_id))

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
    )
    await enqueue(
        conn,
        drop_topic(drop.id),
        {
            "type": "bid",
            "dropId": str(drop.id),
            "seq": seq,
            "bid": {"seq": seq, "handle": identity.handle, "phoneMask": identity.phone_mask, "at": at_iso},
            "deadlineAt": iso_ms(deadline),
            "leaderHandle": identity.handle,
            "bidCount": seq,
            "phaseIndex": phase,
            "resetS": reset_s,
        },
    )
    return _Accepted(body, drop, seq, drop.leader_user_id)


async def _you_events(engine: AsyncEngine, cmd: BidCommand, accepted: _Accepted) -> None:
    """Plan D7: after the commit, in one small transaction; losing them is harmless (the public `bid` event
    and a snapshot carry the same facts), so a failure is logged and never fails the bid."""
    users = [cmd.user_id]
    if accepted.previous_leader is not None and accepted.previous_leader != cmd.user_id:
        users.append(accepted.previous_leader)
    try:
        async with tx(engine) as conn:
            now = await db_now_ms(conn)
            for user_id in users:
                payload = await you_payload(
                    conn,
                    drop_id=accepted.drop.id,
                    user_id=user_id,
                    ladder=accepted.drop.ladder,
                    leader_user_id=cmd.user_id,
                    seq=accepted.seq,
                    now=now,
                )
                await enqueue(conn, user_topic(user_id), payload)
    except Exception as exc:
        log.warning("bids.you_events_failed", drop_id=str(cmd.drop_id), **safe_error_fields(exc))


# ---------------------------------------------------------------- the request
async def place_bid(engine: AsyncEngine, cmd: BidCommand) -> StoredResponse:
    """Decide one bid. Returns the response to send (status + body), stored or fresh."""
    # pre-checks: no transaction, no lock
    if FINAL_SEEN.get(cmd.drop_id) is not None:
        return await _record_rejection(
            engine, cmd, _problem(ErrorCode.NOT_LIVE), received_at=None, decided_at=None
        )
    flag = FlagKey.FREE_TOKENS_ENABLED if cmd.use_free_token else FlagKey.PAID_BIDDING_ENABLED
    if not await is_enabled_cached(engine, flag):
        return await _record_rejection(
            engine, cmd, _problem(ErrorCode.FLAG_OFF), received_at=None, decided_at=None
        )
    async with engine.connect() as conn:
        identity = await bid_identity(conn, cmd.user_id)

    received_at: datetime | None = None
    now: datetime | None = None
    t_locked: float | None = None
    t_start = time.perf_counter()
    lock_wait: float | None = None

    def timings(outcome: str, reason: str | None) -> None:
        t_end = time.perf_counter()
        metrics.emit(
            metrics.BidTimings(
                outcome=outcome,
                reason=reason,
                tx_ms=_ms(t_end - t_start),
                lock_wait_ms=None if lock_wait is None else _ms(lock_wait),
                hold_ms=None if t_locked is None else _ms(t_end - t_locked),
            )
        )

    try:
        async with tx(engine) as conn:
            received_at, stored = await repo.find(conn, cmd.user_id, cmd.key)
            if stored is not None:
                replayed = _replay(stored, cmd)
                timings("REPLAY", None)
                return replayed
            t_lock = time.perf_counter()
            drop = await lock_for_bid(conn, cmd.drop_id)
            t_locked = time.perf_counter()
            lock_wait = t_locked - t_lock
            now = await db_now_ms(conn)  # after the lock: the one `now` of this bid (ADR-002)
            now_ms = to_ms(now)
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
            member = await lock_member(conn, drop.id, cmd.user_id)
            slot = check_member(member.registered, member.bids_used, drop.ladder, cmd.expected_bid_number)
            if not isinstance(slot, BidSlot):
                raise _Rejected(_problem(ErrorCode(slot)))
            await assert_can_play(conn, cmd.user_id, now)  # 409 EXCLUDED / ON_BREAK
            accepted = await _accept(conn, cmd, identity, drop, slot, now, received_at)
    except _Rejected as rejected:
        timings("REJECTED", rejected.problem.code.value)
        return await _record_rejection(engine, cmd, rejected.problem, received_at=received_at, decided_at=now)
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
    timings("ACCEPTED", None)
    await _you_events(engine, cmd, accepted)
    return StoredResponse(201, accepted.body)

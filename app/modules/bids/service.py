"""`POST /drops/{dropId}/bids`: the hot path of TDD §5.2 (B06). README has the full story; in short:

**Pre-checks, no transaction and no lock** (the router has already authenticated, consent-gated and rate
limited the request):
1. the 5 s flag cache: `PAID_BIDDING_ENABLED` → `FLAG_OFF`, for every bid (B18a, paid bids only, O36:
   `useFreeToken` is ignored); then (B20d, ADR-021 §4) the production guard, `BidCommand.paid_play_allowed`
   (`Settings.paid_play_allowed`, passed by the router on each request): False (production, fail closed, with
   safer play off) → `FLAG_OFF` too, recorded under the key as the flag's is (a key's stored decision
   replays), whatever the flag row says, and logged `paid_play.guard_refused` (route, drop id: nothing
   personal). `_accept`, the spend site, checks it again;
2. the per-process final-status cache: a drop this process saw CLOSED (or later) → `NOT_LIVE` (plan D9);
3. the bidder's handle and phone mask (`users.bid_identity`; a handle never changes while its user is in a
   LIVE or PAUSED drop, B16e), so that read doesn't sit in the locked transaction.

**The locked transaction** (READ COMMITTED, `lock_timeout` 2 s), TDD §5.2 order:
0. the stored answer for this Idempotency-Key, if any (and the DB clock as `received_at`);
1. `drops.lock_for_bid` (`FOR UPDATE`; 404 for a missing/DRAFT drop), with the drop's time floor (B21f: the
   time of its latest start, bid, pause or resume; current after a lock wait, as `last_seq` is);
2. `registrations.lock_for_bid` (`FOR UPDATE`) and, in the same statement, the DB clock: `now` =
   `core.clock.bid_now`, the later of the clock and that floor (B15, B21f), once, under the drop lock, for
   every check, `accepted_at` and the new deadline (ADR-002). A clock that stepped back leaves the drop's time
   standing still: the timings and one log line, after the transaction, say by how many ms;
3. `core.bidding.check_drop`: NOT_LIVE → TOO_LATE (+ `lateByMs`) → ALREADY_LEADING;
4. `core.bidding.check_member`: NOT_REGISTERED → NO_BIDS_LEFT → FEE_CHANGED; the fee is the frozen ladder's;
5. `limits.read_for_bid` (one unlocked read of `user_limits`, B04 decision 4; under the drop lock, as the spec
   asks), then the play gate at `now`: EXCLUDED → ON_BREAK (B20c: no ON_BREAK while safer play is off,
   `BidCommand.safer_play`, the setting the router passes);
6. (B18a) no token step: free tokens are never spent, every bid pays from the balance;
7. the balance: `wallet.spend(BID_DEBIT, BID, bid_id, "bid:<bid_id>")` with those limits, no savepoint
   (this transaction rolls back on any error), no replay lookup (a fresh key) and no wait for the wallet
   (`NOWAIT`, B09c: a miss rolls back, freeing the drop, and the bid tries again after a pause, twice, then
   503 + Retry-After with nothing recorded; B09l: each retry first takes a hit of the per-user bid limit,
   `may_retry`, and if refused answers that 503 at once): wallet lock, ledger row,
   wallet, then the spend counters in one statement (INSUFFICIENT_FUNDS + `shortfallSantim`, LIMIT_REACHED_*
   only while safer play is on: off, the fee is counted and never refused, B20c;
   SQLSTATE DRF01 → FLAG_OFF: the 0002 trigger refuses the `BID_DEBIT` while paid bidding is OFF, ADR-009);
8. `core.clock.new_deadline`, `core.hashchain.hn`; the registration and drop projections (the drop's floor
   moves to `now`); the bid, its outbox
   `bid` event and its ACCEPTED attempt in one statement; COMMIT. Ten round trips while the drop is held.

**The decision ceiling** (B21c, contract 0.13.20): a bid is decided within `bid.decisionCeilingMs` of
being taken up (`Ceiling`, from the route's first dependency), or answered 503 + Retry-After with nothing
stored. Each try's transaction gets a `statement_timeout` of the time left, set by its first query (step 0,
the key lookup: no round trip of its own), so the drop row's wait ends by the ceiling (57014 → that 503).
No try starts, no rejection is recorded and no COMMIT begins once the ceiling has passed (in-process checks;
the transaction rolls back). It bounds the work and decides nothing: every deadline stays on the DB clock.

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
import math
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
from app.modules.flags.interface import FlagKey, is_enabled_cached
from app.modules.limits.interface import BidLimits, read_for_bid
from app.modules.registrations.interface import MemberForBid
from app.modules.registrations.interface import lock_for_bid as lock_member
from app.modules.registrations.interface import record_bid as record_member_bid
from app.modules.users.interface import BidIdentity, bid_identity
from app.modules.wallet.interface import LedgerType, RefType, WalletBusyError, spend
from app.shared.db import (
    FLAG_OFF_SQLSTATE,
    LOCK_TIMEOUT_SQLSTATE,
    constraint_of,
    db_now_ms,
    sqlstate_of,
    tx,
)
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
# B21c: the BUSY reasons of a try that ran out of time: the decision ceiling (its statement timeout, or an
# in-process check), or the 2 s `lock_timeout` (still the first to fire while more than 2 s are left)
CEILING: Final = "CEILING"
LOCK_TIMEOUT: Final = "LOCK_TIMEOUT"
STATEMENT_TIMEOUT_SQLSTATE: Final = "57014"  # query_canceled: the bid's `statement_timeout` ran out
CANCELED: Final = "CANCELED"  # a 57014 with no ceiling (an outside cancel): the same 503, its own label
# B21c (concurrency-clock N3): a try with less time left than this would only end in the ceiling's 503
MIN_TRY_MS: Final = 10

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
class Ceiling:
    """B21c: when the bid must be decided by, as a `time.perf_counter()` value (when the route's first
    dependency ran, plus `bid.decisionCeilingMs`). A bound on the work, on this process's monotonic clock: it
    decides nothing (the bid's deadlines stay on the database clock, ADR-002)."""

    at: float

    @classmethod
    def after_ms(cls, ms: int) -> Ceiling:
        return cls(time.perf_counter() + ms / SECONDS_TO_MS)

    def left_ms(self) -> int:
        """Whole milliseconds left, rounded down: 0 or less once it has passed."""
        return math.floor((self.at - time.perf_counter()) * SECONDS_TO_MS)

    def passed(self) -> bool:
        return time.perf_counter() >= self.at


def _past(ceiling: Ceiling | None) -> bool:
    return ceiling is not None and ceiling.passed()


def _not_in_time() -> ProblemError:
    """B21c: the bid wasn't decided within the ceiling. Nothing was stored: its retry is decided afresh."""
    return ProblemError(ErrorCode.INTERNAL, 503, "busy: not decided in time, retry shortly", retry_after=1)


@dataclass(frozen=True, slots=True)
class BidCommand:
    user_id: uuid.UUID
    drop_id: uuid.UUID
    key: str  # the Idempotency-Key, lower-case
    expected_bid_number: int
    use_free_token: bool | None  # B18a: ignored; recorded in the attempt's `client_meta` (None: not sent)
    request_hash: bytes
    # B18a: the hash of the body as sent, when it differs (`useFreeToken: true`): an attempt stored before
    # 0.13.2 was hashed that way, so its retry still replays (rule 5) instead of answering 422
    sent_hash: bytes | None = None
    # B20c (ADR-021 §3): the SAFER_PLAY_ENABLED setting. False: no ON_BREAK and no LIMIT_REACHED_* (spend
    # still counted; EXCLUDED still answers). True by default, the protective side: the router passes it
    safer_play: bool = True
    # B20d (ADR-021 §4): `Settings.paid_play_allowed`. False (production with safer play off): every bid
    # answers FLAG_OFF. True by default for the tests that build commands; every BidCommand in `app/` passes
    # it (a structural test, plan D8)
    paid_play_allowed: bool = True


class _Rejected(Exception):  # noqa: N818 - control flow inside this module, never raised out of it
    def __init__(self, problem: ProblemError) -> None:
        super().__init__(problem.code.value)
        self.problem = problem


class _CeilingPassed(Exception):  # noqa: N818 - control flow: leave the transaction, rolling it back
    pass


class _Replayed(Exception):  # noqa: N818 - control flow: leave the (read-only) transaction with the answer
    def __init__(self, response: StoredResponse) -> None:
        super().__init__("replay")
        self.response = response


Defer = Callable[[Callable[[], Awaitable[None]]], None]
RetryGate = Callable[[], Awaitable[bool]]  # B09l: asked before each retry of a busy bid; False → 503 now


def _problem(code: ErrorCode, **extra: Any) -> ProblemError:
    return ProblemError(code, 409, _DETAIL.get(code), **extra)


def _replay(stored: repo.StoredAttempt, cmd: BidCommand) -> StoredResponse:
    if stored.request_hash not in (cmd.request_hash, cmd.sent_hash):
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
    ceiling: Ceiling | None,
) -> StoredResponse:
    """B21c: never recorded once the ceiling has passed (503, nothing stored): checked before, again once the
    connection is ours (a pool wait counts; contract-keeper m2), and before COMMIT (concurrency-clock M1). Its
    one possible wait (a same-key insert in flight: it then replays that request's answer, or records its own
    if that one rolled back) keeps the default `lock_timeout`: one from the time left would be a new SQL text
    per value (`tx()` writes it into `SET LOCAL`), so a new prepared statement on every connection, just when
    the drop is busy. Its COMMIT can end after the ceiling; it never begins after it."""
    if _past(ceiling):
        raise _not_in_time()
    body = problem.body()
    async with tx(engine) as conn:
        if _past(ceiling):  # rolls back: nothing stored
            raise _not_in_time()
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
        if _past(ceiling):  # the insert waited past it: roll the record back
            raise _not_in_time()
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
    member: MemberForBid,
    drop: DropForBid,
    slot: BidSlot,
    now: datetime,
    received_at: datetime,
) -> _Accepted:
    if not cmd.paid_play_allowed:  # B20d: the spend site refuses too (security review MAJOR 1); the pre-check
        raise _Rejected(_problem(ErrorCode.FLAG_OFF))  # answers first, so no request reaches this today
    bid_id = uuid7()
    effective = limits.effective(now)  # settled at `now`: a matured raise counts
    paid = await spend(
        conn,
        cmd.user_id,
        slot.fee_santim,
        LedgerType.BID_DEBIT,
        RefType.BID,
        bid_id,
        f"bid:{bid_id}",
        now,
        limits=effective,
        safer_play=cmd.safer_play,  # B20c: off, counted and never LIMIT_REACHED_*
        savepoint=False,  # any error rolls this whole transaction back
        fresh_key=True,  # bid_id is a uuid7 made just above
        # the drop is held: never wait for the bidder's own wallet (B09c); a miss is WalletBusyError
        wallet_wait_ms=0,
    )
    if paid.entry.replayed:  # pragma: no cover - bid ids are fresh uuid7s
        raise RuntimeError("bid ledger key already booked")
    if paid.limits is None:  # pragma: no cover - only a replay has no snapshot, and the key is fresh
        raise RuntimeError("spend returned no limits snapshot")
    ledger_id, balance_after = paid.entry.id, int(paid.entry.balance_after_santim)
    today, month = paid.limits.today_spent_santim, paid.limits.month_spent_santim

    if drop.started_at is None or drop.deadline_at is None:  # pragma: no cover - check_drop refused it
        raise RuntimeError("a LIVE drop without started_at/deadline_at")
    now_ms, started_ms = to_ms(now), to_ms(drop.started_at)
    reset_s, deadline_ms = new_deadline(
        started_ms, drop.paused_total_ms, to_ms(drop.deadline_at), now_ms, drop.phases
    )
    phase = phase_index(elapsed_since_start_ms(started_ms, drop.paused_total_ms, now_ms), drop.phases)
    genesis = _genesis(drop)
    prev = drop.last_bid_hash or genesis
    seq = drop.last_seq + 1
    at_iso, deadline = iso_ms(now), from_ms(deadline_ms)
    digest = bytes.fromhex(hn(prev.hex(), str(drop.id), seq, identity.handle, slot.bid_number, at_iso))
    paid_with = "BALANCE"  # B18a: paid bids only (O36)
    body = accepted_body(
        bid_id=bid_id,
        seq=seq,
        slot=slot,
        paid_with=paid_with,
        accepted_at=at_iso,
        deadline_at=iso_ms(deadline),
        balance_after=balance_after,
    )

    await record_member_bid(conn, drop.id, cmd.user_id, slot.bid_number, slot.fee_santim)
    await record_drop_bid(
        conn, drop, seq=seq, leader=cmd.user_id, deadline=deadline, last_hash=digest, genesis=genesis, at=now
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
        bid_fees_santim=Santim(member.spent_santim + slot.fee_santim),
        balance_santim=balance_after,
        today_spent_santim=today,
        daily_limit_santim=effective.daily_limit_santim,
        month_spent_santim=month,
        monthly_limit_santim=effective.monthly_limit_santim,
        break_until=limits.break_at(now),  # B20c plan D8: a break safer play off let through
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
    engine: AsyncEngine,
    cmd: BidCommand,
    *,
    defer: Defer | None = None,
    may_retry: RetryGate | None,
    ceiling: Ceiling | None,
) -> StoredResponse:
    """Decide one bid. Returns the response to send (status + body), stored or fresh.

    `defer`: how to run the after-commit work (the previous leader's `you`) once the response is on its way
    (the router passes Starlette's background tasks, so the 201 isn't held up). Without it, it runs here.

    `may_retry` (B09l): asked after a busy try, before the pause, when tries are left; it runs outside any
    transaction. False → the busy 503 at once (`RETRY_LIMITED`). The router counts each retry against the
    per-user bid limit, so a busy wallet's tries take a drop no more often than that limit allows. It has no
    default, so a new caller can't leave the count out by accident (B09l review): None retries uncounted, as
    B09c did, for tests that call the service directly.

    `ceiling` (B21c): when the bid must be decided by (the router's
    `Ceiling.after_ms(bid_decision_ceiling_ms)`, from its first dependency), else 503 + Retry-After with
    nothing stored. No default either, for the same reason; None (no ceiling) for tests that call the service
    directly."""
    # pre-checks: no transaction, no lock
    # first, as the contract orders FLAG_OFF; paid bidding for every bid (B18a: `useFreeToken` is ignored),
    # and (B20d) none where paid play isn't allowed, whatever the flag says
    flag_on = await is_enabled_cached(engine, FlagKey.PAID_BIDDING_ENABLED)
    if not flag_on or not cmd.paid_play_allowed:
        async with engine.connect() as conn:  # a missing/DRAFT drop: 404, never recorded (security review M2)
            await peek_registration(conn, cmd.drop_id)
        if flag_on:  # the guard, not the flag: the flag is on while safer play is off (the misconfiguration)
            log.warning("paid_play.guard_refused", route="bid", drop_id=str(cmd.drop_id))
        return await _record_rejection(
            engine, cmd, _problem(ErrorCode.FLAG_OFF), received_at=None, decided_at=None, ceiling=ceiling
        )
    if FINAL_SEEN.get(cmd.drop_id) is not None:
        return await _record_rejection(
            engine, cmd, _problem(ErrorCode.NOT_LIVE), received_at=None, decided_at=None, ceiling=ceiling
        )
    async with engine.connect() as conn:
        identity = await bid_identity(conn, cmd.user_id)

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
            # B21c: the time left once the connection is ours (a pool wait counts), as the timeout of every
            # later statement, set in this first one
            left = None if ceiling is None else ceiling.left_ms()
            if left is not None and left < MIN_TRY_MS:
                raise _CeilingPassed
            found_at, stored = await repo.find(conn, cmd.user_id, cmd.key, statement_timeout_ms=left)
            received_at = received_at or found_at
            if stored is not None:
                raise _Replayed(_replay(stored, cmd))  # out of the transaction first, then the timings
            t_lock = time.perf_counter()
            drop = await lock_for_bid(conn, cmd.drop_id)
            t_locked = time.perf_counter()
            lock_wait = t_locked - t_lock
            if _past(ceiling):  # B21c: got the drop row at its ceiling: let it go now, not after the work
                raise _CeilingPassed
            # `now`: the clock read with the registration lock, under the drop lock (ADR-002), never
            # earlier than the drop's time floor, read with the drop lock (B15, B21f: its last bid, pause or
            # resume, or its start before the first bid)
            member, clock_at = await lock_member(conn, drop.id, cmd.user_id)
            floor = drop.floor_at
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
            limits.check_play(now, safer_play=cmd.safer_play)  # 409 EXCLUDED / ON_BREAK (B20c: not while off)
            accepted = await _accept(conn, cmd, identity, limits, member, drop, slot, now, received_at)
            if _past(ceiling):  # B21c: no COMMIT begins after the ceiling (the rollback stores nothing)
                raise _CeilingPassed
            return accepted

    async def reject(problem: ProblemError) -> StoredResponse:
        """A 409 decided by this try: recorded, unless the ceiling passed meanwhile (503, nothing stored)."""
        if _past(ceiling):
            timings("BUSY", CEILING)
            raise _not_in_time()
        timings("REJECTED", problem.code.value)
        return await _record_rejection(
            engine, cmd, problem, received_at=received_at, decided_at=now, ceiling=ceiling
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
            if ceiling is not None and ceiling.left_ms() < pause_ms + MIN_TRY_MS:  # B21c: no try after it
                timings("BUSY", CEILING, t_missed)
                raise
            if may_retry is not None and not await may_retry():
                timings("BUSY", RETRY_LIMITED, t_missed)
                raise
            timings("BUSY", None, t_missed)
        except _Replayed as replayed:
            timings("REPLAY", None)
            return replayed.response
        except _CeilingPassed:
            timings("BUSY", CEILING)
            raise _not_in_time() from None
        except _Rejected as rejected:
            return await reject(rejected.problem)
        except ProblemError as err:
            if err.status != 409:  # 404 (no such drop), 422 (key reused): not a bid decision, never recorded
                raise
            return await reject(err)
        except DBAPIError as exc:
            state = sqlstate_of(exc)
            if state == FLAG_OFF_SQLSTATE:  # a flag went OFF after the pre-check (ADR-009 trigger)
                return await reject(_problem(ErrorCode.FLAG_OFF))
            if constraint_of(exc) == repo.ATTEMPT_KEY_CONSTRAINT:  # a same-key request was decided first
                timings("REPLAY", None)
                return await _replay_committed(engine, cmd)
            if state == STATEMENT_TIMEOUT_SQLSTATE:  # B21c: the ceiling's timeout cut a statement (a wait)
                timings("BUSY", CANCELED if ceiling is None else CEILING)
                raise _not_in_time() from exc
            if state == LOCK_TIMEOUT_SQLSTATE:  # the shared handler's 503; B21c: with its timing
                timings("BUSY", LOCK_TIMEOUT)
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

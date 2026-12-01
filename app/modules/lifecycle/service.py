"""Drop lifecycle transitions (TDD §3.2, §5.3; B07). The engine process runs the funding gate, the start, the
close and `phase.soon`; the admin commands run pause, resume and cancel (two admins: `modules/approvals`), and
B25's postpone (two admins too: a SCHEDULED drop moved to a later start, nothing refunded; `postpone`).

Every transition is one transaction, in this order (CLAUDE.md rules 2, 3, 6):
1. `drops … FOR UPDATE` (the same row lock every bid takes: a bid and a transition never both decide);
2. `now = clock_timestamp()` **after** the lock (ADR-002), then the state is checked again with
   `core.lifecycle` (an engine that lost a race, or a timer a bid made early, finds nothing to do). A pause
   and a cancel take the drop's time from it (`core.clock.bid_now` on the drop's stored time floor, read with
   the lock: never before its last bid, pause or resume, B21b, B21f), and a resume refuses a clock behind its
   pause (503, B21b); the engine's start, close and `phase.soon` keep the raw clock (a step back only delays
   them). The start, a pause and a resume move the floor to their own time (a bid moves it to its own);
3. the writes, in the lock order drop → registration → wallet → spend_counters (users in id order) → outbox →
   audit (the global audit lock, last). No network calls. (B18a: a cancel gives no free token back any more.)

Two engines at once are safe: whichever gets the row first decides, the other one re-checks and does nothing
(criterion 3). The functions here take the caller's connection and never commit; `run_action` and
`close_due` are the engine's transaction wrappers (5 s `lock_timeout`, a 55P03 → BUSY, retried next tick).
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final, Literal

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.audit_hash import JsonValue
from app.core.clock import bid_now, from_ms, reset_seconds, resume_deadline, start_deadline, to_ms
from app.core.hashchain import h0, iso_ms
from app.core.lifecycle import (
    FUNDING_GATE_LEAD_MS,
    CommandCheck,
    close_check,
    command_check,
    current_phase_index,
    gate_due,
    gate_outcome,
    phase_soon,
    phase_soon_due_at,
    start_due,
)
from app.modules.audit.interface import write as audit_write
from app.modules.awards.interface import create_award
from app.modules.bids.interface import BidForRefund, bids_for_refund, winning_bid
from app.modules.drops.interface import (
    DropForLifecycle,
    check_postpone_start,
    lock_for_lifecycle,
    mark_cancelled,
    mark_closed,
    mark_gate_checked,
    mark_live,
    mark_paused,
    mark_phase_announced,
    mark_postponed,
    mark_resumed,
    move_start,
)
from app.modules.drops.interface import due_work as drops_due_work
from app.modules.registrations.interface import (
    RegistrationForRefund,
    count_active,
    lock_for_refund,
    mark_refunded,
)
from app.modules.wallet.interface import LedgerType, RefType, refund_spend
from app.shared.db import LIFECYCLE_LOCK_TIMEOUT_MS, LOCK_TIMEOUT_SQLSTATE, db_now_ms, sqlstate_of, tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.logging import get_logger
from app.shared.outbox import DROPS_TOPIC, drop_topic, enqueue

log = get_logger(__name__)

ENGINE_ACTOR: Final = "ENGINE"  # audit actor_type of the engine's transitions (no actor id)
ADMIN_ACTOR: Final = "ADMIN"

Action = Literal["gate", "start", "close", "phase_soon"]
Result = Literal["DONE", "NOT_DUE", "NOTHING", "BUSY"]


@dataclass(frozen=True, slots=True)
class Outcome:
    """What an engine action did. NOT_DUE carries the DB time to try again (`next_due`)."""

    action: Action
    drop_id: uuid.UUID
    result: Result
    detail: str
    next_due: datetime | None = None
    drift_ms: int | None = None  # a close: decided − deadline (TDD §10.2 "close drift")


@dataclass(frozen=True, slots=True)
class CloseOutcome:
    """TDD §5.3's close: `closed`, or the deadline it saw under the lock (a bid moved it: re-arm there)."""

    closed: bool
    status: str
    deadline_at: datetime | None
    decided_at: datetime
    closed_at: datetime | None = None


def _engine_data(engine_id: uuid.UUID | None, data: dict[str, Any]) -> dict[str, Any]:
    return data if engine_id is None else {**data, "engineId": str(engine_id)}


def _genesis(drop: DropForLifecycle) -> bytes:
    """The chain's hash_0 (TDD §8.1): stored at the start; computed from the frozen terms if a drop started
    before B07 left it NULL (a first bid fills it the same way: B06 plan D6)."""
    if drop.genesis_hash is not None:
        return drop.genesis_hash
    return bytes.fromhex(h0(str(drop.id), iso_ms(drop.start_at), drop.ladder, drop.phases))


async def _engine_audit(
    conn: AsyncConnection, action: str, drop_id: uuid.UUID, engine_id: uuid.UUID | None, data: dict[str, Any]
) -> None:
    await audit_write(
        conn,
        actor_type=ENGINE_ACTOR,
        actor_id=None,
        action=action,
        entity="drop",
        entity_id=drop_id,
        data=_engine_data(engine_id, data),
    )


# ------------------------------------------------------------------ refunds (postpone, cancel)
@dataclass(frozen=True, slots=True)
class Refunds:
    registrations: int
    refunds: int
    refunded_santim: int
    token_bids_skipped: int  # B18a: FREE_TOKEN bids of data from before 0.13.2, owed nothing


async def _refund_drop(conn: AsyncConnection, drop_id: uuid.UUID, *, with_bids: bool) -> Refunds:
    """Refund every ACTIVE registration of the drop (the caller moved it to POSTPONED / CANCELLED under its
    lock): the entry fee (`ENTRY_FEE_REFUND`) and, `with_bids`, every BALANCE bid fee (`DROP_CANCEL_REFUND`,
    each naming its `BID_DEBIT`); then REFUNDED. Users in id order. A FREE_TOKEN bid (only in data from
    before B18a) moved no money and gets nothing back: no token is granted any more (O36)."""
    registrations = await lock_for_refund(conn, drop_id)
    bids: dict[uuid.UUID, list[BidForRefund]] = defaultdict(list)
    if with_bids:
        for bid in await bids_for_refund(conn, drop_id):
            bids[bid.user_id].append(bid)
    members = {r.user_id for r in registrations}
    if any(user not in members for user in bids):  # bid_without_registration: never refund around it
        raise RuntimeError("a bid of this drop has no ACTIVE registration")
    refunds = refunded = skipped = 0
    for reg in registrations:
        n, santim = await _refund_entry(conn, drop_id, reg)
        refunds, refunded = refunds + n, refunded + santim
        for bid in bids.get(reg.user_id, []):
            if bid.paid_with == "FREE_TOKEN":  # B18a: history only; it moved no money
                skipped += 1
                continue
            if bid.ledger_entry_id is None:  # pragma: no cover - DB CHECK: a BALANCE bid has its debit
                raise RuntimeError("a BALANCE bid without its debit")
            await refund_spend(
                conn,
                reg.user_id,
                bid.fee_santim,
                LedgerType.DROP_CANCEL_REFUND,
                RefType.BID,
                bid.id,
                f"refund:{bid.ledger_entry_id}",
                reverses=bid.ledger_entry_id,
                charged_at=bid.accepted_at,
            )
            refunds, refunded = refunds + 1, refunded + int(bid.fee_santim)
        await mark_refunded(conn, drop_id, reg.user_id)  # after the entry refund (0003 guard)
    return Refunds(len(registrations), refunds, refunded, skipped)


async def _refund_entry(
    conn: AsyncConnection, drop_id: uuid.UUID, reg: RegistrationForRefund
) -> tuple[int, int]:
    if reg.entry_ledger_entry_id is None:
        return 0, 0
    await refund_spend(
        conn,
        reg.user_id,
        reg.entry_fee_santim,
        LedgerType.ENTRY_FEE_REFUND,
        RefType.REGISTRATION,
        drop_id,
        f"refund:{reg.entry_ledger_entry_id}",
        reverses=reg.entry_ledger_entry_id,
        charged_at=reg.registered_at,
    )
    return 1, int(reg.entry_fee_santim)


# ------------------------------------------------------------------ funding gate, postpone, start
async def _gate(
    conn: AsyncConnection, drop: DropForLifecycle, now: datetime, engine_id: uuid.UUID | None
) -> Literal["PASS", "POSTPONE"]:
    registered = await count_active(conn, drop.id)
    outcome = gate_outcome(registered, drop.min_registrations)
    counts = {"registered": registered, "minRegistrations": drop.min_registrations}
    if outcome == "PASS":
        await mark_gate_checked(conn, drop.id, now)
        await _engine_audit(conn, "drop.funding_gate", drop.id, engine_id, {**counts, "outcome": "PASS"})
        return "PASS"
    await mark_postponed(conn, drop.id, now)
    refunds = await _refund_drop(conn, drop.id, with_bids=False)
    await enqueue(
        conn, drop_topic(drop.id), {"type": "postponed", "dropId": str(drop.id), "seq": drop.last_seq}
    )
    await enqueue(conn, DROPS_TOPIC, {"type": "drop.postponed", "dropId": str(drop.id)})
    await _engine_audit(
        conn,
        "drop.postponed",
        drop.id,
        engine_id,
        {**counts, "refunds": refunds.refunds, "refundedSantim": refunds.refunded_santim},
    )
    return "POSTPONE"


async def check_funding(
    conn: AsyncConnection, drop_id: uuid.UUID, *, engine_id: uuid.UUID | None = None
) -> Outcome:
    """The funding gate at T−30 min (PRD §9): enough ACTIVE registrations → PASS (once: `funding_checked_at`);
    too few → POSTPONED with every entry fee refunded."""
    drop = await lock_for_lifecycle(conn, drop_id)
    if drop is None or drop.status != "SCHEDULED" or drop.funding_checked_at is not None:
        return Outcome("gate", drop_id, "NOTHING", "not waiting for its funding gate")
    now = await db_now_ms(conn)
    if not gate_due(to_ms(drop.start_at), to_ms(now)):
        return Outcome("gate", drop_id, "NOT_DUE", "before T-30 min", next_due=_gate_at(drop.start_at))
    outcome = await _gate(conn, drop, now, engine_id)
    return Outcome("gate", drop_id, "DONE", "PASSED" if outcome == "PASS" else "POSTPONED")


def _gate_at(start_at: datetime) -> datetime:
    return start_at - timedelta(milliseconds=FUNDING_GATE_LEAD_MS)


async def start_drop(
    conn: AsyncConnection, drop_id: uuid.UUID, *, engine_id: uuid.UUID | None = None
) -> Outcome:
    """SCHEDULED → LIVE at `start_at` (TDD §5.3): `started_at = now`, the first deadline, the genesis hash,
    outbox `started`. A gate that never ran runs first and may postpone instead (plan D17: late is late)."""
    drop = await lock_for_lifecycle(conn, drop_id)
    if drop is None or drop.status != "SCHEDULED":
        return Outcome("start", drop_id, "NOTHING", "not SCHEDULED")
    now = await db_now_ms(conn)
    if not start_due(to_ms(drop.start_at), to_ms(now)):
        return Outcome("start", drop_id, "NOT_DUE", "before start_at", next_due=drop.start_at)
    if drop.funding_checked_at is None and await _gate(conn, drop, now, engine_id) == "POSTPONE":
        return Outcome("start", drop_id, "DONE", "POSTPONED")
    started = to_ms(now)
    deadline = from_ms(start_deadline(started, drop.phases))
    await mark_live(conn, drop.id, now, deadline, _genesis(drop))
    await enqueue(
        conn,
        drop_topic(drop.id),
        {
            "type": "started",
            "dropId": str(drop.id),
            "seq": drop.last_seq,
            "startedAt": iso_ms(now),
            "deadlineAt": iso_ms(deadline),
            "resetS": reset_seconds(0, drop.phases),
        },
    )
    late_by = started - to_ms(drop.start_at)
    await _engine_audit(
        conn,
        "drop.started",
        drop.id,
        engine_id,
        {"startedAt": iso_ms(now), "deadlineAt": iso_ms(deadline), "lateByMs": late_by},
    )
    return Outcome("start", drop_id, "DONE", "STARTED", next_due=deadline, drift_ms=late_by)


# ------------------------------------------------------------------ close (TDD §5.3)
async def close_in(
    conn: AsyncConnection, drop_id: uuid.UUID, *, engine_id: uuid.UUID | None = None
) -> CloseOutcome:
    """The close, in the caller's transaction:

        SELECT … FOR UPDATE; IF status = 'LIVE' AND clock_timestamp() >= deadline_at THEN
          closed_at = deadline_at; no bids → NO_WINNER, else the bid with seq = last_seq wins
          (award, AWARDED);
          outbox `closed` (+ `drop.closed` for workers); audit
        ELSE a bid moved the deadline (re-arm there), or there is nothing to close

    CLOSED is never stored (plan D7): the drop goes straight to AWARDED or NO_WINNER."""
    drop = await lock_for_lifecycle(conn, drop_id)
    now = await db_now_ms(conn)
    if drop is None:
        return CloseOutcome(False, "MISSING", None, now)
    deadline_ms = None if drop.deadline_at is None else to_ms(drop.deadline_at)
    check = close_check(drop.status, to_ms(now), deadline_ms)
    if check != "CLOSE":
        return CloseOutcome(False, drop.status, drop.deadline_at, now)
    if drop.last_seq == 0:
        status, winner, final_hash = "NO_WINNER", None, _genesis(drop)
    else:
        winner = await winning_bid(conn, drop.id, drop.last_seq)
        if winner.user_id != drop.leader_user_id or winner.hash != drop.last_bid_hash:
            raise RuntimeError("the drop's head doesn't match its last bid (drop_head_mismatch)")
        status, final_hash = "AWARDED", winner.hash
    closed_at = await mark_closed(conn, drop.id, status, now)
    if winner is not None:
        await create_award(conn, drop.id, winner.user_id, winner.id, closed_at)
    await enqueue(
        conn,
        drop_topic(drop.id),
        {
            "type": "closed",
            "dropId": str(drop.id),
            "seq": drop.last_seq,
            "closedAt": iso_ms(closed_at),
            "winnerHandle": None if winner is None else winner.handle,
            "totalBids": drop.last_seq,
            "finalHash": final_hash.hex(),
        },
    )
    await enqueue(
        conn,
        DROPS_TOPIC,
        {"type": "drop.closed", "dropId": str(drop.id), "status": status, "closedAt": iso_ms(closed_at)},
    )
    await _engine_audit(
        conn,
        "drop.closed",
        drop.id,
        engine_id,
        {
            "status": status,
            "totalBids": drop.last_seq,
            "finalHash": final_hash.hex(),
            "winningBidId": None if winner is None else str(winner.id),
            "closedAt": iso_ms(closed_at),
            "driftMs": to_ms(now) - to_ms(closed_at),
        },
    )
    return CloseOutcome(True, status, drop.deadline_at, now, closed_at)


async def _close_action(conn: AsyncConnection, drop_id: uuid.UUID, *, engine_id: uuid.UUID | None) -> Outcome:
    result = await close_in(conn, drop_id, engine_id=engine_id)
    if result.closed and result.closed_at is not None:
        drift = to_ms(result.decided_at) - to_ms(result.closed_at)
        return Outcome("close", drop_id, "DONE", result.status, drift_ms=drift)
    if result.status == "LIVE":
        return Outcome("close", drop_id, "NOT_DUE", "a bid moved the deadline", next_due=result.deadline_at)
    return Outcome("close", drop_id, "NOTHING", f"not LIVE ({result.status})")


# ------------------------------------------------------------------ phase.soon (PRD §4.3)
async def announce_phase(
    conn: AsyncConnection, drop_id: uuid.UUID, *, engine_id: uuid.UUID | None = None
) -> Outcome:
    """Outbox `phase.soon` once the next phase boundary is at most 60 s away and not announced yet
    (`drops.phase_soon_index`). Not a transition: no audit row."""
    drop = await lock_for_lifecycle(conn, drop_id)
    if drop is None or drop.status != "LIVE" or drop.started_at is None:
        return Outcome("phase_soon", drop_id, "NOTHING", "not LIVE")
    now = await db_now_ms(conn)
    started, now_ms = to_ms(drop.started_at), to_ms(now)
    args = (started, drop.paused_total_ms, now_ms, drop.phases, drop.phase_soon_index)
    soon = phase_soon(*args)
    if soon is None:
        due = phase_soon_due_at(*args)
        if due is None:
            return Outcome("phase_soon", drop_id, "NOTHING", "no phase boundary left to announce")
        return Outcome("phase_soon", drop_id, "NOT_DUE", "more than 60 s ahead", next_due=from_ms(due))
    await mark_phase_announced(conn, drop.id, soon.next_phase_index)
    await enqueue(
        conn,
        drop_topic(drop.id),
        {
            "type": "phase.soon",
            "dropId": str(drop.id),
            "seq": drop.last_seq,
            "nextPhaseIndex": soon.next_phase_index,
            "at": iso_ms(from_ms(soon.at_ms)),
            "newResetS": soon.new_reset_s,
        },
    )
    return Outcome("phase_soon", drop_id, "DONE", f"ANNOUNCED {soon.next_phase_index}")


# ------------------------------------------------------------------ the engine's view and transactions
@dataclass(frozen=True, slots=True)
class Due:
    """An engine action and the DB time it is due (a close: the deadline; the engine adds its delay)."""

    action: Action
    drop_id: uuid.UUID
    at: datetime


@dataclass(frozen=True, slots=True)
class DueWork:
    now: datetime
    items: tuple[Due, ...]


async def due_work(conn: AsyncConnection, horizon: timedelta) -> DueWork:
    """What is due before `now + horizon` (the sweep, ADR-012): starts (they run a missed gate first), funding
    gates, closes and `phase.soon` announcements, with their due times on the DB clock. No locks: every
    action re-checks under the drop's `FOR UPDATE`."""
    now = await db_now_ms(conn)
    until = now + horizon
    items: list[Due] = []
    for d in await drops_due_work(conn, until + timedelta(milliseconds=FUNDING_GATE_LEAD_MS)):
        if d.status == "SCHEDULED":
            if d.start_at <= until:
                items.append(Due("start", d.id, d.start_at))
            elif d.funding_checked_at is None and _gate_at(d.start_at) <= until:
                items.append(Due("gate", d.id, _gate_at(d.start_at)))
            continue
        if d.deadline_at is not None and d.deadline_at <= until:
            items.append(Due("close", d.id, d.deadline_at))
        if d.started_at is not None:
            due = phase_soon_due_at(
                to_ms(d.started_at),
                d.paused_total_ms,
                to_ms(now),
                d.phases,
                d.phase_soon_index,
            )
            if due is not None and due <= to_ms(until):
                items.append(Due("phase_soon", d.id, from_ms(due)))
    return DueWork(now, tuple(items))


_ACTIONS: Final[Mapping[str, Callable[..., Awaitable[Outcome]]]] = {
    "gate": check_funding,
    "start": start_drop,
    "close": _close_action,
    "phase_soon": announce_phase,
}


async def run_action(
    engine: AsyncEngine, action: Action, drop_id: uuid.UUID, *, engine_id: uuid.UUID | None = None
) -> Outcome:
    """One engine action in its own transaction (5 s `lock_timeout`, plan D15). A lock timeout is BUSY: the
    transaction rolled back, and the next tick tries again."""
    try:
        async with tx(engine, lock_timeout_ms=LIFECYCLE_LOCK_TIMEOUT_MS) as conn:
            return await _ACTIONS[action](conn, drop_id, engine_id=engine_id)
    except DBAPIError as exc:
        if sqlstate_of(exc) == LOCK_TIMEOUT_SQLSTATE:
            return Outcome(action, drop_id, "BUSY", "lock timeout")
        raise


async def close_due(
    engine: AsyncEngine, drop_id: uuid.UUID, *, engine_id: uuid.UUID | None = None
) -> CloseOutcome:
    """The close in its own transaction (the engine's closer; the B06 race tests call it directly)."""
    async with tx(engine, lock_timeout_ms=LIFECYCLE_LOCK_TIMEOUT_MS) as conn:
        return await close_in(conn, drop_id, engine_id=engine_id)


# ------------------------------------------------------------------ admin commands (two admins)
@dataclass(frozen=True, slots=True)
class CommandContext:
    """Who asked and who approved. `reason` is the request's reason: public for pause and cancel (users see
    it in `paused` / `cancelled`, plan D12); `note` is the approver's, for the audit log only."""

    approval_id: uuid.UUID
    requested_by: uuid.UUID
    approved_by: uuid.UUID
    reason: str
    note: str


_INVALID_DETAIL: Final[dict[CommandCheck, str]] = {
    "NOT_LIVE": "only a LIVE drop can be paused",
    "DEADLINE_PASSED": "the deadline has passed: the drop is being closed and its last bidder wins",
    "NOT_PAUSED": "only a PAUSED drop can be resumed",
    "NOT_CANCELLABLE": "only a SCHEDULED, LIVE or PAUSED drop can be cancelled",
}


def command_problem(
    command: str, status: str, now: datetime, deadline: datetime | None
) -> ProblemError | None:
    """409 `INVALID_STATE` (with why) when the command doesn't apply to the drop now, else None (plan D10)."""
    check = command_check(command, status, to_ms(now), None if deadline is None else to_ms(deadline))
    return None if check == "OK" else ProblemError(ErrorCode.INVALID_STATE, 409, _INVALID_DETAIL[check])


async def lock(conn: AsyncConnection, drop_id: uuid.UUID) -> DropForLifecycle:
    """The drop `FOR UPDATE` for an admin command, or 404. Read the DB clock after it."""
    drop = await lock_for_lifecycle(conn, drop_id)
    if drop is None:
        raise ProblemError(ErrorCode.NOT_FOUND, 404, "no such drop")
    return drop


@dataclass(frozen=True, slots=True)
class CommandResult:
    """What an applied command did, and its audit row: the caller writes it with `write_command_audit` as
    the last statement before commit (the global audit lock is held until then)."""

    status: str
    audit_action: str
    audit_data: dict[str, Any]
    refunds: Refunds | None = None


async def apply_command(
    conn: AsyncConnection, command: str, drop: DropForLifecycle, now: datetime, ctx: CommandContext
) -> CommandResult:
    """Apply an approved pause / resume / cancel to `drop` (locked by `lock`; `now` read after it). A command
    that doesn't apply any more answers 409 `INVALID_STATE` and the caller's transaction rolls back.

    B21f (review NIT 7): a pause and a cancel are checked and written at one time, the drop's (`_drop_time`),
    so the 409 check and their UPDATE's own `deadline_at > :at` can't disagree. A resume is checked on its
    status only; its time and its 503 are `_resume`'s."""
    at = now if command == "resume" else from_ms(_drop_time(drop, now, command))
    problem = command_problem(command, drop.status, at, drop.deadline_at)
    if problem is not None:
        raise problem
    if command == "pause":
        return await _pause(conn, drop, at, ctx)
    if command == "resume":
        return await _resume(conn, drop, now, ctx)
    if command == "cancel":
        return await _cancel(conn, drop, at, ctx)
    raise ValueError(f"not a pause, resume or cancel: {command!r}")  # pragma: no cover - command_check raised


def _ctx_data(ctx: CommandContext) -> dict[str, Any]:
    return {
        "reason": ctx.reason,
        "note": ctx.note,
        "approvalId": str(ctx.approval_id),
        "requestedBy": str(ctx.requested_by),
    }


async def write_command_audit(
    conn: AsyncConnection, drop_id: uuid.UUID, ctx: CommandContext, result: CommandResult
) -> None:
    """The command's audit row, by the approving admin, naming the requester and the approval. Write it
    last."""
    await audit_write(
        conn,
        actor_type=ADMIN_ACTOR,
        actor_id=ctx.approved_by,
        action=result.audit_action,
        entity="drop",
        entity_id=drop_id,
        data={**_ctx_data(ctx), **result.audit_data},
    )


def _drop_time(drop: DropForLifecycle, now: datetime, command: str) -> int:
    """The drop's time can't go back (B21b, B26a concurrency NIT 2, B21f): a pause or a cancel is no
    earlier than the drop's time floor, `bid_now(clock, floor)`, the floor every bid takes (B15). The floor is
    the time of the drop's latest start, bid, pause or resume (`drops.time_floor_at`), read with the drop
    lock: a `FOR UPDATE` that waited re-reads the row's newest version, so it has the bid a command waited
    behind. Before the start there is none (a SCHEDULED cancel): the raw clock. Logs ADR-002's ops signal
    when the clock is behind, as `bids.clock_behind`."""
    floor = None if drop.floor_at is None else to_ms(drop.floor_at)
    at_ms, behind_ms = bid_now(to_ms(now), floor)
    if behind_ms:
        log.warning("lifecycle.clock_behind", drop_id=str(drop.id), command=command, behind_ms=behind_ms)
    return at_ms


async def _pause(
    conn: AsyncConnection, drop: DropForLifecycle, at: datetime, ctx: CommandContext
) -> CommandResult:
    """→ PAUSED at `at`, the drop's time (`_drop_time`, from `apply_command`), so after a database clock step
    back the pause can't precede the last bid or a resume (a resume would give the step as extra time, or an
    earlier phase's reset). `apply_command` checked `at < deadline`. On the raw clock it would decide the
    same, because the floor is always before the deadline: every writer of `deadline_at` leaves it after the
    floor (the start: `started_at` + a reset ≥ 1 s; a bid: its time + a reset; a resume: its time + the time
    left or the reset). The pause moves the floor to `at`. `paused` carries the pause and the time left then
    (B21b, 005); its audit row the last bid's seq (B21f D4, for B21i)."""
    if drop.deadline_at is None:  # pragma: no cover - command_check refused a LIVE drop without one
        raise RuntimeError("a LIVE drop without a deadline")
    at_ms = to_ms(at)
    left = to_ms(drop.deadline_at) - at_ms
    await mark_paused(conn, drop.id, at)
    payload: dict[str, JsonValue] = {
        "type": "paused",
        "dropId": str(drop.id),
        "seq": drop.last_seq,
        "reason": ctx.reason,
        "pausedAt": iso_ms(at),
        "remainingMs": left,
    }
    await enqueue(conn, drop_topic(drop.id), payload)
    data = {"pausedAt": iso_ms(at), "leftMs": left, "lastSeq": drop.last_seq}
    return CommandResult("PAUSED", "drop.paused", data)


async def _resume(
    conn: AsyncConnection, drop: DropForLifecycle, now: datetime, ctx: CommandContext
) -> CommandResult:
    """→ LIVE, never before the pause (B21b), and the drop's time floor moved to the resume (B21f): a step
    back after it then leaves the next bids and pauses at the resume, at the pause's live time and phase.
    While PAUSED the floor is `paused_at` (the pause set it; nothing moves it while PAUSED). A resume read
    while the database clock is behind the pause (it stepped back) answers 503 with `Retry-After` and changes
    nothing (the caller's transaction rolls back, the approval stays PENDING): B21b's rule, kept (ADR-002).
    Before B21b it was a `resume_deadline` precondition failure, a 500. Its audit row carries `resumedAt` and
    the last bid's seq (B21f D4, for B21i)."""
    if drop.started_at is None or drop.paused_at is None or drop.deadline_at is None:
        raise RuntimeError("a PAUSED drop without its start, pause or deadline")
    started = to_ms(drop.started_at)
    paused_at = to_ms(drop.paused_at)
    at_ms, behind_ms = bid_now(to_ms(now), paused_at)
    if behind_ms:
        log.warning("lifecycle.clock_behind", drop_id=str(drop.id), command="resume", behind_ms=behind_ms)
        raise ProblemError(
            ErrorCode.INTERNAL,
            503,
            "the database clock is behind the pause: approve again shortly",
            retry_after=max(1, -(-behind_ms // 1000)),
        )
    total, deadline_ms = resume_deadline(
        started,
        drop.paused_total_ms,
        paused_at,
        to_ms(drop.deadline_at),
        at_ms,
        drop.phases,
    )
    deadline = from_ms(deadline_ms)
    phase = current_phase_index(started, total, at_ms, drop.phases)  # re-announce a moved boundary
    at = from_ms(at_ms)
    await mark_resumed(conn, drop.id, paused_total_ms=total, deadline=deadline, phase_soon_index=phase, at=at)
    await enqueue(
        conn,
        drop_topic(drop.id),
        {
            "type": "resumed",
            "dropId": str(drop.id),
            "seq": drop.last_seq,
            "deadlineAt": iso_ms(deadline),
            "pausedTotalMs": total,
        },
    )
    paused_ms = at_ms - paused_at
    data = {
        "deadlineAt": iso_ms(deadline),
        "pausedMs": paused_ms,
        "pausedTotalMs": total,
        "resumedAt": iso_ms(at),
        "lastSeq": drop.last_seq,
    }
    return CommandResult("LIVE", "drop.resumed", data)


async def _cancel(
    conn: AsyncConnection, drop: DropForLifecycle, at: datetime, ctx: CommandContext
) -> CommandResult:
    """CANCELLED, then every entry fee and bid fee refunded (TDD §5.3, PRD §4.6), in this transaction.
    `bids_used` / `spent_santim` stay (they never go down). B18a: no token is given back (paid bids only).
    B21f (plan D3): decided at `at`, the drop's time (`_drop_time`, from `apply_command`; the same decision as
    the raw clock, the floor being before the deadline), written as the audit row's `cancelledAt`: never
    before the last bid. It moves no floor (the drop has ended). `endedAt` keeps the audit row's own time
    (plan §0)."""
    await mark_cancelled(conn, drop.id, ctx.reason, at)
    refunds = await _refund_drop(conn, drop.id, with_bids=True)
    payload: dict[str, JsonValue] = {
        "type": "cancelled",
        "dropId": str(drop.id),
        "seq": drop.last_seq,
        "reason": ctx.reason,
    }
    await enqueue(conn, drop_topic(drop.id), payload)
    await enqueue(conn, DROPS_TOPIC, {"type": "drop.cancelled", "dropId": str(drop.id)})
    data = {
        "fromStatus": drop.status,
        "registrations": refunds.registrations,
        "refunds": refunds.refunds,
        "refundedSantim": refunds.refunded_santim,
        "tokenBidsSkipped": refunds.token_bids_skipped,  # B18a: why some bids have no refund
        "cancelledAt": iso_ms(at),  # B21f: the drop's time
    }
    return CommandResult("CANCELLED", "drop.cancelled", data, refunds)


# ------------------------------------------------------------------ B25: the admin's postpone (two admins)
def postpone_problem(status: str, start_at: datetime, now: datetime) -> ProblemError | None:
    """409 `INVALID_STATE` when a postpone doesn't apply now (ADR-013's amendment): only a SCHEDULED drop
    whose start hasn't come (`now` the raw DB clock, plan D11: a drop past its start is the engine's to start,
    even late). Else None; the new start's own rules are `drops.check_postpone_start` (422)."""
    if status != "SCHEDULED":
        return ProblemError(ErrorCode.INVALID_STATE, 409, "only a SCHEDULED drop can be postponed")
    if to_ms(now) >= to_ms(start_at):
        return ProblemError(
            ErrorCode.INVALID_STATE,
            409,
            "the start time has passed: the drop is starting, it can't be postponed",
        )
    return None


async def postpone(
    conn: AsyncConnection, drop: DropForLifecycle, now: datetime, start_at: datetime
) -> CommandResult:
    """Apply an approved postpone (B25, ADR-020 §5) to `drop` (locked by `lock`; `now` read after the drop and
    approval locks, the raw DB clock). Checked again here: SCHEDULED, its start not come (409), and the new
    start (422: later than the current one, admin create's schedule rules); a refusal rolls the caller's
    transaction back and leaves the request PENDING. Then the drop stays SCHEDULED at `start_at`, its first
    start kept, the funding gate settled (the owner, 1 Dec 2026), and outbox `postponed` with the new start.
    **No money moves**: no ledger row, no registration or wallet touched (entries carry over, O6). No event
    on the `drops` topic: the worker reads `drop.postponed` as the funding gate's refund notice; the caller
    writes the registrants' notices in this transaction (`notifications.postpone_notices`). The engine needs
    nothing: a timer armed for the old start finds it not due under this row's lock and re-arms at the new
    one, and the genesis is computed at the start from the stored start (`_genesis`)."""
    problem = postpone_problem(drop.status, drop.start_at, now)
    if problem is not None:
        raise problem
    check_postpone_start(drop.start_at, drop.registration_opens_at, start_at, now)
    first = await move_start(conn, drop.id, start_at, now)
    payload: dict[str, JsonValue] = {
        "type": "postponed",
        "dropId": str(drop.id),
        "seq": drop.last_seq,
        "startAt": iso_ms(start_at),
        "postponedFromStartAt": iso_ms(first),
    }
    await enqueue(conn, drop_topic(drop.id), payload)
    data = {
        "previousStartAt": iso_ms(drop.start_at),
        "startAt": iso_ms(start_at),
        "postponedFromStartAt": iso_ms(first),
        "fundingGateSettled": drop.funding_checked_at is None,  # B25: this postpone settled it
    }
    return CommandResult("SCHEDULED", "drop.rescheduled", data)

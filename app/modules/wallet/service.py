"""Debit, credit and spend: the only code that moves money (TDD §3.4, §4, §5.2, §5.5).

All run **inside the caller's transaction** (`async with tx() as conn`) and never commit. They:
1. lock the wallet row `FOR UPDATE` (lock order: drop → registration → **wallet** → spend_counters);
2. return the stored entry if `(user_id, idem_key)` was already booked with the same booking (a replay
   writes nothing); a different booking under the same key is a programming error;
3. check never-negative (`INSUFFICIENT_FUNDS` + `shortfallSantim`) or the cap (`BALANCE_CAP`);
4. insert one ledger row with before/after and `wallet_version`, and update the `wallets` projection.

**Bids and entry fees go through `spend()`**: wallet lock and balance check, then `limits.charge_counters`,
then the ledger row (B06 order), in one savepoint. Every rejection (INSUFFICIENT_FUNDS, LIMIT_REACHED_*) is
raised before anything is written, and the savepoint covers the rest, so a caller that catches it and commits
(e.g. a rejected `bid_attempts` row) never charges the user; a replay skips the counters, so a retry never
counts twice. Plain `debit()` is for flows without spend limits (admin adjustments).

Refunds (`REVERSAL_TYPES`) must name the debit they give back (`reverses=`): same user, same
amount, matching type, at most once (UNIQUE in the DB). Derive ledger keys on the server
(`bid:<bid_id>`, `entry:<drop_id>`, `refund:<entry_id>`), never from a client's Idempotency-Key.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Final

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.money import BALANCE_CAP_SANTIM, BALANCE_HARD_CEILING_SANTIM, Santim, require_int
from app.modules.limits.interface import (
    EffectiveLimits,
    SpendSnapshot,
    charge_counters,
    give_back_counters,
)
from app.modules.wallet import repo
from app.shared.errors import ErrorCode, ProblemError
from app.shared.ids import uuid7
from app.shared.logging import get_logger

log = get_logger(__name__)


class LedgerType(StrEnum):
    """Mirrors `contracts/openapi.yaml#/components/schemas/LedgerEntry/type` and the DB CHECK."""

    TOPUP_CREDIT = "TOPUP_CREDIT"
    ENTRY_FEE_DEBIT = "ENTRY_FEE_DEBIT"
    ENTRY_FEE_REFUND = "ENTRY_FEE_REFUND"
    BID_DEBIT = "BID_DEBIT"
    DROP_CANCEL_REFUND = "DROP_CANCEL_REFUND"
    DISPUTE_REFUND = "DISPUTE_REFUND"
    ADMIN_ADJUSTMENT = "ADMIN_ADJUSTMENT"
    TEST_CREDIT = "TEST_CREDIT"


class RefType(StrEnum):
    TOPUP_ORDER = "TOPUP_ORDER"
    BID = "BID"
    REGISTRATION = "REGISTRATION"  # ref_id = drop_id (registrations have a composite key; plan K3)
    DISPUTE = "DISPUTE"
    ADMIN = "ADMIN"
    TEST = "TEST"


DEBIT_TYPES: Final = frozenset(
    {
        LedgerType.BID_DEBIT,
        LedgerType.ENTRY_FEE_DEBIT,
        LedgerType.ADMIN_ADJUSTMENT,
    }
)
CREDIT_TYPES: Final = frozenset(
    {
        LedgerType.TOPUP_CREDIT,
        LedgerType.ENTRY_FEE_REFUND,
        LedgerType.DROP_CANCEL_REFUND,
        LedgerType.DISPUTE_REFUND,
        LedgerType.ADMIN_ADJUSTMENT,
        LedgerType.TEST_CREDIT,
    }
)
SPEND_TYPES: Final = frozenset({LedgerType.BID_DEBIT, LedgerType.ENTRY_FEE_DEBIT})  # count toward limits
# New money is capped at ETB 1,000. Refunds/reversals give back money the user already had, so they may
# exceed it, up to the ETB 2,000 hard ceiling (plan K1).
CAPPED_CREDIT_TYPES: Final = frozenset(
    {LedgerType.TOPUP_CREDIT, LedgerType.TEST_CREDIT, LedgerType.ADMIN_ADJUSTMENT}
)
# reversal type → the debit types it may give back
REVERSAL_TYPES: Final[dict[LedgerType, frozenset[LedgerType]]] = {
    LedgerType.ENTRY_FEE_REFUND: frozenset({LedgerType.ENTRY_FEE_DEBIT}),
    LedgerType.DROP_CANCEL_REFUND: frozenset({LedgerType.BID_DEBIT}),
    LedgerType.DISPUTE_REFUND: frozenset({LedgerType.BID_DEBIT, LedgerType.ENTRY_FEE_DEBIT}),
}
# The ref each type must carry (mirrors the DB CHECK).
REF_FOR_TYPE: Final[dict[LedgerType, RefType]] = {
    LedgerType.BID_DEBIT: RefType.BID,
    LedgerType.DROP_CANCEL_REFUND: RefType.BID,
    LedgerType.ENTRY_FEE_DEBIT: RefType.REGISTRATION,
    LedgerType.ENTRY_FEE_REFUND: RefType.REGISTRATION,
    LedgerType.TOPUP_CREDIT: RefType.TOPUP_ORDER,
    LedgerType.DISPUTE_REFUND: RefType.DISPUTE,
    LedgerType.ADMIN_ADJUSTMENT: RefType.ADMIN,
    LedgerType.TEST_CREDIT: RefType.TEST,
}

IDEM_KEY_MAX_LEN: Final = 200


class LedgerIdempotencyError(Exception):
    """The idempotency key was already used for a different booking. A caller bug, never a user error."""


@dataclass(frozen=True, slots=True)
class LedgerEntry:
    id: uuid.UUID
    user_id: uuid.UUID
    type: LedgerType
    amount_santim: Santim  # signed
    balance_before_santim: Santim
    balance_after_santim: Santim
    ref_type: RefType
    ref_id: uuid.UUID
    idempotency_key: str
    wallet_version: int  # wallets.version after this entry (1, 2, 3 … per user)
    reverses_entry_id: uuid.UUID | None
    created_at: datetime
    replayed: bool = False  # True when this call found the entry already booked and wrote nothing


@dataclass(frozen=True, slots=True)
class SpendResult:
    entry: LedgerEntry
    limits: SpendSnapshot | None  # None on a replay (counters were charged the first time)


def _entry_from_row(row: dict[str, Any], *, replayed: bool) -> LedgerEntry:
    return LedgerEntry(
        id=row["id"],
        user_id=row["user_id"],
        type=LedgerType(row["type"]),
        amount_santim=Santim(int(row["amount_santim"])),
        balance_before_santim=Santim(int(row["balance_before_santim"])),
        balance_after_santim=Santim(int(row["balance_after_santim"])),
        ref_type=RefType(row["ref_type"]),
        ref_id=row["ref_id"],
        idempotency_key=row["idempotency_key"],
        wallet_version=int(row["wallet_version"]),
        reverses_entry_id=row["reverses_entry_id"],
        created_at=row["created_at"],
        replayed=replayed,
    )


def _validate(
    amount: object, type_: LedgerType, ref_type: RefType, allowed: frozenset[LedgerType], idem_key: str
) -> tuple[int, LedgerType, RefType]:
    value = require_int(amount, "amount")
    if value <= 0:
        raise ValueError("amount must be > 0 santim (the sign comes from debit/credit)")
    t, r = LedgerType(type_), RefType(ref_type)
    if t not in allowed:
        raise ValueError(f"{t} is not allowed here")
    if REF_FOR_TYPE[t] is not r:
        raise ValueError(f"{t} must reference {REF_FOR_TYPE[t]}, got {r}")
    if type(idem_key) is not str or not 1 <= len(idem_key) <= IDEM_KEY_MAX_LEN:
        raise ValueError(f"idem_key must be a str of 1..{IDEM_KEY_MAX_LEN} characters")
    return value, t, r


async def _replay(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    idem_key: str,
    *,
    type_: LedgerType,
    signed_amount: int,
    ref_type: RefType,
    ref_id: uuid.UUID,
    reverses: uuid.UUID | None = None,
) -> LedgerEntry | None:
    """The stored entry for this key (checked under the wallet lock, so no race), or None."""
    row = await repo.find_entry(conn, user_id, idem_key)
    if row is None:
        return None
    entry = _entry_from_row(row, replayed=True)
    stored = (entry.type, entry.amount_santim, entry.ref_type, entry.ref_id, entry.reverses_entry_id)
    if stored != (type_, signed_amount, ref_type, ref_id, reverses):
        raise LedgerIdempotencyError(
            f"idempotency key already used for {entry.type} {entry.amount_santim} {entry.ref_type}"
        )
    return entry


async def _book(
    conn: AsyncConnection,
    *,
    user_id: uuid.UUID,
    type_: LedgerType,
    signed_amount: int,
    before: int,
    version: int,
    ref_type: RefType,
    ref_id: uuid.UUID,
    idem_key: str,
    reverses: uuid.UUID | None = None,
) -> LedgerEntry:
    after = before + signed_amount
    new_version = version + 1
    entry_id = uuid7()
    created_at = await repo.insert_entry(
        conn,
        entry_id=entry_id,
        user_id=user_id,
        type_=type_.value,
        amount=signed_amount,
        before=before,
        after=after,
        ref_type=ref_type.value,
        ref_id=ref_id,
        idem_key=idem_key,
        wallet_version=new_version,
        reverses_entry_id=reverses,
    )
    await repo.set_balance(conn, user_id, after, new_version)
    return LedgerEntry(
        id=entry_id,
        user_id=user_id,
        type=type_,
        amount_santim=Santim(signed_amount),
        balance_before_santim=Santim(before),
        balance_after_santim=Santim(after),
        ref_type=ref_type,
        ref_id=ref_id,
        idempotency_key=idem_key,
        wallet_version=new_version,
        reverses_entry_id=reverses,
        created_at=created_at,
    )


async def debit(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    amount: Santim,
    type_: LedgerType,
    ref_type: RefType,
    ref_id: uuid.UUID,
    idem_key: str,
) -> LedgerEntry:
    """Take `amount` (> 0) santim from the wallet. `INSUFFICIENT_FUNDS` (409, `shortfallSantim`) if short.

    BID_DEBIT / ENTRY_FEE_DEBIT are refused here (ValueError): book them with `spend()`, which also charges
    the spend limits and runs in a savepoint (so a FLAG_OFF / LIMIT_REACHED leaves the caller's tx usable).
    """
    if LedgerType(type_) in SPEND_TYPES:
        raise ValueError(f"{type_} must be booked with spend(), which charges the spend limits")
    return await _debit(conn, user_id, amount, type_, ref_type, ref_id, idem_key)


@dataclass(frozen=True, slots=True)
class _DebitPlan:
    """A debit checked under the wallet lock and not booked yet."""

    value: int
    type_: LedgerType
    ref_type: RefType
    current: int
    version: int


async def _plan_debit(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    amount: Santim,
    type_: LedgerType,
    ref_type: RefType,
    ref_id: uuid.UUID,
    idem_key: str,
    *,
    fresh_key: bool = False,
    wallet_wait_ms: int | None = None,
) -> _DebitPlan | LedgerEntry:
    """Lock the wallet, return the stored entry on a replay, else check the balance (INSUFFICIENT_FUNDS)."""
    value, type_, ref_type = _validate(amount, type_, ref_type, DEBIT_TYPES, idem_key)
    locked = await repo.lock_wallet(conn, user_id, wait_ms=wallet_wait_ms)
    if locked is not None and not fresh_key:
        replay = await _replay(
            conn, user_id, idem_key, type_=type_, signed_amount=-value, ref_type=ref_type, ref_id=ref_id
        )
        if replay is not None:
            return replay
    current, version = locked or (0, 0)
    if current < value:
        raise ProblemError(ErrorCode.INSUFFICIENT_FUNDS, 409, shortfallSantim=value - current)
    return _DebitPlan(value, type_, ref_type, current, version)


async def _book_debit(
    conn: AsyncConnection, user_id: uuid.UUID, plan: _DebitPlan, ref_id: uuid.UUID, idem_key: str
) -> LedgerEntry:
    return await _book(
        conn,
        user_id=user_id,
        type_=plan.type_,
        signed_amount=-plan.value,
        before=plan.current,
        version=plan.version,
        ref_type=plan.ref_type,
        ref_id=ref_id,
        idem_key=idem_key,
    )


async def _debit(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    amount: Santim,
    type_: LedgerType,
    ref_type: RefType,
    ref_id: uuid.UUID,
    idem_key: str,
) -> LedgerEntry:
    plan = await _plan_debit(conn, user_id, amount, type_, ref_type, ref_id, idem_key)
    if isinstance(plan, LedgerEntry):
        return plan
    return await _book_debit(conn, user_id, plan, ref_id, idem_key)


async def spend(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    amount: Santim,
    type_: LedgerType,
    ref_type: RefType,
    ref_id: uuid.UUID,
    idem_key: str,
    now: datetime,
    *,
    limits: EffectiveLimits | None = None,
    savepoint: bool = True,
    fresh_key: bool = False,
    wallet_wait_ms: int | None = None,
    safer_play: bool = True,
) -> SpendResult:
    """Debit a bid or entry fee **and** charge the spend limits, atomically (one savepoint).

    `now` must be `db_now(conn)` read in this transaction. On INSUFFICIENT_FUNDS or LIMIT_REACHED_* the
    savepoint is rolled back before the error propagates, so nothing of this call survives even if the
    caller commits. A replay returns the stored entry and does not charge the counters again.

    `wallet_wait_ms` (B09c, R13 = A) bounds the wait for the wallet alone, for callers that hold a drop:
    0 never waits (`NOWAIT`, no extra round trip: the bid), n > 0 waits at most n ms in all however many
    writers queue on the wallet (one extra round trip: the join). A miss raises `WalletBusyError` (503 +
    `Retry-After`) and leaves the transaction aborted; with `savepoint=True`, only the savepoint is rolled
    back (B09l). None waits as the transaction's `lock_timeout` allows.

    The bid path (B06) keeps round trips out of its locked transaction with three options:
    - `limits`: the effective limits it already read (`limits.read_for_bid(...).effective(now)`);
    - `savepoint=False`: no savepoint (two round trips). Every refusal (INSUFFICIENT_FUNDS, LIMIT_REACHED_*)
      is raised before anything is written (the counters are charged, and given back on a breach, before the
      ledger row), so no ProblemError leaves a partial booking. A database error aborts the PostgreSQL
      transaction, so it can't be committed either. Still meant for the bid transaction, which rolls back on
      any error;
    - `fresh_key=True`: only for `BID_DEBIT` with the key `bid:<ref_id>`, where `ref_id` was made in this
      transaction (a uuid7), so it can't have been booked: no replay lookup. If it somehow had been, the
      insert fails on UNIQUE `(user_id, idempotency_key)` (an error, never a second charge).

    `safer_play` (B20c, ADR-021 §3): the `SAFER_PLAY_ENABLED` setting, which the join and the bid pass from
    their routers. False: the spend is counted the same, and no limit refuses it (`limits.charge_counters`).
    """
    if LedgerType(type_) not in SPEND_TYPES:
        raise ValueError(f"{type_} is not a spend type (use debit())")
    if fresh_key and (LedgerType(type_) is not LedgerType.BID_DEBIT or idem_key != f"bid:{ref_id}"):
        raise ValueError(
            "fresh_key is only for BID_DEBIT keyed bid:<ref_id> (an id made in this transaction)"
        )
    if wallet_wait_ms is not None and (type(wallet_wait_ms) is not int or not 0 <= wallet_wait_ms <= 60_000):
        raise ValueError("wallet_wait_ms must be an int between 0 and 60000")
    args = (
        conn,
        user_id,
        amount,
        type_,
        ref_type,
        ref_id,
        idem_key,
        now,
        limits,
        fresh_key,
        wallet_wait_ms,
        safer_play,
    )
    if not savepoint:
        return await _spend(*args)
    async with conn.begin_nested():
        return await _spend(*args)


async def _spend(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    amount: Santim,
    type_: LedgerType,
    ref_type: RefType,
    ref_id: uuid.UUID,
    idem_key: str,
    now: datetime,
    limits: EffectiveLimits | None,
    fresh_key: bool,
    wallet_wait_ms: int | None,
    safer_play: bool,
) -> SpendResult:
    plan = await _plan_debit(
        conn,
        user_id,
        amount,
        type_,
        ref_type,
        ref_id,
        idem_key,
        fresh_key=fresh_key,
        wallet_wait_ms=wallet_wait_ms,
    )
    if isinstance(plan, LedgerEntry):  # a replay: booked (and counted) the first time
        return SpendResult(plan, None)
    # B06: the counters before the ledger row, so every refusal (INSUFFICIENT_FUNDS above, LIMIT_REACHED_*
    # here, which gives its charge back) is raised before anything is written
    snapshot = await charge_counters(
        conn, user_id, Santim(int(amount)), now, limits=limits, safer_play=safer_play
    )
    entry = await _book_debit(conn, user_id, plan, ref_id, idem_key)
    return SpendResult(entry, snapshot)


def _cap_for(type_: LedgerType) -> int:
    return BALANCE_CAP_SANTIM if type_ in CAPPED_CREDIT_TYPES else BALANCE_HARD_CEILING_SANTIM


async def _check_reversal(
    conn: AsyncConnection, user_id: uuid.UUID, type_: LedgerType, value: int, reverses: uuid.UUID | None
) -> None:
    allowed = REVERSAL_TYPES.get(type_)
    if allowed is None:
        if reverses is not None:
            raise ValueError(f"{type_} does not reverse a debit")
        return
    if reverses is None:
        raise ValueError(f"{type_} must name the debit it reverses (reverses=)")
    original = await repo.get_entry(conn, reverses)
    if original is None or original["user_id"] != user_id:
        raise ValueError("reversed entry not found for this user")
    if LedgerType(original["type"]) not in allowed:
        raise ValueError(f"{type_} cannot reverse a {original['type']}")
    if int(original["amount_santim"]) != -value:
        raise ValueError("a reversal must give back exactly the debited amount")


async def credit(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    amount: Santim,
    type_: LedgerType,
    ref_type: RefType,
    ref_id: uuid.UUID,
    idem_key: str,
    *,
    reverses: uuid.UUID | None = None,
) -> LedgerEntry:
    """Add `amount` (> 0) santim. `BALANCE_CAP` (409) if it would pass the cap; nothing is written then.

    Refund/reversal types must pass `reverses=` (the debit's ledger id) and its exact amount.
    """
    value, type_, ref_type = _validate(amount, type_, ref_type, CREDIT_TYPES, idem_key)
    await _check_reversal(conn, user_id, type_, value, reverses)
    cap = _cap_for(type_)
    locked = await repo.lock_wallet(conn, user_id)
    if locked is None:
        if value > cap:  # reject before creating the wallet row, so a rejection writes nothing at all
            raise ProblemError(ErrorCode.BALANCE_CAP, 409)
        await repo.create_wallet(conn, user_id)
        locked = await repo.lock_wallet(conn, user_id)
        if locked is None:  # pragma: no cover - the row was just created (or by a concurrent tx)
            raise RuntimeError("wallet row missing after insert")
    balance, version = locked
    replay = await _replay(
        conn,
        user_id,
        idem_key,
        type_=type_,
        signed_amount=value,
        ref_type=ref_type,
        ref_id=ref_id,
        reverses=reverses,
    )
    if replay is not None:
        return replay
    if balance + value > cap:
        raise ProblemError(ErrorCode.BALANCE_CAP, 409)
    return await _book(
        conn,
        user_id=user_id,
        type_=type_,
        signed_amount=value,
        before=balance,
        version=version,
        ref_type=ref_type,
        ref_id=ref_id,
        idem_key=idem_key,
        reverses=reverses,
    )


async def demo_credit(
    conn: AsyncConnection, user_id: uuid.UUID, amount: Santim, *, ref_id: uuid.UUID, idem_key: str
) -> LedgerEntry:
    """Demo money (B16a, ADR-018 Decision 7): a `TEST_CREDIT` (ref `TEST`), "Demo money" in the history, under
    the ETB 1,000 cap (`BALANCE_CAP`, 409). Idempotent on `idem_key`, which the caller derives on the server:
    sign-up's `signup:demo-credit` (ref the user: once per account), an admin's `test-credit:<ref>` (a fresh
    ref; the admin's Idempotency-Key store makes it once per key).

    The database refuses `TEST_CREDIT` outside dev, test and staging (0001's guard, fail closed). That refusal
    is 409 `FLAG_OFF`, with the transaction aborted, so nothing of the caller's transaction can commit.
    Callers check `Settings.demo_money` first: a refusal here means the database and `DROP_ENV` disagree,
    which start-up refuses (`assert_deployment_env`)."""
    try:
        return await credit(conn, user_id, amount, LedgerType.TEST_CREDIT, RefType.TEST, ref_id, idem_key)
    except DBAPIError as exc:
        if repo.is_demo_money_refusal(exc):
            raise ProblemError(ErrorCode.FLAG_OFF, 409, "demo money isn't allowed here") from None
        raise


# Refunds of a spend: the debit types `spend()` books, and the refund type that gives each back (B07).
SPEND_REFUNDS: Final[dict[LedgerType, LedgerType]] = {
    LedgerType.ENTRY_FEE_REFUND: LedgerType.ENTRY_FEE_DEBIT,
    LedgerType.DROP_CANCEL_REFUND: LedgerType.BID_DEBIT,
}


async def refund_spend(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    amount: Santim,
    type_: LedgerType,
    ref_type: RefType,
    ref_id: uuid.UUID,
    idem_key: str,
    *,
    reverses: uuid.UUID,
    charged_at: datetime,
) -> LedgerEntry:
    """Give back a bid or entry fee (B07: a cancel; the funding gate's postpone did too until B25a removed
    it): the refund credit naming its debit
    (`reverses=`, same user, exact amount: checked here and by the 0002 trigger) **and** the spend-limit room
    that debit used (plan D4: `limits.give_back_counters` on the day and month of `charged_at`, the `now` the
    charge used). A replay (this debit was already refunded under this key) books nothing and gives nothing
    back twice. Refunds may pass the ETB 1,000 cap (plan K1) and are never flag-gated (ADR-009).

    No savepoint: call it in a transaction that rolls back on any error raised here (the lifecycle's cancel is
    all or nothing)."""
    if LedgerType(type_) not in SPEND_REFUNDS:
        raise ValueError(f"{type_} is not the refund of a spend")
    entry = await credit(conn, user_id, amount, type_, ref_type, ref_id, idem_key, reverses=reverses)
    if not entry.replayed:
        await give_back_counters(conn, user_id, Santim(int(amount)), charged_at)
    return entry


async def lock_for_update(conn: AsyncConnection, user_id: uuid.UUID) -> Santim:
    """Lock the user's wallet (creating an empty one if needed) and return its balance (B09).

    For a transaction that must lock rows which come **after** the wallet in the lock order before it books
    (wallet → topup_orders, ADR-015): take this first, then `credit` / `debit` re-lock it.
    """
    locked = await repo.lock_wallet(conn, user_id)
    if locked is None:
        await repo.create_wallet(conn, user_id)
        locked = await repo.lock_wallet(conn, user_id)
        if locked is None:  # pragma: no cover - the row was just created (or by a concurrent tx)
            raise RuntimeError("wallet row missing after insert")
    return Santim(locked[0])


async def entry_for_key(conn: AsyncConnection, user_id: uuid.UUID, idem_key: str) -> LedgerEntry | None:
    """The entry booked under this ledger key, if any (no lock)."""
    row = await repo.find_entry(conn, user_id, idem_key)
    return None if row is None else _entry_from_row(row, replayed=False)


LEDGER_PAGE_SIZE: Final = 50
NEWEST: Final = 2**31 - 1  # above any wallet_version (int4)


@dataclass(frozen=True, slots=True)
class LedgerLine:
    """One line of the history (B24): the entry and what it is about. A line is about its own ref; a refund is
    about the debit it gives back. The page statement (`repo._PAGE_HEAD`) builds `reference`."""

    id: uuid.UUID
    type: LedgerType
    amount_santim: Santim  # signed
    balance_after_santim: Santim
    created_at: datetime
    wallet_version: int
    reference: str
    drop_id: uuid.UUID | None  # the drop of a bid or an entry fee (and of their refunds)
    drop_code: str | None
    product_name: str | None
    bid_number: int | None  # the bid's (1-10)


def _line_from_row(row: dict[str, Any]) -> LedgerLine:
    if row["reference"] is None:
        # a ref without its (own) bid or drop, or a dispute refund of another user's debit: only with the
        # guards off, and the invariants report it. A 500, not a made-up reference; the id is for support.
        log.error("wallet.ledger_line_unreadable", entry_id=str(row["id"]), type=str(row["type"]))
        raise RuntimeError("a ledger line without its reference")
    return LedgerLine(
        id=row["id"],
        type=LedgerType(row["type"]),
        amount_santim=Santim(int(row["amount_santim"])),
        balance_after_santim=Santim(int(row["balance_after_santim"])),
        created_at=row["created_at"],
        wallet_version=int(row["wallet_version"]),
        reference=str(row["reference"]),
        drop_id=row["drop_id"],
        drop_code=row["drop_code"],
        product_name=row["product_name"],
        bid_number=None if row["bid_number"] is None else int(row["bid_number"]),
    )


async def ledger_page(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    *,
    before_version: int = NEWEST,
    limit: int = LEDGER_PAGE_SIZE,
    types: Collection[LedgerType] | None = None,
    prefix: str | None = None,
) -> tuple[list[LedgerLine], int | None]:
    """A page of the user's own lines, newest first by `wallet_version` (stable while new entries arrive), and
    the version to pass as `before_version` for the next page (None on the last).

    `types` keeps those types only (`?group=`); `prefix` (upper case, `ledger_labels.reference_prefix`) keeps
    the lines whose reference starts with it (`?q=`). Both page on the same versions: nothing is skipped or
    repeated."""
    rows = await repo.ledger_page(
        conn,
        user_id,
        before_version,
        limit + 1,
        types=None if types is None else tuple(sorted(LedgerType(t).value for t in types)),
        prefix=prefix,
    )
    lines = [_line_from_row(row) for row in rows[:limit]]
    return lines, lines[-1].wallet_version if len(rows) > limit else None


async def get_balance(conn: AsyncConnection, user_id: uuid.UUID) -> Santim:
    """Current balance (no lock; for display). 0 if the user has no wallet yet."""
    return Santim(await repo.read_balance(conn, user_id))


# ---------------------------------------------------------------- B10: refund notices (read only)
async def drop_refunds(
    conn: AsyncConnection,
    drop_id: uuid.UUID,
    user_ids: Collection[uuid.UUID],
    bid_ids: Collection[uuid.UUID] = (),
) -> dict[uuid.UUID, Santim]:
    """Σ `ENTRY_FEE_REFUND` (ref the drop) + `DROP_CANCEL_REFUND` (ref one of `bid_ids`, the drop's bids) per
    user: what "ETB X is back in your balance" says. Users with nothing refunded are left out."""
    if not user_ids:
        return {}
    found = await repo.drop_refunds(conn, drop_id, sorted(set(user_ids)), sorted(set(bid_ids)))
    return {user: Santim(santim) for user, santim in found.items()}

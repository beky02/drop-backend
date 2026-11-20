"""Debit and credit: the only code that moves money (TDD §3.4, §4, §5.2, §5.5).

Both run **inside the caller's transaction** (`async with tx() as conn`) and never commit. They:
1. lock the wallet row `FOR UPDATE` (lock order: drop → registration → **wallet** → spend_counters);
2. return the stored entry if `(user_id, idem_key)` was already booked with the same type/amount/ref
   (a replay writes nothing); a different booking under the same key is a programming error;
3. check never-negative (`INSUFFICIENT_FUNDS` + `shortfallSantim`) or the cap (`BALANCE_CAP`);
4. insert one ledger row with before/after and update the `wallets` projection in the same transaction.

A `ProblemError` leaves nothing behind once the caller's transaction rolls back (it always does: the error
propagates out of `tx()`). Spend limits are separate: call `limits.charge_counters` after a debit.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.money import BALANCE_CAP_SANTIM, BALANCE_HARD_CEILING_SANTIM, Santim, require_int
from app.modules.wallet import repo
from app.shared.errors import ErrorCode, ProblemError
from app.shared.ids import uuid7


class LedgerType(StrEnum):
    """Mirrors `contracts/openapi.yaml#/components/schemas/LedgerEntry/type` and the DB CHECK."""

    TOPUP_CREDIT = "TOPUP_CREDIT"
    ENTRY_FEE_DEBIT = "ENTRY_FEE_DEBIT"
    ENTRY_FEE_REFUND = "ENTRY_FEE_REFUND"
    BID_DEBIT = "BID_DEBIT"
    DROP_CANCEL_REFUND = "DROP_CANCEL_REFUND"
    DISPUTE_REFUND = "DISPUTE_REFUND"
    RETURN_TO_TELEBIRR_DEBIT = "RETURN_TO_TELEBIRR_DEBIT"
    RETURN_REVERSAL = "RETURN_REVERSAL"
    ADMIN_ADJUSTMENT = "ADMIN_ADJUSTMENT"
    TEST_CREDIT = "TEST_CREDIT"


class RefType(StrEnum):
    TOPUP_ORDER = "TOPUP_ORDER"
    BID = "BID"
    DROP = "DROP"
    REGISTRATION = "REGISTRATION"  # ref_id = drop_id (registrations have a composite key; plan K3)
    DISPUTE = "DISPUTE"
    RETURN = "RETURN"
    ADMIN = "ADMIN"
    TEST = "TEST"


DEBIT_TYPES: Final = frozenset(
    {
        LedgerType.BID_DEBIT,
        LedgerType.ENTRY_FEE_DEBIT,
        LedgerType.RETURN_TO_TELEBIRR_DEBIT,
        LedgerType.ADMIN_ADJUSTMENT,
    }
)
CREDIT_TYPES: Final = frozenset(
    {
        LedgerType.TOPUP_CREDIT,
        LedgerType.ENTRY_FEE_REFUND,
        LedgerType.DROP_CANCEL_REFUND,
        LedgerType.DISPUTE_REFUND,
        LedgerType.RETURN_REVERSAL,
        LedgerType.ADMIN_ADJUSTMENT,
        LedgerType.TEST_CREDIT,
    }
)
# New money is capped at ETB 1,000. Refunds/reversals give back money the user already had, so they may
# exceed it, up to the ETB 2,000 hard ceiling (plan K1).
CAPPED_CREDIT_TYPES: Final = frozenset(
    {LedgerType.TOPUP_CREDIT, LedgerType.TEST_CREDIT, LedgerType.ADMIN_ADJUSTMENT}
)

IDEM_KEY_MAX_LEN: Final = 200


class LedgerIdempotencyConflict(Exception):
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
    created_at: datetime
    replayed: bool = False  # True when this call found the entry already booked and wrote nothing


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
        created_at=row["created_at"],
        replayed=replayed,
    )


def _validate(amount: object, type_: LedgerType, allowed: frozenset[LedgerType], idem_key: str) -> int:
    value = require_int(amount, "amount")
    if value <= 0:
        raise ValueError("amount must be > 0 santim (the sign comes from debit/credit)")
    if LedgerType(type_) not in allowed:
        raise ValueError(f"{type_} is not allowed here")
    if type(idem_key) is not str or not 1 <= len(idem_key) <= IDEM_KEY_MAX_LEN:
        raise ValueError(f"idem_key must be a str of 1..{IDEM_KEY_MAX_LEN} characters")
    return value


async def _replay(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    idem_key: str,
    *,
    type_: LedgerType,
    signed_amount: int,
    ref_type: RefType,
    ref_id: uuid.UUID,
) -> LedgerEntry | None:
    """The stored entry for this key (checked under the wallet lock, so no race), or None."""
    row = await repo.find_entry(conn, user_id, idem_key)
    if row is None:
        return None
    entry = _entry_from_row(row, replayed=True)
    if (entry.type, entry.amount_santim, entry.ref_type, entry.ref_id) != (
        type_,
        signed_amount,
        ref_type,
        ref_id,
    ):
        raise LedgerIdempotencyConflict(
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
    ref_type: RefType,
    ref_id: uuid.UUID,
    idem_key: str,
) -> LedgerEntry:
    after = before + signed_amount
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
    )
    await repo.set_balance(conn, user_id, after)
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
    """Take `amount` (> 0) santim from the wallet. `INSUFFICIENT_FUNDS` (409, `shortfallSantim`) if short."""
    value = _validate(amount, type_, DEBIT_TYPES, idem_key)
    type_, ref_type = LedgerType(type_), RefType(ref_type)
    balance = await repo.lock_wallet(conn, user_id)
    if balance is not None:
        replay = await _replay(
            conn, user_id, idem_key, type_=type_, signed_amount=-value, ref_type=ref_type, ref_id=ref_id
        )
        if replay is not None:
            return replay
    current = balance or 0
    if current < value:
        raise ProblemError(ErrorCode.INSUFFICIENT_FUNDS, 409, shortfallSantim=value - current)
    return await _book(
        conn,
        user_id=user_id,
        type_=type_,
        signed_amount=-value,
        before=current,
        ref_type=ref_type,
        ref_id=ref_id,
        idem_key=idem_key,
    )


def _cap_for(type_: LedgerType) -> int:
    return BALANCE_CAP_SANTIM if type_ in CAPPED_CREDIT_TYPES else BALANCE_HARD_CEILING_SANTIM


async def credit(
    conn: AsyncConnection,
    user_id: uuid.UUID,
    amount: Santim,
    type_: LedgerType,
    ref_type: RefType,
    ref_id: uuid.UUID,
    idem_key: str,
) -> LedgerEntry:
    """Add `amount` (> 0) santim. `BALANCE_CAP` (409) if it would pass the cap; nothing is written then."""
    value = _validate(amount, type_, CREDIT_TYPES, idem_key)
    type_, ref_type = LedgerType(type_), RefType(ref_type)
    cap = _cap_for(type_)
    balance = await repo.lock_wallet(conn, user_id)
    if balance is None:
        if value > cap:  # reject before creating the wallet row, so a rejection writes nothing at all
            raise ProblemError(ErrorCode.BALANCE_CAP, 409)
        await repo.create_wallet(conn, user_id)
        balance = await repo.lock_wallet(conn, user_id)
        if balance is None:  # pragma: no cover - the row was just created (or by a concurrent tx)
            raise RuntimeError("wallet row missing after insert")
    replay = await _replay(
        conn, user_id, idem_key, type_=type_, signed_amount=value, ref_type=ref_type, ref_id=ref_id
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
        ref_type=ref_type,
        ref_id=ref_id,
        idem_key=idem_key,
    )


async def get_balance(conn: AsyncConnection, user_id: uuid.UUID) -> Santim:
    """Current balance (no lock; for display). 0 if the user has no wallet yet."""
    return Santim(await repo.read_balance(conn, user_id))

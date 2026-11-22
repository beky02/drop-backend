"""Return unused balance to telebirr: refunds of the user's own top-ups, newest first (TDD §2.3, ADR-007).

The request's one transaction: key lock → replay → wallet lock → orders lock → `allocate_return` over the
room each order has left → one QUEUED refund **and one debit per order used** (plan D3: a reversal gives
back exactly one debit) → the stored 202. The worker talks to telebirr later (`refunds.py`; plan D14).

Never flag-gated and allowed on a break or exclusion (ADR-009, plan D7): users can always get money back.
Returns don't count toward the spend limits and don't give room back.
"""

from __future__ import annotations

import uuid
from typing import Final

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.money import Santim
from app.core.payments import refundable, return_status
from app.core.refunds import InsufficientRefundable, RefundableTopup, allocate_return
from app.modules.topups import repo
from app.modules.topups.schemas import ReturnAcceptedOut, WalletReturnOut
from app.modules.wallet.interface import LedgerType, RefType, debit, lock_for_update
from app.shared.db import db_now_ms
from app.shared.errors import ErrorCode, ProblemError
from app.shared.idempotency import StoredResponse, lock_key, replay, store
from app.shared.ids import uuid7

RETURN: Final = "RETURN"


def debit_key(refund_id: uuid.UUID) -> str:
    return f"return:{refund_id}"


async def _topups(conn: AsyncConnection, user_id: uuid.UUID) -> list[RefundableTopup]:
    """Credited top-ups, newest first. Refunds under way count as used (not FAILED = committed)."""
    return [
        RefundableTopup(str(r.id), Santim(int(r.amount_santim)), Santim(int(r.committed_santim)))
        for r in await repo.rooms(conn, user_id)
    ]


async def refundable_now(conn: AsyncConnection, user_id: uuid.UUID, balance: Santim) -> Santim:
    """`Wallet.refundableSantim` (unlocked: for display)."""
    return refundable(balance, await _topups(conn, user_id))


async def create_return(
    conn: AsyncConnection, user_id: uuid.UUID, amount: Santim, key: str, req_hash: bytes
) -> StoredResponse:
    await lock_key(conn, user_id, key)
    stored = await replay(conn, user_id, key, req_hash)
    if stored is not None:
        return stored
    balance = await lock_for_update(conn, user_id)
    if amount > balance:
        raise ProblemError(ErrorCode.INSUFFICIENT_FUNDS, 409, shortfallSantim=int(amount) - int(balance))
    await repo.lock_credited_orders(conn, user_id)
    topups = await _topups(conn, user_id)  # after the locks
    try:
        allocations = allocate_return(topups, amount)
    except InsufficientRefundable:
        raise ProblemError(
            ErrorCode.INSUFFICIENT_REFUNDABLE, 409, "more than your top-ups can take back"
        ) from None
    now = await db_now_ms(conn)
    return_id = uuid7()
    await repo.insert_return(conn, return_id, user_id, int(amount), now)
    for order_id, part in allocations:
        refund_id = uuid7()
        await repo.insert_refund(
            conn,
            refund_id=refund_id,
            kind=RETURN,
            return_id=return_id,
            order_id=uuid.UUID(order_id),
            user_id=user_id,
            amount=int(part),
            now=now,
        )
        await debit(
            conn,
            user_id,
            part,
            LedgerType.RETURN_TO_TELEBIRR_DEBIT,
            RefType.RETURN,
            refund_id,
            debit_key(refund_id),
        )
    body = ReturnAcceptedOut(return_id=return_id, status="PENDING").model_dump(mode="json", by_alias=True)
    await store(conn, user_id, key, req_hash, 202, body)
    return StoredResponse(202, body)


async def get_return(conn: AsyncConnection, user_id: uuid.UUID, return_id: uuid.UUID) -> WalletReturnOut:
    row = await repo.user_return(conn, user_id, return_id)
    if row is None:
        raise ProblemError(ErrorCode.NOT_FOUND, 404, "no such return")
    parts = await repo.refunds_of_return(conn, return_id)
    return WalletReturnOut(
        return_id=return_id,
        status=return_status([p.status for p in parts]),
        amount_santim=int(row.amount_santim),
        returned_santim=sum(int(p.amount_santim) for p in parts if p.status == "SUCCEEDED"),
        reversed_santim=sum(int(p.amount_santim) for p in parts if p.reversal_entry_id is not None),
    )

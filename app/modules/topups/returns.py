"""Return unused balance to telebirr: refunds of the user's own top-ups, newest first (TDD §2.3, ADR-007).

The request's one transaction: key lock → replay → wallet lock → the newest 20 returnable orders, locked →
`allocate_return` over the room each has left → one QUEUED refund **and one debit per order used** (plan D3:
a reversal gives back exactly one debit), each written as one batch → the stored 202. The bound and the
batches keep the wallet lock short (review R3). The worker talks to telebirr later (`refunds.py`; plan D14).

Never flag-gated and allowed on a break or exclusion (ADR-009, plan D7): users can always get money back.
Returns don't count toward the spend limits and don't give room back.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any, Final

from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.money import Santim
from app.core.payments import (
    MAX_TOPUPS_PER_RETURN,
    MIN_AMOUNT_SANTIM,
    refundable,
    return_amount_allowed,
    return_status,
)
from app.core.refunds import InsufficientRefundable, RefundableTopup, allocate_return
from app.modules.topups import repo
from app.modules.topups.schemas import ReturnAcceptedOut, WalletReturnOut
from app.modules.wallet.interface import LedgerType, RefType, debit_many, lock_for_update
from app.shared.db import db_now_ms
from app.shared.errors import ErrorCode, ProblemError
from app.shared.idempotency import StoredResponse, lock_key, replay, store
from app.shared.ids import uuid7

RETURN: Final = "RETURN"


def debit_key(refund_id: uuid.UUID) -> str:
    return f"return:{refund_id}"


def _topups(rows: Iterable[Row[Any]]) -> list[RefundableTopup]:
    """Newest first. Refunds under way, and any telebirr once reported paid, count as used."""
    return [
        RefundableTopup(str(r.id), Santim(int(r.amount_santim)), Santim(int(r.committed_santim)))
        for r in rows
    ]


async def refundable_now(conn: AsyncConnection, user_id: uuid.UUID, balance: Santim) -> Santim:
    """`Wallet.refundableSantim` (unlocked: for display): what one return can take."""
    return refundable(balance, _topups(await repo.rooms(conn, user_id, MAX_TOPUPS_PER_RETURN)))


async def create_return(
    conn: AsyncConnection, user_id: uuid.UUID, amount: Santim, key: str, req_hash: bytes
) -> StoredResponse:
    await lock_key(conn, user_id, key)
    stored = await replay(conn, user_id, key, req_hash)
    if stored is not None:
        return stored
    balance = await lock_for_update(conn, user_id)
    if amount >= MIN_AMOUNT_SANTIM and amount > balance:
        raise ProblemError(ErrorCode.INSUFFICIENT_FUNDS, 409, shortfallSantim=int(amount) - int(balance))
    # every change to an order's room takes this wallet's lock first, so the newest 20 can't change under us
    order_ids = [r.id for r in await repo.rooms(conn, user_id, MAX_TOPUPS_PER_RETURN)]
    await repo.lock_orders(conn, order_ids)
    topups = _topups(await repo.rooms_of(conn, order_ids))  # after the locks
    if not return_amount_allowed(amount, refundable(balance, topups)):
        raise ProblemError(
            ErrorCode.VALIDATION, 422, "under 100 santim only exactly the last refundable amount"
        )
    try:
        allocations = allocate_return(topups, amount)
    except InsufficientRefundable:
        raise ProblemError(
            ErrorCode.INSUFFICIENT_REFUNDABLE, 409, "more than your newest 20 top-ups can take back"
        ) from None
    now = await db_now_ms(conn)
    return_id = uuid7()
    parts = [(uuid7(), uuid.UUID(order_id), part) for order_id, part in allocations]
    await repo.insert_return(conn, return_id, user_id, int(amount), now)
    await repo.insert_return_refunds(
        conn,
        return_id=return_id,
        user_id=user_id,
        parts=[(refund_id, order_id, int(part)) for refund_id, order_id, part in parts],
        now=now,
    )
    await debit_many(
        conn,
        user_id,
        LedgerType.RETURN_TO_TELEBIRR_DEBIT,
        RefType.RETURN,
        [(part, refund_id, debit_key(refund_id)) for refund_id, _, part in parts],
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

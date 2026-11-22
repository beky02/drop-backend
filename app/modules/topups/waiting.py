"""Payments that wait for room under the cap (TDD §2.3, ADR-016): PAID, and credited once there is room.

Run by the worker every 10 seconds:

- **No lock until something fits.** Waiting payments and the balance are read unlocked first, so a payment
  that still doesn't fit never holds up the user's bids.
- **Then wallet → orders** (ADR-015), read again under the locks: oldest first, each one that fits, whole.
  WAITING → CREDITED and the credit commit together (0008 checks it), so it is credited once.
- **Never gated**: not by `TOPUP_ENABLED`, a break or an exclusion. telebirr took the money (ADR-009).
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Final

from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.money import Santim
from app.core.payments import credits_that_fit
from app.modules.topups import repo
from app.modules.topups.payments import credit_key
from app.modules.wallet.interface import LedgerType, RefType, credit, get_balance, lock_for_update
from app.shared.db import tx
from app.shared.errors import safe_error_fields
from app.shared.logging import get_logger

log = get_logger(__name__)

BATCH: Final = 8
SWEEP_LIMIT: Final = 200


async def _credit_user(engine: AsyncEngine, user_id: uuid.UUID) -> int:
    async with engine.connect() as conn:
        amounts = [Santim(int(row.amount_santim)) for row in await repo.waiting(conn, user_id)]
        if not credits_that_fit(await get_balance(conn, user_id), amounts):
            return 0  # the wallet stays unlocked
    async with tx(engine) as conn:
        balance = await lock_for_update(conn, user_id)  # wallet → orders (ADR-015)
        orders = await repo.lock_waiting(conn, user_id)
        amounts = [Santim(int(order.amount_santim)) for order in orders]
        picked = credits_that_fit(balance, amounts)
        for index in picked:
            order_id = orders[index].id
            await repo.mark_credited(conn, order_id)
            await credit(
                conn,
                user_id,
                amounts[index],
                LedgerType.TOPUP_CREDIT,
                RefType.TOPUP_ORDER,
                order_id,
                credit_key(order_id),
            )
    return len(picked)


async def credit_waiting(engine: AsyncEngine) -> int:
    """One worker run. Returns how many payments were credited."""

    async def one(user_id: uuid.UUID) -> int:
        try:
            return await _credit_user(engine, user_id)
        except Exception as exc:  # one user never stops the others; the next tick tries again
            log.error("topups.waiting_credit_failed", **safe_error_fields(exc))
            return 0

    credited = 0
    after: uuid.UUID | None = None
    while True:
        async with engine.connect() as conn:
            users = await repo.users_waiting(conn, after, SWEEP_LIMIT)
        for start in range(0, len(users), BATCH):
            credited += sum(await asyncio.gather(*(one(user) for user in users[start : start + BATCH])))
        if len(users) < SWEEP_LIMIT:
            break
        after = users[-1]
    if credited:
        log.info("topups.waiting_credited", count=credited)
    return credited

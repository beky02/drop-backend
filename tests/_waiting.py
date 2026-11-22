"""B09g helpers: a payment that arrives when the balance has no room, and the worker job that credits it."""

from __future__ import annotations

import uuid
from typing import Any

from app.core.money import Santim
from app.entrypoints.worker import WorkerSettings
from app.modules.wallet.interface import LedgerType, RefType, debit
from app.shared.db import tx
from tests._db import approved_adjustment
from tests._payments import PayRig

EVERY_10_S = set(range(0, 60, 10))


async def worker_tick(pay: PayRig) -> None:
    """Whatever the worker runs for payments every 10 seconds."""
    for job in WorkerSettings.cron_jobs:
        if job.second == EVERY_10_S:
            await job.coroutine(pay.worker_ctx())


async def make_room(pay: PayRig, user: uuid.UUID, amount: int) -> None:
    """The balance goes down by `amount` (stands in for the user spending it)."""
    async with tx(pay.engine) as conn:
        approval = await approved_adjustment(conn, user, -amount)
        key = f"room:{uuid.uuid4()}"
        await debit(conn, user, Santim(amount), LedgerType.ADMIN_ADJUSTMENT, RefType.ADMIN, approval, key)


async def over_limit(
    pay: PayRig, n: int = 0, amount: int = 5000, balance: int = 100_000
) -> tuple[dict[str, Any], uuid.UUID, uuid.UUID]:
    """(session, user, order): created while there was room, paid when there was none."""
    session, user = await pay.user(n)
    order = await pay.order(session, amount)
    await pay.fund(user, balance)
    resp = await pay.pay(order)
    assert resp.status_code == 200, resp.text
    return session, user, order


async def credits(pay: PayRig, user: uuid.UUID) -> list[int]:
    return [amount for kind, amount in await pay.ledger(user) if kind == "TOPUP_CREDIT"]

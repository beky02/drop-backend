"""B09c: `spend(wallet_wait_ms=…)`. 0 never waits (`NOWAIT`); n > 0 is a true bound (`statement_timeout`)."""

from __future__ import annotations

import time
import uuid

import pytest
from sqlalchemy import text

from app.core.money import Santim
from app.modules.wallet.interface import LedgerType, RefType, WalletBusyError, spend
from app.shared.db import db_now_ms, tx
from app.shared.errors import ProblemError
from app.shared.ids import uuid7
from tests._payments import PayRig
from tests._perf import report


async def _spend(pay: PayRig, user: uuid.UUID, wait_ms: int) -> float:
    """One bid debit with that wallet wait, rolled back: how long it took (ms)."""
    bid = uuid7()
    async with pay.engine.connect() as conn:
        await conn.begin()
        began = time.perf_counter()
        try:
            await spend(
                conn, user, Santim(200), LedgerType.BID_DEBIT, RefType.BID, bid, f"bid:{bid}",
                await db_now_ms(conn), savepoint=False, fresh_key=True, wallet_wait_ms=wait_ms,
            )  # fmt: skip
        finally:
            took = (time.perf_counter() - began) * 1000
            await conn.rollback()
    return took


# B13 (D1 = A): the lower bounds prove the wait happened and stay in both. `make verify`'s upper bounds still
# tell a bound from none (the 2 s lock timeout); `make perf` keeps the tight ones.
TIGHT_BOUNDS_MS = ((0, 0.0, 25.0), (50, 45.0, 75.0))
COARSE_BOUNDS_MS = ((0, 0.0, 150.0), (50, 45.0, 300.0))


@pytest.mark.parametrize(("wait_ms", "low", "high"), COARSE_BOUNDS_MS)
async def test_a_held_wallet_is_busy_within_the_bound(
    pay: PayRig, wait_ms: int, low: float, high: float
) -> None:
    await _busy_within(pay, wait_ms, low, high)


@pytest.mark.perf
@pytest.mark.parametrize(("wait_ms", "low", "high"), TIGHT_BOUNDS_MS)
async def test_a_held_wallet_is_busy_within_the_bound_tight(
    pay: PayRig, wait_ms: int, low: float, high: float
) -> None:
    await _busy_within(pay, wait_ms, low, high, report_as=f"bound_{wait_ms}")


async def _busy_within(
    pay: PayRig, wait_ms: int, low: float, high: float, report_as: str | None = None
) -> None:
    _, user = await pay.user()
    await pay.fund(user, 5000)
    async with tx(pay.engine) as holder:
        await holder.execute(text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": user})
        began = time.perf_counter()
        with pytest.raises(WalletBusyError) as busy:
            await _spend(pay, user, wait_ms)
        took = (time.perf_counter() - began) * 1000
    print(f"\nwallet wait {wait_ms} ms: busy after {took:.1f} ms")  # noqa: T201 - the margin in timed_in_verify
    if report_as:
        report("wallet_wait", {"took_ms": took}, key=report_as)
    assert (busy.value.status, busy.value.code, busy.value.retry_after) == (503, "INTERNAL", 1)
    assert low <= took < high, took


@pytest.mark.parametrize("wait_ms", [0, 50])
async def test_a_free_wallet_is_spent(pay: PayRig, wait_ms: int) -> None:
    _, user = await pay.user()
    await pay.fund(user, 5000)
    await _spend(pay, user, wait_ms)  # no error: locked, checked and booked (then rolled back)


@pytest.mark.parametrize("has_wallet", [True, False])
async def test_true_wait_ends_with_the_wallet_statement(pay: PayRig, has_wallet: bool) -> None:
    """The 50 ms is for that one statement: the rest of the transaction keeps its own `statement_timeout`."""
    _, user = await pay.user()
    if has_wallet:
        await pay.fund(user, 5000)
    bid = uuid7()
    async with pay.engine.connect() as conn:
        await conn.begin()
        await conn.execute(text("SET LOCAL statement_timeout = '1234ms'"))
        try:
            await spend(
                conn, user, Santim(200), LedgerType.BID_DEBIT, RefType.BID, bid, f"bid:{bid}",
                await db_now_ms(conn), savepoint=False, fresh_key=True, wallet_wait_ms=50,
            )  # fmt: skip
        except ProblemError as exc:
            assert not has_wallet
            assert exc.code == "INSUFFICIENT_FUNDS"  # raised before anything was written
        left = (await conn.execute(text("SELECT current_setting('statement_timeout')"))).scalar_one()
        await conn.rollback()
    assert left == "1234ms"


async def test_wallet_wait_is_checked(pay: PayRig) -> None:
    _, user = await pay.user()
    with pytest.raises(ValueError, match="between 0 and 60000"):
        await _spend(pay, user, -1)

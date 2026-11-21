"""modules/wallet: debit/credit rules (B03 criterion 4 and supporting tests)."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.money import Santim
from app.modules.wallet.interface import (
    LedgerIdempotencyError,
    LedgerType,
    RefType,
    credit,
    debit,
    get_balance,
)
from app.shared.db import tx
from app.shared.errors import ProblemError
from app.shared.ids import uuid7
from tests._db import insert_user

pytestmark = pytest.mark.slow

S = Santim


async def _user(engine: AsyncEngine) -> uuid.UUID:
    async with tx(engine) as conn:
        return uuid.UUID(await insert_user(conn))


async def _counts(conn: AsyncConnection, user_id: uuid.UUID) -> tuple[int, int | None, int | None]:
    n = (
        await conn.execute(text("SELECT count(*) FROM ledger_entries WHERE user_id=:u"), {"u": user_id})
    ).scalar_one()
    row = (
        await conn.execute(
            text("SELECT balance_santim, version FROM wallets WHERE user_id=:u"), {"u": user_id}
        )
    ).first()
    return int(n), (None if row is None else int(row[0])), (None if row is None else int(row[1]))


async def _topup(engine: AsyncEngine, user_id: uuid.UUID, amount: int, key: str = "seed") -> None:
    async with tx(engine) as conn:
        await credit(conn, user_id, S(amount), LedgerType.TEST_CREDIT, RefType.TEST, uuid7(), key)


async def test_credit_creates_wallet_and_books_before_after(app_engine: AsyncEngine) -> None:
    u = await _user(app_engine)
    async with tx(app_engine) as conn:
        e = await credit(conn, u, S(5000), LedgerType.TEST_CREDIT, RefType.TEST, uuid7(), "k1")
    assert (e.amount_santim, e.balance_before_santim, e.balance_after_santim, e.replayed) == (
        5000,
        0,
        5000,
        False,
    )
    async with tx(app_engine) as conn:
        e2 = await debit(conn, u, S(1200), LedgerType.BID_DEBIT, RefType.BID, uuid7(), "k2")
        assert await get_balance(conn, u) == 3800
        assert await _counts(conn, u) == (2, 3800, 2)
    assert (e2.amount_santim, e2.balance_before_santim, e2.balance_after_santim) == (-1200, 5000, 3800)
    assert e2.type is LedgerType.BID_DEBIT and e2.ref_type is RefType.BID


async def test_debit_insufficient_has_shortfall_and_writes_nothing(app_engine: AsyncEngine) -> None:
    u = await _user(app_engine)
    await _topup(app_engine, u, 1000)
    with pytest.raises(ProblemError) as info:
        async with tx(app_engine) as conn:
            await debit(conn, u, S(1500), LedgerType.ENTRY_FEE_DEBIT, RefType.REGISTRATION, uuid7(), "k")
    assert info.value.code == "INSUFFICIENT_FUNDS" and info.value.status == 409
    assert info.value.extra == {"shortfallSantim": 500}
    async with tx(app_engine) as conn:
        assert await _counts(conn, u) == (1, 1000, 1)


async def test_debit_without_wallet_is_insufficient(app_engine: AsyncEngine) -> None:
    u = await _user(app_engine)
    with pytest.raises(ProblemError) as info:
        async with tx(app_engine) as conn:
            await debit(conn, u, S(1), LedgerType.BID_DEBIT, RefType.BID, uuid7(), "k")
    assert info.value.extra == {"shortfallSantim": 1}
    async with tx(app_engine) as conn:
        assert await _counts(conn, u) == (0, None, None)


async def test_debit_to_exactly_zero(app_engine: AsyncEngine) -> None:
    u = await _user(app_engine)
    await _topup(app_engine, u, 700)
    async with tx(app_engine) as conn:
        e = await debit(conn, u, S(700), LedgerType.BID_DEBIT, RefType.BID, uuid7(), "k")
    assert e.balance_after_santim == 0


async def test_credit_beyond_cap_rejected_nothing_written(app_engine: AsyncEngine) -> None:
    """Criterion 4."""
    u = await _user(app_engine)
    await _topup(app_engine, u, 99_000)
    for type_, ref in (
        (LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER),
        (LedgerType.TEST_CREDIT, RefType.TEST),
        (LedgerType.ADMIN_ADJUSTMENT, RefType.ADMIN),
    ):
        with pytest.raises(ProblemError) as info:
            async with tx(app_engine) as conn:
                await credit(conn, u, S(1001), type_, ref, uuid7(), f"over-{type_}")
        assert info.value.code == "BALANCE_CAP" and info.value.status == 409
    async with tx(app_engine) as conn:
        assert await _counts(conn, u) == (1, 99_000, 1)


async def test_credit_beyond_cap_on_new_wallet_writes_nothing(app_engine: AsyncEngine) -> None:
    u = await _user(app_engine)
    with pytest.raises(ProblemError, match="BALANCE_CAP"):
        async with tx(app_engine) as conn:
            await credit(conn, u, S(100_001), LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER, uuid7(), "k")
    async with tx(app_engine) as conn:
        assert await _counts(conn, u) == (0, None, None)


async def test_credit_exactly_to_cap_ok(app_engine: AsyncEngine) -> None:
    u = await _user(app_engine)
    await _topup(app_engine, u, 99_000)
    async with tx(app_engine) as conn:
        e = await credit(conn, u, S(1000), LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER, uuid7(), "k")
    assert e.balance_after_santim == 100_000


@pytest.mark.parametrize(
    "type_",
    [
        LedgerType.DROP_CANCEL_REFUND,
        LedgerType.ENTRY_FEE_REFUND,
        LedgerType.DISPUTE_REFUND,
        LedgerType.RETURN_REVERSAL,
    ],
)
async def test_refunds_may_exceed_cap_up_to_hard_ceiling(app_engine: AsyncEngine, type_: LedgerType) -> None:
    """Plan K1: a refund owed to the user is never blocked by the ETB 1,000 cap."""
    u = await _user(app_engine)
    await _topup(app_engine, u, 100_000)
    async with tx(app_engine) as conn:
        e = await credit(conn, u, S(16_800), type_, RefType.DROP, uuid7(), "refund")
    assert e.balance_after_santim == 116_800
    with pytest.raises(ProblemError, match="BALANCE_CAP"):
        async with tx(app_engine) as conn:
            await credit(conn, u, S(83_201), type_, RefType.DROP, uuid7(), "refund-2")


async def test_replay_returns_original_and_writes_nothing(app_engine: AsyncEngine) -> None:
    u = await _user(app_engine)
    await _topup(app_engine, u, 5000)
    ref = uuid7()
    async with tx(app_engine) as conn:
        first = await debit(conn, u, S(200), LedgerType.BID_DEBIT, RefType.BID, ref, "bid-1")
    async with tx(app_engine) as conn:
        again = await debit(conn, u, S(200), LedgerType.BID_DEBIT, RefType.BID, ref, "bid-1")
        assert await _counts(conn, u) == (2, 4800, 2)
    assert again.replayed and again.id == first.id and again.balance_after_santim == 4800


async def test_credit_replay(app_engine: AsyncEngine) -> None:
    u = await _user(app_engine)
    ref = uuid7()
    async with tx(app_engine) as conn:
        first = await credit(conn, u, S(300), LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER, ref, "order-1")
    async with tx(app_engine) as conn:
        again = await credit(conn, u, S(300), LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER, ref, "order-1")
        assert await _counts(conn, u) == (1, 300, 1)
    assert again.replayed and again.id == first.id


async def test_replay_even_when_now_insufficient(app_engine: AsyncEngine) -> None:
    """A retried debit that already succeeded returns the stored entry, not INSUFFICIENT_FUNDS."""
    u = await _user(app_engine)
    await _topup(app_engine, u, 200)
    ref = uuid7()
    async with tx(app_engine) as conn:
        await debit(conn, u, S(200), LedgerType.BID_DEBIT, RefType.BID, ref, "bid-1")
    async with tx(app_engine) as conn:
        again = await debit(conn, u, S(200), LedgerType.BID_DEBIT, RefType.BID, ref, "bid-1")
    assert again.replayed


@pytest.mark.parametrize("change", ["amount", "type", "ref"])
async def test_same_key_different_booking_raises(app_engine: AsyncEngine, change: str) -> None:
    u = await _user(app_engine)
    await _topup(app_engine, u, 5000)
    ref = uuid7()
    async with tx(app_engine) as conn:
        await debit(conn, u, S(200), LedgerType.BID_DEBIT, RefType.BID, ref, "k")
    amount = S(300) if change == "amount" else S(200)
    type_ = LedgerType.ENTRY_FEE_DEBIT if change == "type" else LedgerType.BID_DEBIT
    ref2 = uuid7() if change == "ref" else ref
    with pytest.raises(LedgerIdempotencyError):
        async with tx(app_engine) as conn:
            await debit(conn, u, amount, type_, RefType.BID, ref2, "k")


@pytest.mark.parametrize("amount", [1.0, True, "1"])
async def test_amount_must_be_int(app_engine: AsyncEngine, amount: object) -> None:
    async with tx(app_engine) as conn:
        with pytest.raises(TypeError):
            await credit(conn, uuid7(), amount, LedgerType.TEST_CREDIT, RefType.TEST, uuid7(), "k")  # type: ignore[arg-type]


@pytest.mark.parametrize("amount", [0, -5])
async def test_amount_must_be_positive(app_engine: AsyncEngine, amount: int) -> None:
    async with tx(app_engine) as conn:
        with pytest.raises(ValueError, match="> 0"):
            await debit(conn, uuid7(), S(amount), LedgerType.BID_DEBIT, RefType.BID, uuid7(), "k")


async def test_wrong_direction_types_rejected(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        with pytest.raises(ValueError, match="not allowed"):
            await credit(conn, uuid7(), S(1), LedgerType.BID_DEBIT, RefType.BID, uuid7(), "k")
        with pytest.raises(ValueError, match="not allowed"):
            await debit(conn, uuid7(), S(1), LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER, uuid7(), "k")


@pytest.mark.parametrize("key", ["", "x" * 201])
async def test_idem_key_length(app_engine: AsyncEngine, key: str) -> None:
    async with tx(app_engine) as conn:
        with pytest.raises(ValueError, match="idem_key"):
            await credit(conn, uuid7(), S(1), LedgerType.TEST_CREDIT, RefType.TEST, uuid7(), key)


async def test_admin_adjustment_both_directions(app_engine: AsyncEngine) -> None:
    u = await _user(app_engine)
    async with tx(app_engine) as conn:
        await credit(conn, u, S(500), LedgerType.ADMIN_ADJUSTMENT, RefType.ADMIN, uuid7(), "a1")
        e = await debit(conn, u, S(200), LedgerType.ADMIN_ADJUSTMENT, RefType.ADMIN, uuid7(), "a2")
    assert e.amount_santim == -200 and e.balance_after_santim == 300

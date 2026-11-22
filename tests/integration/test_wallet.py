"""modules/wallet: debit/credit rules (B03 criterion 4 and supporting tests)."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.money import Santim
from app.modules.wallet.interface import (
    REF_FOR_TYPE,
    REVERSAL_TYPES,
    SPEND_TYPES,
    LedgerIdempotencyError,
    LedgerType,
    RefType,
    credit,
    debit,
    get_balance,
    spend,
)
from app.shared.db import create_engine, db_now, tx
from app.shared.errors import ProblemError
from app.shared.ids import uuid7
from tests._db import (
    DbUrls,
    approved_adjustment,
    fail_return_refund,
    insert_paid_topup_order,
    insert_user,
    seed_paid_order,
    seed_return_refund,
)

pytestmark = pytest.mark.slow


@pytest.fixture(autouse=True)
def _paid_flags(paid_flags_on: DbUrls) -> None:
    """ADR-009: these tests move ETB (BID_DEBIT / ENTRY_FEE_DEBIT), so the paid flags are switched ON."""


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


async def test_credit_creates_wallet_and_books_before_after(
    app_engine: AsyncEngine, clean_db: DbUrls
) -> None:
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
        ref = await seed_return_refund(clean_db, u, 1200)  # B09 (0006): a return debit names its refund
        e2 = await debit(conn, u, S(1200), LedgerType.RETURN_TO_TELEBIRR_DEBIT, RefType.RETURN, ref, "k2")
        assert await get_balance(conn, u) == 3800
        assert await _counts(conn, u) == (2, 3800, 2)
    assert (e2.amount_santim, e2.balance_before_santim, e2.balance_after_santim) == (-1200, 5000, 3800)
    assert e2.type is LedgerType.RETURN_TO_TELEBIRR_DEBIT and e2.ref_type is RefType.RETURN


async def test_debit_insufficient_has_shortfall_and_writes_nothing(app_engine: AsyncEngine) -> None:
    u = await _user(app_engine)
    await _topup(app_engine, u, 1000)
    with pytest.raises(ProblemError) as info:
        async with tx(app_engine) as conn:
            await debit(conn, u, S(1500), LedgerType.RETURN_TO_TELEBIRR_DEBIT, RefType.RETURN, uuid7(), "k")
    assert info.value.code == "INSUFFICIENT_FUNDS" and info.value.status == 409
    assert info.value.extra == {"shortfallSantim": 500}
    async with tx(app_engine) as conn:
        assert await _counts(conn, u) == (1, 1000, 1)


async def test_debit_without_wallet_is_insufficient(app_engine: AsyncEngine) -> None:
    u = await _user(app_engine)
    with pytest.raises(ProblemError) as info:
        async with tx(app_engine) as conn:
            await debit(conn, u, S(1), LedgerType.RETURN_TO_TELEBIRR_DEBIT, RefType.RETURN, uuid7(), "k")
    assert info.value.extra == {"shortfallSantim": 1}
    async with tx(app_engine) as conn:
        assert await _counts(conn, u) == (0, None, None)


async def test_debit_to_exactly_zero(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    u = await _user(app_engine)
    await _topup(app_engine, u, 700)
    ref = await seed_return_refund(clean_db, u, 700)
    async with tx(app_engine) as conn:
        e = await debit(conn, u, S(700), LedgerType.RETURN_TO_TELEBIRR_DEBIT, RefType.RETURN, ref, "k")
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
        order = await insert_paid_topup_order(conn, u, 1000)
        e = await credit(conn, u, S(1000), LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER, order, "k")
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
async def test_refunds_may_exceed_cap_up_to_hard_ceiling(
    app_engine: AsyncEngine, clean_db: DbUrls, type_: LedgerType
) -> None:
    """Plan K1: a refund owed to the user is never blocked by the ETB 1,000 cap."""
    debit_type = next(iter(REVERSAL_TYPES[type_]))
    u = await _user(app_engine)
    await _topup(app_engine, u, 100_000)
    refund_ref = uuid7()
    if debit_type not in SPEND_TYPES:
        refund_ref = await seed_return_refund(clean_db, u, 16_800)
    async with tx(app_engine) as conn:
        if debit_type in SPEND_TYPES:
            paid = (
                await spend(
                    conn,
                    u,
                    S(16_800),
                    debit_type,
                    REF_FOR_TYPE[debit_type],
                    uuid7(),
                    "pay",
                    await db_now(conn),
                )
            ).entry
        else:
            paid = await debit(conn, u, S(16_800), debit_type, REF_FOR_TYPE[debit_type], refund_ref, "pay")
            await fail_return_refund(conn, refund_ref)
        order = await insert_paid_topup_order(conn, u, 16_800)
        await credit(conn, u, S(16_800), LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER, order, "top")
        e = await credit(
            conn, u, S(16_800), type_, REF_FOR_TYPE[type_], refund_ref, "refund", reverses=paid.id
        )
    assert e.balance_after_santim == 116_800 and e.reverses_entry_id == paid.id


async def test_refund_stops_at_hard_ceiling(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    u = await _user(app_engine)
    await _topup(app_engine, u, 100_000)
    ra = await seed_return_refund(clean_db, u, 100_000)
    rb = await seed_return_refund(clean_db, u, 1)
    async with tx(app_engine) as conn:
        a = await debit(conn, u, S(100_000), LedgerType.RETURN_TO_TELEBIRR_DEBIT, RefType.RETURN, ra, "a")
        await fail_return_refund(conn, ra)
        o1 = await insert_paid_topup_order(conn, u, 100_000)
        await credit(conn, u, S(100_000), LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER, o1, "t1")
        b = await debit(conn, u, S(1), LedgerType.RETURN_TO_TELEBIRR_DEBIT, RefType.RETURN, rb, "b")
        await fail_return_refund(conn, rb)
        o2 = await insert_paid_topup_order(conn, u, 1)
        await credit(conn, u, S(1), LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER, o2, "t2")
        e = await credit(
            conn, u, S(100_000), LedgerType.RETURN_REVERSAL, RefType.RETURN, ra, "ra", reverses=a.id
        )
    assert e.balance_after_santim == 200_000
    with pytest.raises(ProblemError, match="BALANCE_CAP"):
        async with tx(app_engine) as conn:
            await credit(conn, u, S(1), LedgerType.RETURN_REVERSAL, RefType.RETURN, rb, "rb", reverses=b.id)


async def test_reversal_rules(app_engine: AsyncEngine) -> None:
    u, other = await _user(app_engine), await _user(app_engine)
    await _topup(app_engine, u, 5000)
    await _topup(app_engine, other, 5000)
    async with tx(app_engine) as conn:
        now = await db_now(conn)
        bid = (await spend(conn, u, S(300), LedgerType.BID_DEBIT, RefType.BID, uuid7(), "bid", now)).entry
        theirs = (
            await spend(conn, other, S(300), LedgerType.BID_DEBIT, RefType.BID, uuid7(), "bid", now)
        ).entry
    cases: list[tuple[LedgerType, RefType, int, uuid.UUID | None, str]] = [
        (LedgerType.DROP_CANCEL_REFUND, RefType.BID, 300, None, "must name"),
        (LedgerType.DROP_CANCEL_REFUND, RefType.BID, 200, bid.id, "exactly"),
        (LedgerType.DROP_CANCEL_REFUND, RefType.BID, 300, theirs.id, "not found"),
        (LedgerType.DROP_CANCEL_REFUND, RefType.BID, 300, uuid7(), "not found"),
        (LedgerType.ENTRY_FEE_REFUND, RefType.REGISTRATION, 300, bid.id, "cannot reverse"),
        (LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER, 300, bid.id, "does not reverse"),
    ]
    for type_, ref, amount, reverses, msg in cases:
        async with tx(app_engine) as conn:
            with pytest.raises(ValueError, match=msg):
                await credit(conn, u, S(amount), type_, ref, uuid7(), "r", reverses=reverses)
    async with tx(app_engine) as conn:
        await credit(
            conn, u, S(300), LedgerType.DROP_CANCEL_REFUND, RefType.BID, uuid7(), "refund:1", reverses=bid.id
        )
    with pytest.raises(DBAPIError, match="reverses_entry_id"):  # a second refund of the same debit
        async with tx(app_engine) as conn:
            await credit(
                conn,
                u,
                S(300),
                LedgerType.DROP_CANCEL_REFUND,
                RefType.BID,
                uuid7(),
                "refund:2",
                reverses=bid.id,
            )


async def test_ref_type_must_match_type(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        with pytest.raises(ValueError, match="must reference"):
            await credit(conn, uuid7(), S(1), LedgerType.TOPUP_CREDIT, RefType.TEST, uuid7(), "k")


async def test_spend_charges_limits_and_rolls_back_on_rejection(app_engine: AsyncEngine) -> None:
    """Review S2/#3: a caller that catches LIMIT_REACHED and commits must not have charged the user."""
    u = await _user(app_engine)
    await _topup(app_engine, u, 50_000)
    async with tx(app_engine) as conn:
        await conn.execute(
            text("INSERT INTO user_limits (user_id, daily_limit_santim) VALUES (:u, 1000)"), {"u": u}
        )
        now = await db_now(conn)
        ok = await spend(conn, u, S(800), LedgerType.BID_DEBIT, RefType.BID, uuid7(), "b1", now)
    assert ok.limits is not None and ok.limits.today_spent_santim == 800
    async with tx(app_engine) as conn:  # caught and committed: the savepoint already undid the debit
        with pytest.raises(ProblemError, match="LIMIT_REACHED_DAILY"):
            await spend(conn, u, S(300), LedgerType.BID_DEBIT, RefType.BID, uuid7(), "b2", await db_now(conn))
        with pytest.raises(ProblemError, match="INSUFFICIENT_FUNDS"):
            await spend(
                conn, u, S(60_000), LedgerType.BID_DEBIT, RefType.BID, uuid7(), "b3", await db_now(conn)
            )
    async with tx(app_engine) as conn:
        assert await _counts(conn, u) == (2, 49_200, 2)
        spent = (
            await conn.execute(
                text("SELECT max(spent_santim) FROM spend_counters WHERE user_id=:u"), {"u": u}
            )
        ).scalar_one()
    assert spent == 800


async def test_spend_replay_does_not_count_twice(app_engine: AsyncEngine) -> None:
    u = await _user(app_engine)
    await _topup(app_engine, u, 5000)
    ref = uuid7()
    for _ in range(3):
        async with tx(app_engine) as conn:
            r = await spend(
                conn,
                u,
                S(1000),
                LedgerType.ENTRY_FEE_DEBIT,
                RefType.REGISTRATION,
                ref,
                "entry:x",
                await db_now(conn),
            )
    assert r.entry.replayed and r.limits is None
    async with tx(app_engine) as conn:
        rows: dict[str, int] = dict(
            (
                await conn.execute(
                    text("SELECT period, spent_santim FROM spend_counters WHERE user_id=:u"), {"u": u}
                )
            ).all()
        )
    assert set(rows.values()) == {1000}


async def test_spend_only_for_spend_types(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        with pytest.raises(ValueError, match="spend type"):
            await spend(
                conn,
                uuid7(),
                S(1),
                LedgerType.ADMIN_ADJUSTMENT,
                RefType.ADMIN,
                uuid7(),
                "k",
                await db_now(conn),
            )


async def test_same_key_concurrently_books_once(clean_db: DbUrls) -> None:
    """Review #17: N tasks, one key, a brand-new wallet → exactly one ledger row."""
    engine = create_engine(clean_db.app, pool_size=10, max_overflow=0)
    try:
        u = await _user(engine)
        ref = await seed_paid_order(clean_db, u, 500)

        async def one() -> bool:
            async with tx(engine) as conn:
                e = await credit(
                    conn, u, S(500), LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER, ref, "order:1"
                )
            return e.replayed

        replays = await asyncio.gather(*(one() for _ in range(10)))
        assert replays.count(False) == 1
        async with tx(engine) as conn:
            assert await _counts(conn, u) == (1, 500, 1)
    finally:
        await engine.dispose()


async def test_replay_returns_original_and_writes_nothing(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    u = await _user(app_engine)
    await _topup(app_engine, u, 5000)
    ref = await seed_return_refund(clean_db, u, 200)
    async with tx(app_engine) as conn:
        first = await debit(
            conn, u, S(200), LedgerType.RETURN_TO_TELEBIRR_DEBIT, RefType.RETURN, ref, "bid-1"
        )
    async with tx(app_engine) as conn:
        again = await debit(
            conn, u, S(200), LedgerType.RETURN_TO_TELEBIRR_DEBIT, RefType.RETURN, ref, "bid-1"
        )
        assert await _counts(conn, u) == (2, 4800, 2)
    assert again.replayed and again.id == first.id and again.balance_after_santim == 4800


async def test_credit_replay(app_engine: AsyncEngine) -> None:
    u = await _user(app_engine)
    async with tx(app_engine) as conn:
        ref = await insert_paid_topup_order(conn, u, 300)
        first = await credit(conn, u, S(300), LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER, ref, "order-1")
    async with tx(app_engine) as conn:
        again = await credit(conn, u, S(300), LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER, ref, "order-1")
        assert await _counts(conn, u) == (1, 300, 1)
    assert again.replayed and again.id == first.id


async def test_replay_even_when_now_insufficient(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    """A retried debit that already succeeded returns the stored entry, not INSUFFICIENT_FUNDS."""
    u = await _user(app_engine)
    await _topup(app_engine, u, 200)
    ref = await seed_return_refund(clean_db, u, 200)
    async with tx(app_engine) as conn:
        await debit(conn, u, S(200), LedgerType.RETURN_TO_TELEBIRR_DEBIT, RefType.RETURN, ref, "bid-1")
    async with tx(app_engine) as conn:
        again = await debit(
            conn, u, S(200), LedgerType.RETURN_TO_TELEBIRR_DEBIT, RefType.RETURN, ref, "bid-1"
        )
    assert again.replayed


@pytest.mark.parametrize("change", ["amount", "type", "ref"])
async def test_same_key_different_booking_raises(
    app_engine: AsyncEngine, clean_db: DbUrls, change: str
) -> None:
    u = await _user(app_engine)
    await _topup(app_engine, u, 5000)
    ref = await seed_return_refund(clean_db, u, 200)
    async with tx(app_engine) as conn:
        await debit(conn, u, S(200), LedgerType.RETURN_TO_TELEBIRR_DEBIT, RefType.RETURN, ref, "k")
    amount = S(300) if change == "amount" else S(200)
    type_ = LedgerType.ADMIN_ADJUSTMENT if change == "type" else LedgerType.RETURN_TO_TELEBIRR_DEBIT
    ref2 = uuid7() if change == "ref" else ref
    with pytest.raises(LedgerIdempotencyError):
        async with tx(app_engine) as conn:
            await debit(conn, u, amount, type_, REF_FOR_TYPE[type_], ref2, "k")


@pytest.mark.parametrize("amount", [1.0, True, "1"])
async def test_amount_must_be_int(app_engine: AsyncEngine, amount: object) -> None:
    async with tx(app_engine) as conn:
        with pytest.raises(TypeError):
            await credit(conn, uuid7(), amount, LedgerType.TEST_CREDIT, RefType.TEST, uuid7(), "k")  # type: ignore[arg-type]


@pytest.mark.parametrize("amount", [0, -5])
async def test_amount_must_be_positive(app_engine: AsyncEngine, amount: int) -> None:
    async with tx(app_engine) as conn:
        with pytest.raises(ValueError, match="> 0"):
            await debit(
                conn, uuid7(), S(amount), LedgerType.RETURN_TO_TELEBIRR_DEBIT, RefType.RETURN, uuid7(), "k"
            )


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
    async with tx(app_engine) as conn:  # B07: each adjustment needs its own two-admin approval
        plus, minus = await approved_adjustment(conn, u, 500), await approved_adjustment(conn, u, -200)
        await credit(conn, u, S(500), LedgerType.ADMIN_ADJUSTMENT, RefType.ADMIN, plus, "a1")
        e = await debit(conn, u, S(200), LedgerType.ADMIN_ADJUSTMENT, RefType.ADMIN, minus, "a2")
    assert e.amount_santim == -200 and e.balance_after_santim == 300


@pytest.mark.parametrize("type_", [LedgerType.BID_DEBIT, LedgerType.ENTRY_FEE_DEBIT])
async def test_debit_refuses_spend_types(app_engine: AsyncEngine, type_: LedgerType) -> None:
    """B04 money review: bid and entry fees go through spend() (limits + savepoint), never bare debit()."""
    async with tx(app_engine) as conn:
        with pytest.raises(ValueError, match="spend"):
            await debit(conn, uuid7(), S(100), type_, REF_FOR_TYPE[type_], uuid7(), "k")

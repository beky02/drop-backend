"""Migration 0002 guards on the paths ADR-009 leaves ungated (B04 money review): with every paid flag OFF the
app role must not be able to mint money through TOPUP_CREDIT, a fake refund, or a direct wallet write."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.money import Santim
from app.modules.wallet.interface import LedgerType, RefType, credit, debit, spend
from app.shared.db import db_now, sqlstate_of, tx
from app.shared.ids import uuid7
from tests._db import DbUrls, insert_paid_topup_order, insert_user, set_test_flags

pytestmark = pytest.mark.slow

S = Santim
CHECK_VIOLATION = "23514"
LEDGER = text(
    "INSERT INTO ledger_entries (id, user_id, type, amount_santim, balance_before_santim, "
    "balance_after_santim, "
    "ref_type, ref_id, idempotency_key, wallet_version, reverses_entry_id) "
    "VALUES (:id, :u, :t, :a, :b, :af, :rt, :rid, :k, :v, :rev)"
)


async def _user(engine: AsyncEngine, balance: int = 0) -> uuid.UUID:
    async with tx(engine) as conn:
        user_id = uuid.UUID(await insert_user(conn))
        if balance:
            await credit(conn, user_id, S(balance), LedgerType.TEST_CREDIT, RefType.TEST, uuid7(), "start")
    return user_id


async def _order(
    engine: AsyncEngine, urls: DbUrls, user_id: uuid.UUID, amount: int, *, paid: bool = True
) -> uuid.UUID:
    await set_test_flags(urls, TOPUP_ENABLED=True)
    async with tx(engine) as conn:
        if paid:
            order = await insert_paid_topup_order(conn, user_id, amount)
        else:
            order = uuid7()
            await conn.execute(
                text(
                    "INSERT INTO topup_orders (id, user_id, amount_santim, status) "
                    "VALUES (:id, :u, :a, 'PENDING')"
                ),
                {"id": order, "u": user_id, "a": amount},
            )
    await set_test_flags(urls, TOPUP_ENABLED=False)
    return order


async def _raw_credit(engine: AsyncEngine, user_id: uuid.UUID, **row: object) -> None:
    values: dict[str, object] = {
        "id": uuid7(),
        "u": user_id,
        "t": "TOPUP_CREDIT",
        "a": 1000,
        "b": 0,
        "af": 1000,
        "rt": "TOPUP_ORDER",
        "rid": uuid7(),
        "k": f"raw:{uuid7()}",
        "v": 1,
        "rev": None,
    } | row
    async with tx(engine) as conn:
        await conn.execute(LEDGER, values)


def _refused(err: pytest.ExceptionInfo[DBAPIError], message: str) -> None:
    assert sqlstate_of(err.value) == CHECK_VIOLATION
    assert message in str(err.value.orig)


# ---------------------------------------------------------------- TOPUP_CREDIT needs its PAID order, once
async def test_topup_credit_without_order_refused(app_engine: AsyncEngine) -> None:
    user_id = await _user(app_engine)
    with pytest.raises(DBAPIError) as err:
        await _raw_credit(app_engine, user_id)
    _refused(err, "PAID topup order")


@pytest.mark.parametrize("what", ["wrong_amount", "wrong_user", "pending"])
async def test_topup_credit_must_match_a_paid_order(
    app_engine: AsyncEngine, clean_db: DbUrls, what: str
) -> None:
    user_id, other = await _user(app_engine), await _user(app_engine)
    order = await _order(
        app_engine, clean_db, other if what == "wrong_user" else user_id, 1000, paid=what != "pending"
    )
    amount = 999 if what == "wrong_amount" else 1000
    with pytest.raises(DBAPIError) as err:
        await _raw_credit(app_engine, user_id, rid=order, a=amount, af=amount)
    _refused(err, "PAID topup order")


async def test_one_credit_per_order(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    user_id = await _user(app_engine)
    order = await _order(app_engine, clean_db, user_id, 1000)
    async with tx(app_engine) as conn:
        await credit(conn, user_id, S(1000), LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER, order, "topup:1")
    with pytest.raises(DBAPIError, match="ledger_entries_one_credit_per_order_uq"):
        async with tx(app_engine) as conn:  # a different idempotency key can't credit the same order again
            await credit(
                conn, user_id, S(1000), LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER, order, "topup:2"
            )


# ---------------------------------------------------------------- refunds must mirror their debit
async def _debits(engine: AsyncEngine, urls: DbUrls) -> tuple[uuid.UUID, dict[str, object]]:
    await set_test_flags(urls, PAID_BIDDING_ENABLED=True)
    user_id = await _user(engine, balance=5000)
    async with tx(engine) as conn:
        bid = await spend(
            conn, user_id, S(300), LedgerType.BID_DEBIT, RefType.BID, uuid7(), "bid", await db_now(conn)
        )
        ret = await debit(
            conn, user_id, S(200), LedgerType.RETURN_TO_TELEBIRR_DEBIT, RefType.RETURN, uuid7(), "r"
        )
        test_credit_id = (
            await conn.execute(
                text("SELECT id FROM ledger_entries WHERE user_id = :u AND type = 'TEST_CREDIT'"),
                {"u": user_id},
            )
        ).scalar_one()
    await set_test_flags(urls, PAID_BIDDING_ENABLED=False)
    return user_id, {"bid": bid.entry, "return": ret, "test_credit": test_credit_id}


@pytest.mark.parametrize(
    ("type_", "ref_type", "reverses", "amount"),
    [
        ("DROP_CANCEL_REFUND", "BID", "test_credit", 900),  # "refunding" a credit: minting
        ("DROP_CANCEL_REFUND", "BID", "bid", 900),  # more than was paid
        ("ENTRY_FEE_REFUND", "REGISTRATION", "bid", 300),  # wrong pairing
        ("RETURN_REVERSAL", "RETURN", "bid", 300),
        ("DROP_CANCEL_REFUND", "BID", "missing", 300),
    ],
)
async def test_reversal_must_mirror_its_debit(
    app_engine: AsyncEngine, clean_db: DbUrls, type_: str, ref_type: str, reverses: str, amount: int
) -> None:
    user_id, history = await _debits(app_engine, clean_db)
    target = history.get(reverses)
    target_id = uuid7() if target is None else getattr(target, "id", target)
    async with app_engine.connect() as conn:
        balance, version = (
            await conn.execute(
                text("SELECT balance_santim, version FROM wallets WHERE user_id = :u"), {"u": user_id}
            )
        ).one()
    with pytest.raises(DBAPIError) as err:
        await _raw_credit(
            app_engine,
            user_id,
            t=type_,
            rt=ref_type,
            a=amount,
            b=balance,
            af=balance + amount,
            v=version + 1,
            rev=target_id,
        )
    _refused(err, "must give back exactly one debit")


async def test_reversal_of_another_users_debit_refused(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    _, history = await _debits(app_engine, clean_db)
    thief = await _user(app_engine)
    with pytest.raises(DBAPIError) as err:
        bid_id = getattr(history["bid"], "id")  # noqa: B009 - history values are entries or ids
        await _raw_credit(app_engine, thief, t="DROP_CANCEL_REFUND", rt="BID", a=300, af=300, rev=bid_id)
    _refused(err, "must give back exactly one debit")


# ---------------------------------------------------------------- wallets follow the ledger
async def test_wallet_changes_only_with_its_ledger_row(app_engine: AsyncEngine) -> None:
    user_id = await _user(app_engine, balance=100)
    for sql in (
        # no ledger row behind it:
        "UPDATE wallets SET balance_santim = 199999, version = version + 1 WHERE user_id = :u",
        "UPDATE wallets SET balance_santim = 100 WHERE user_id = :u",  # version must move with the ledger
        "UPDATE wallets SET version = version + 2 WHERE user_id = :u",
    ):
        with pytest.raises(DBAPIError) as err:
            async with tx(app_engine) as conn:
                await conn.execute(text(sql), {"u": user_id})
        _refused(err, "a wallet changes only with the ledger row")
    other = await _user(app_engine)
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            await conn.execute(
                text("INSERT INTO wallets (user_id, balance_santim) VALUES (:u, 5000)"), {"u": other}
            )
    _refused(err, "a wallet starts at balance 0")


# ---------------------------------------------------------------- topup orders only move forward
@pytest.mark.parametrize(
    ("start", "sql"),
    [
        ("PAID", "UPDATE topup_orders SET amount_santim = amount_santim * 1000"),
        ("PAID", "UPDATE topup_orders SET user_id = :other"),
        ("PAID", "UPDATE topup_orders SET status = 'FAILED'"),
        ("FAILED", "UPDATE topup_orders SET status = 'PENDING'"),
        ("PAID", "UPDATE topup_orders SET refunded_santim = 100, status = 'PAID'; "),
        ("PAID", "UPDATE topup_orders SET paid_at = clock_timestamp() + interval '1 day'"),
    ],
)
async def test_topup_order_tampering_refused(
    app_engine: AsyncEngine, clean_db: DbUrls, start: str, sql: str
) -> None:
    user_id, other = await _user(app_engine), await _user(app_engine)
    order = await _order(app_engine, clean_db, user_id, 1000, paid=start == "PAID")
    async with tx(app_engine) as conn:
        if start == "FAILED":
            await conn.execute(
                text("UPDATE topup_orders SET status = 'FAILED' WHERE id = :id"), {"id": order}
            )
        if "refunded" in sql:  # refunds may grow, never shrink
            await conn.execute(
                text("UPDATE topup_orders SET refunded_santim = 500 WHERE id = :id"), {"id": order}
            )
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            await conn.execute(text(sql.rstrip("; ") + " WHERE id = :id"), {"id": order, "other": other})
    _refused(err, "may only move forward")


@pytest.mark.parametrize("start", ["PENDING", "EXPIRED", "FAILED"])
async def test_topup_order_may_still_be_paid(app_engine: AsyncEngine, clean_db: DbUrls, start: str) -> None:
    """A late notify for an order we gave up on still lands (telebirr took the money)."""
    user_id = await _user(app_engine)
    order = await _order(app_engine, clean_db, user_id, 1000, paid=False)
    async with tx(app_engine) as conn:
        if start != "PENDING":
            await conn.execute(
                text("UPDATE topup_orders SET status = :s WHERE id = :id"), {"s": start, "id": order}
            )
        await conn.execute(
            text(
                "UPDATE topup_orders SET status = 'PAID', paid_at = clock_timestamp(), "
                "telebirr_trade_no = 'T1' WHERE id = :id"
            ),
            {"id": order},
        )
        await credit(
            conn, user_id, S(1000), LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER, order, f"topup:{order}"
        )


@pytest.mark.parametrize(
    "sql",
    [
        "ALTER TABLE ledger_entries DISABLE TRIGGER ledger_entries_topup_credit_link",
        "ALTER TABLE ledger_entries DISABLE TRIGGER ledger_entries_mirrored_reversal",
        "ALTER TABLE wallets DISABLE TRIGGER wallets_follow_ledger",
        "ALTER TABLE topup_orders DISABLE TRIGGER topup_orders_forward_only",
        "DROP INDEX ledger_entries_one_credit_per_order_uq",
    ],
)
async def test_app_role_cannot_drop_the_guards(app_engine: AsyncEngine, sql: str) -> None:
    with pytest.raises(DBAPIError) as err:
        async with app_engine.begin() as conn:
            await conn.execute(text(sql))
    assert sqlstate_of(err.value) == "42501"

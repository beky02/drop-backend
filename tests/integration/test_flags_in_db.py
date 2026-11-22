"""B04 criterion 7 (ADR-009): with the paid flags OFF the database itself refuses paid debits and new top-up
orders, while every way of giving money back still works."""

from __future__ import annotations

import uuid

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.money import Santim
from app.modules.wallet.interface import LedgerEntry, LedgerType, RefType, credit, debit, spend
from app.shared.db import FLAG_OFF_SQLSTATE, create_engine, db_now, sqlstate_of, tx
from app.shared.errors import ProblemError, install_problem_handlers
from app.shared.ids import uuid7
from tests._db import (
    DbUrls,
    approved_adjustment,
    fail_return_refund,
    insert_return_refund,
    insert_user,
    mark_order_paid,
    set_test_flags,
)

pytestmark = pytest.mark.slow

S = Santim
LEDGER_INSERT = text(
    "INSERT INTO ledger_entries (id, user_id, type, amount_santim, balance_before_santim, "
    "balance_after_santim, ref_type, ref_id, idempotency_key, wallet_version) "
    "VALUES (:id, :u, :t, -100, 100, 0, :rt, :rid, :k, 1)"
)
TOPUP_INSERT = text(
    "INSERT INTO topup_orders (id, user_id, amount_santim, status) VALUES (:id, :u, 5000, 'PENDING')"
)
PAID_DEBITS = {"BID_DEBIT": "BID", "ENTRY_FEE_DEBIT": "REGISTRATION"}


async def _user(engine: AsyncEngine, balance: int = 0) -> uuid.UUID:
    async with tx(engine) as conn:
        user_id = uuid.UUID(await insert_user(conn))
        if balance:
            await credit(conn, user_id, S(balance), LedgerType.TEST_CREDIT, RefType.TEST, uuid7(), "start")
    return user_id


async def _raw_paid_debit(conn: AsyncConnection, user_id: uuid.UUID, type_: str) -> None:
    await conn.execute(
        LEDGER_INSERT,
        {
            "id": uuid7(),
            "u": user_id,
            "t": type_,
            "rt": PAID_DEBITS[type_],
            "rid": uuid7(),
            "k": f"raw:{type_}",
        },
    )


async def _count(engine: AsyncEngine, sql: str, **params: object) -> int:
    async with engine.connect() as conn:
        return int((await conn.execute(text(sql), params)).scalar_one())


# ---------------------------------------------------------------- refused while OFF
@pytest.mark.parametrize("type_", sorted(PAID_DEBITS))
async def test_paid_debit_insert_refused_when_off(app_engine: AsyncEngine, type_: str) -> None:
    user_id = await _user(app_engine)
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            await _raw_paid_debit(conn, user_id, type_)
    assert sqlstate_of(err.value) == FLAG_OFF_SQLSTATE
    assert "PAID_BIDDING_ENABLED" in str(err.value.orig)
    assert await _count(app_engine, "SELECT count(*) FROM ledger_entries WHERE type = :t", t=type_) == 0


@pytest.mark.parametrize(
    ("type_", "ref_type"),
    [(LedgerType.BID_DEBIT, RefType.BID), (LedgerType.ENTRY_FEE_DEBIT, RefType.REGISTRATION)],
)
async def test_spend_maps_to_flag_off(app_engine: AsyncEngine, type_: LedgerType, ref_type: RefType) -> None:
    user_id = await _user(app_engine, balance=1000)
    with pytest.raises(ProblemError) as err:
        async with tx(app_engine) as conn:
            await spend(conn, user_id, S(200), type_, ref_type, uuid7(), f"spend:{type_}", await db_now(conn))
    assert (err.value.code, err.value.status) == ("FLAG_OFF", 409)
    assert await _count(app_engine, "SELECT count(*) FROM ledger_entries WHERE user_id = :u", u=user_id) == 1
    assert (
        await _count(app_engine, "SELECT balance_santim FROM wallets WHERE user_id = :u", u=user_id) == 1000
    )
    assert await _count(app_engine, "SELECT count(*) FROM spend_counters WHERE user_id = :u", u=user_id) == 0


async def test_topup_order_insert_refused_when_off(app_engine: AsyncEngine) -> None:
    user_id = await _user(app_engine)
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            await conn.execute(TOPUP_INSERT, {"id": uuid7(), "u": user_id})
    assert sqlstate_of(err.value) == FLAG_OFF_SQLSTATE
    assert "TOPUP_ENABLED" in str(err.value.orig)
    assert await _count(app_engine, "SELECT count(*) FROM topup_orders") == 0


async def test_db_flag_off_maps_to_409_problem(app_engine: AsyncEngine) -> None:
    """A route that hits the trigger without mapping it still answers problem+json FLAG_OFF, not a 500."""
    user_id = await _user(app_engine)
    app = FastAPI()
    install_problem_handlers(app)

    @app.post("/probe")
    async def probe() -> dict[str, str]:
        async with tx(app_engine) as conn:
            await conn.execute(TOPUP_INSERT, {"id": uuid7(), "u": user_id})
        return {"ok": "unreachable"}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        resp = await client.post("/probe")
    assert resp.status_code == 409
    assert resp.headers["content-type"] == "application/problem+json"
    assert resp.json()["code"] == "FLAG_OFF"


# ---------------------------------------------------------------- never gated
async def _paid_history(engine: AsyncEngine, urls: DbUrls) -> tuple[uuid.UUID, dict[str, LedgerEntry]]:
    """With the flags ON: a balance, an entry fee, a bid and a return; then every flag OFF again."""
    await set_test_flags(urls, PAID_BIDDING_ENABLED=True, TOPUP_ENABLED=True)
    user_id = await _user(engine, balance=5000)
    async with tx(engine) as conn:
        now = await db_now(conn)
        entry = await spend(
            conn, user_id, S(1000), LedgerType.ENTRY_FEE_DEBIT, RefType.REGISTRATION, uuid7(), "entry:d1", now
        )
        bid = await spend(conn, user_id, S(200), LedgerType.BID_DEBIT, RefType.BID, uuid7(), "bid:b1", now)
        refund = await insert_return_refund(conn, user_id, 300)  # B09 (0006)
        ret = await debit(
            conn, user_id, S(300), LedgerType.RETURN_TO_TELEBIRR_DEBIT, RefType.RETURN, refund, "r1"
        )
        await fail_return_refund(conn, refund)
    await set_test_flags(urls, PAID_BIDDING_ENABLED=False, TOPUP_ENABLED=False)
    return user_id, {"entry": entry.entry, "bid": bid.entry, "return": ret}


@pytest.mark.parametrize(
    ("type_", "ref_type", "reverses"),
    [
        (LedgerType.ENTRY_FEE_REFUND, RefType.REGISTRATION, "entry"),
        (LedgerType.DROP_CANCEL_REFUND, RefType.BID, "bid"),
        (LedgerType.DISPUTE_REFUND, RefType.DISPUTE, "bid"),
        (LedgerType.RETURN_REVERSAL, RefType.RETURN, "return"),
    ],
)
async def test_refunds_and_reversals_succeed_when_off(
    app_engine: AsyncEngine, clean_db: DbUrls, type_: LedgerType, ref_type: RefType, reverses: str
) -> None:
    user_id, history = await _paid_history(app_engine, clean_db)
    original = history[reverses]
    async with tx(app_engine) as conn:
        refund = await credit(
            conn, user_id, S(-original.amount_santim), type_, ref_type, original.ref_id, f"refund:{type_}",
            reverses=original.id,
        )  # fmt: skip
    assert refund.amount_santim == -original.amount_santim


async def test_returns_and_admin_adjustments_succeed_when_off(
    app_engine: AsyncEngine, clean_db: DbUrls
) -> None:
    user_id = await _user(app_engine, balance=5000)
    await set_test_flags(clean_db, TOPUP_ENABLED=True)  # only to create the top-up being returned (B09, 0006)
    async with tx(app_engine) as conn:
        refund = await insert_return_refund(conn, user_id, 300)
    await set_test_flags(clean_db, TOPUP_ENABLED=False)
    async with tx(app_engine) as conn:
        await debit(conn, user_id, S(300), LedgerType.RETURN_TO_TELEBIRR_DEBIT, RefType.RETURN, refund, "r2")
        # B07: an adjustment needs a two-admin approval (migration 0005), never a flag
        minus = await approved_adjustment(conn, user_id, -50)
        plus = await approved_adjustment(conn, user_id, 25)
        await debit(conn, user_id, S(50), LedgerType.ADMIN_ADJUSTMENT, RefType.ADMIN, minus, "adj-")
        await credit(conn, user_id, S(25), LedgerType.ADMIN_ADJUSTMENT, RefType.ADMIN, plus, "adj+")
    assert (
        await _count(app_engine, "SELECT balance_santim FROM wallets WHERE user_id = :u", u=user_id) == 4675
    )


async def test_topup_credit_of_existing_order_after_flag_off(
    app_engine: AsyncEngine, clean_db: DbUrls
) -> None:
    """An order created while TOPUP_ENABLED was ON is still marked PAID and credited after it goes OFF."""
    await set_test_flags(clean_db, TOPUP_ENABLED=True)
    user_id = await _user(app_engine)
    order_id = uuid7()
    async with tx(app_engine) as conn:
        await conn.execute(TOPUP_INSERT, {"id": order_id, "u": user_id})
    await set_test_flags(clean_db, TOPUP_ENABLED=False)
    async with tx(app_engine) as conn:
        await mark_order_paid(conn, order_id)
        await credit(
            conn,
            user_id,
            S(5000),
            LedgerType.TOPUP_CREDIT,
            RefType.TOPUP_ORDER,
            order_id,
            f"topup:{order_id}",
        )
    assert (
        await _count(app_engine, "SELECT balance_santim FROM wallets WHERE user_id = :u", u=user_id) == 5000
    )


async def test_test_credit_keeps_its_own_env_guard(app_engine: AsyncEngine) -> None:
    """TEST_CREDIT is not flag-gated (its guard is `deployment.env`), so tests can fund wallets while OFF."""
    user_id = await _user(app_engine, balance=100)
    assert await _count(app_engine, "SELECT balance_santim FROM wallets WHERE user_id = :u", u=user_id) == 100


# ---------------------------------------------------------------- ON, fail closed, kill switch, bypass
@pytest.mark.usefixtures("paid_flags_on")
async def test_paid_inserts_ok_when_on(app_engine: AsyncEngine) -> None:
    user_id = await _user(app_engine)
    async with tx(app_engine) as conn:
        await _raw_paid_debit(conn, user_id, "BID_DEBIT")
        await conn.execute(TOPUP_INSERT, {"id": uuid7(), "u": user_id})
    assert await _count(app_engine, "SELECT count(*) FROM topup_orders") == 1


@pytest.mark.parametrize("key", ["PAID_BIDDING_ENABLED", "TOPUP_ENABLED"])
async def test_missing_flag_row_fails_closed(
    app_engine: AsyncEngine, paid_flags_on: DbUrls, migrator_engine: AsyncEngine, key: str
) -> None:
    async with migrator_engine.begin() as conn:
        await conn.execute(text("DELETE FROM feature_flags WHERE key = :k"), {"k": key})
    user_id = await _user(app_engine)
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            if key == "TOPUP_ENABLED":
                await conn.execute(TOPUP_INSERT, {"id": uuid7(), "u": user_id})
            else:
                await _raw_paid_debit(conn, user_id, "BID_DEBIT")
    assert sqlstate_of(err.value) == FLAG_OFF_SQLSTATE


async def test_flag_switched_off_mid_transaction_blocks_debit(
    app_engine: AsyncEngine, paid_flags_on: DbUrls
) -> None:
    """The kill switch: a transaction that began while the flag was ON can't debit after it is turned OFF."""
    user_id = await _user(app_engine, balance=1000)
    with pytest.raises(ProblemError) as err:
        async with tx(app_engine) as conn:
            now = await db_now(conn)  # the transaction is open and has read state
            await set_test_flags(paid_flags_on, PAID_BIDDING_ENABLED=False)  # committed by another session
            await spend(conn, user_id, S(200), LedgerType.BID_DEBIT, RefType.BID, uuid7(), "late", now)
    assert err.value.code == "FLAG_OFF"


@pytest.mark.parametrize(
    "sql",
    [
        "ALTER TABLE ledger_entries DISABLE TRIGGER ledger_entries_paid_flag",
        "ALTER TABLE topup_orders DISABLE TRIGGER topup_orders_topup_flag",
        "DROP TRIGGER ledger_entries_paid_flag ON ledger_entries",
        "SET session_replication_role = replica",
        "UPDATE feature_flags SET enabled = true",
        "CREATE OR REPLACE FUNCTION require_feature_flag() RETURNS trigger LANGUAGE plpgsql "
        "AS $$ BEGIN RETURN NEW; END $$",
    ],
)
async def test_app_role_cannot_bypass_trigger(app_engine: AsyncEngine, sql: str) -> None:
    with pytest.raises(DBAPIError) as err:
        async with app_engine.begin() as conn:
            await conn.execute(text(sql))
    assert sqlstate_of(err.value) == "42501"  # insufficient_privilege (must be owner / superuser)


async def test_trigger_function_is_hardened(migrator_engine: AsyncEngine) -> None:
    async with migrator_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT p.proconfig, p.prosecdef, pg_get_userbyid(p.proowner), "
                    "has_function_privilege('drop_app', p.oid, 'EXECUTE') "
                    "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                    "WHERE n.nspname = 'public' AND p.proname = 'require_feature_flag'"
                )
            )
        ).one()
        triggers = {
            str(name): (str(table), bool(enabled))
            for name, table, enabled in await conn.execute(
                text(
                    "SELECT t.tgname, c.relname, t.tgenabled = 'O' FROM pg_trigger t "
                    "JOIN pg_class c ON c.oid = t.tgrelid WHERE t.tgname IN "
                    "('ledger_entries_paid_flag', 'topup_orders_topup_flag')"
                )
            )
        }
    config, security_definer, owner, app_can_execute = row
    assert config == ["search_path=pg_catalog, pg_temp"]
    assert security_definer is False
    assert owner == "drop_migrator"
    assert app_can_execute is False
    assert triggers == {
        "ledger_entries_paid_flag": ("ledger_entries", True),
        "topup_orders_topup_flag": ("topup_orders", True),
    }


async def test_flag_check_uses_committed_state_only(app_engine: AsyncEngine, paid_flags_on: DbUrls) -> None:
    """A flag turned ON in an uncommitted migrator transaction neither opens the gate nor blocks the reader
    (the trigger takes no lock on the flag row)."""
    await set_test_flags(paid_flags_on, PAID_BIDDING_ENABLED=False)
    user_id = await _user(app_engine)
    migrator = create_engine(paid_flags_on.migrator, pool_size=1, max_overflow=0)
    try:
        async with migrator.connect() as mconn:
            trans = await mconn.begin()
            await mconn.execute(
                text("UPDATE feature_flags SET enabled = true WHERE key = 'PAID_BIDDING_ENABLED'")
            )
            with pytest.raises(DBAPIError):
                async with tx(app_engine) as conn:
                    await _raw_paid_debit(conn, user_id, "BID_DEBIT")
            await trans.rollback()
    finally:
        await migrator.dispose()

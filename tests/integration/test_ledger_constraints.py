"""DB-level guards on ledger_entries: type/sign CHECKs, never negative, TEST_CREDIT guard (plan K4, K6)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.money import Santim
from app.modules.wallet.interface import LedgerType, RefType, credit
from app.shared.db import tx
from app.shared.ids import uuid7
from tests._db import DbUrls, insert_paid_topup_order, insert_user

pytestmark = pytest.mark.slow


@pytest.fixture(autouse=True)
def _paid_flags(paid_flags_on: DbUrls) -> None:
    """ADR-009: these tests move ETB (BID_DEBIT / ENTRY_FEE_DEBIT), so the paid flags are switched ON."""


INSERT = text(
    "INSERT INTO ledger_entries (id, user_id, type, amount_santim, balance_before_santim, "
    "balance_after_santim, "
    "ref_type, ref_id, idempotency_key, wallet_version) VALUES (:id, :u, :t, :a, :b, :af, :rt, :rid, :k, 1)"
)


async def _try(engine: AsyncEngine, **values: object) -> None:
    async with tx(engine) as conn:
        u = await insert_user(conn)
    row = {
        "id": uuid7(),
        "u": u,
        "t": "TEST_CREDIT",  # B04: a TOPUP_CREDIT must point at a PAID order (0002), so use TEST_CREDIT
        "a": 100,
        "b": 0,
        "af": 100,
        "rt": "TEST",
        "rid": uuid7(),
        "k": "k",
    } | values
    async with tx(engine) as conn:
        await conn.execute(INSERT, row)


async def test_valid_row_passes(app_engine: AsyncEngine) -> None:
    await _try(app_engine)


@pytest.mark.parametrize(
    "values",
    [
        {"t": "BID_DEBIT", "a": 100, "af": 100},  # debit with positive amount
        {"t": "TEST_CREDIT", "a": -100, "b": 100, "af": 0},  # credit with negative amount
        {"t": "ADMIN_ADJUSTMENT", "a": 0, "af": 0},
        {"t": "BONUS", "a": 100},  # unknown type
        {"rt": "SOMETHING"},  # unknown ref type
        {"af": 101},  # after != before + amount
        {"t": "BID_DEBIT", "a": -100, "b": 0, "af": -100},  # negative balance
        {"k": ""},
        {"t": "BID_DEBIT", "a": -100, "b": 100, "af": 0},  # BID_DEBIT must reference a BID
        {"t": "DROP_CANCEL_REFUND", "rt": "BID"},  # a refund must name the debit it reverses
        {"rt": "DROP"},  # no such ref type any more
        {"b": 199_950, "af": 200_050},  # above the hard ceiling
    ],
)
async def test_bad_rows_rejected(app_engine: AsyncEngine, values: dict[str, object]) -> None:
    # the 0002 reversal guard (a check_violation too) fires before the CHECKs for a refund without a debit,
    # and the 0005 approval guard (B07) before them for an ADMIN_ADJUSTMENT
    refused = r"violates check constraint|must give back exactly one debit|needs an approval by two"
    with pytest.raises(DBAPIError, match=refused):
        await _try(app_engine, **values)


async def test_wallet_balance_never_negative_or_above_ceiling(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        u = await insert_user(conn)
    for bad in (-1, 200_001):  # the 0002 wallet guard refuses any non-zero start before the CHECK runs
        with pytest.raises(DBAPIError, match=r"violates check constraint|a wallet starts at balance 0"):
            async with tx(app_engine) as conn:
                await conn.execute(
                    text("INSERT INTO wallets (user_id, balance_santim) VALUES (:u, :b)"), {"u": u, "b": bad}
                )


@pytest.mark.parametrize("env", ["production", None])
async def test_test_credit_rejected_outside_test_envs(
    app_engine: AsyncEngine, migrator_engine: AsyncEngine, env: str | None
) -> None:
    async with migrator_engine.begin() as conn:
        if env is None:
            await conn.execute(text("DELETE FROM deployment"))  # unset → fail closed
        else:
            await conn.execute(text("UPDATE deployment SET env = :e"), {"e": env})
    try:
        async with tx(app_engine) as conn:
            u = uuid.UUID(await insert_user(conn))
        with pytest.raises(DBAPIError, match="TEST_CREDIT is not allowed"):
            async with tx(app_engine) as conn:
                await credit(conn, u, Santim(100), LedgerType.TEST_CREDIT, RefType.TEST, uuid7(), "k")
        async with tx(app_engine) as conn:  # real money types still work
            order = await insert_paid_topup_order(conn, u, 100)
            await credit(conn, u, Santim(100), LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER, order, "k2")
    finally:
        async with migrator_engine.begin() as conn:
            await conn.execute(text("DELETE FROM deployment"))
            await conn.execute(text("INSERT INTO deployment (env) VALUES ('test')"))


@pytest.mark.parametrize("env", ["dev", "test", "staging"])
async def test_test_credit_allowed_in_test_envs(
    app_engine: AsyncEngine, migrator_engine: AsyncEngine, env: str
) -> None:
    async with migrator_engine.begin() as conn:
        await conn.execute(text("UPDATE deployment SET env = :e"), {"e": env})
    async with tx(app_engine) as conn:
        u = uuid.UUID(await insert_user(conn))
        e = await credit(conn, u, Santim(100), LedgerType.TEST_CREDIT, RefType.TEST, uuid7(), "k")
    assert e.balance_after_santim == 100


async def test_session_guc_cannot_bypass_guard(app_engine: AsyncEngine, migrator_engine: AsyncEngine) -> None:
    """The guard ignores session settings an app connection could SET (why plan K6 uses a table)."""
    async with migrator_engine.begin() as conn:
        await conn.execute(text("UPDATE deployment SET env = 'production'"))
    async with tx(app_engine) as conn:
        u = uuid.UUID(await insert_user(conn))
    with pytest.raises(DBAPIError, match="TEST_CREDIT is not allowed"):
        async with tx(app_engine) as conn:
            await conn.execute(text("SET LOCAL drop.env = 'dev'"))
            await credit(conn, u, Santim(100), LedgerType.TEST_CREDIT, RefType.TEST, uuid7(), "k")


async def test_deadline_never_past_hard_stop(app_engine: AsyncEngine) -> None:
    """DB backstop for core.clock.hard_stop (concurrency review S4)."""
    async with tx(app_engine) as conn:
        pid = uuid7()
        await conn.execute(
            text(
                "INSERT INTO products (id, name, specs, condition, cost_santim, reference_evidence, stock) "
                "VALUES (:id, 'p', '{}', 'NEW', 1, '{}', 1)"
            ),
            {"id": pid},
        )
    sql = text(
        "INSERT INTO drops (id, product_id, status, registration_opens_at, start_at, fee_ladder_santim, "
        "phases, max_duration_s, min_registrations, started_at, deadline_at, paused_total_ms) "
        "VALUES (:id, :p, 'LIVE', "
        "'2026-12-01T10:00:00Z', '2026-12-01T12:00:00Z', '{200}', '[]', 3600, 0, '2026-12-01T12:00:00Z', "
        ":deadline, 1500)"
    )
    async with tx(app_engine) as conn:  # exactly at the stop (1 h + 1.5 s of pauses) is fine
        await conn.execute(
            sql, {"id": uuid7(), "p": pid, "deadline": datetime(2026, 12, 1, 13, 0, 1, 500_000, tzinfo=UTC)}
        )
    with pytest.raises(DBAPIError, match="violates check constraint"):
        async with tx(app_engine) as conn:
            await conn.execute(
                sql,
                {"id": uuid7(), "p": pid, "deadline": datetime(2026, 12, 1, 13, 0, 1, 501_000, tzinfo=UTC)},
            )

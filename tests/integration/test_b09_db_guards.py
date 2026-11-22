"""Migration 0006 guards (B09 plan D12), as 0008 leaves them: the database refuses payments that nothing
backs, whatever code path (or bug) issues the statement. Everything here runs as the app role.
No money out (ADR-016): tests/integration/test_b09g_no_returns.py."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.money import Santim
from app.modules.wallet.interface import LedgerType, RefType, credit
from app.shared.db import sqlstate_of, tx
from app.shared.ids import uuid7
from tests._db import (
    DbUrls,
    insert_paid_topup_order,
    insert_payment_event,
    insert_user,
    seed_paid_order,
)

pytestmark = pytest.mark.slow

S = Santim
PENDING_ORDER = text(
    "INSERT INTO topup_orders (id, user_id, amount_santim, status) VALUES (:id, :u, 1000, 'PENDING')"
)


@pytest.fixture(autouse=True)
def _paid_flags(paid_flags_on: DbUrls) -> None:
    """Creating orders needs TOPUP_ENABLED (ADR-009)."""


async def _user(engine: AsyncEngine, balance: int = 0) -> uuid.UUID:
    async with tx(engine) as conn:
        user_id = uuid.UUID(await insert_user(conn))
        if balance:
            await credit(conn, user_id, S(balance), LedgerType.TEST_CREDIT, RefType.TEST, uuid7(), "start")
    return user_id


def _refused(err: pytest.ExceptionInfo[DBAPIError], message: str) -> None:
    assert sqlstate_of(err.value) == "23514"
    assert message in str(err.value.orig)


# ---------------------------------------------------------------- orders
@pytest.mark.parametrize(
    "values",
    [
        "'PAID', 0, clock_timestamp()",
        "'FAILED', 0, NULL",
        "'PENDING', 100, NULL",
        "'PENDING', 0, clock_timestamp()",
    ],
)
async def test_order_insert_must_be_pending(app_engine: AsyncEngine, values: str) -> None:
    user = await _user(app_engine)
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            await conn.execute(
                text(
                    "INSERT INTO topup_orders (id, user_id, amount_santim, status, refunded_santim, paid_at) "
                    f"VALUES (:id, :u, 1000, {values})"
                ),
                {"id": uuid7(), "u": user},
            )
    _refused(err, "starts PENDING")


@pytest.mark.parametrize(
    "evidence", ["none", "invalid", "other_order", "wrong_source", "no_outcome", "unknown_event"]
)
async def test_paid_needs_evidence(app_engine: AsyncEngine, evidence: str) -> None:
    user, order = await _user(app_engine), uuid7()
    async with tx(app_engine) as conn:
        await conn.execute(
            PENDING_ORDER,
            {"id": order, "u": user},
        )
        event: uuid.UUID | None = await insert_payment_event(
            conn,
            uuid7() if evidence == "other_order" else order,
            valid=evidence != "invalid",
            source="refund" if evidence == "wrong_source" else "query",
        )
    if evidence == "none":
        event = None
    elif evidence == "unknown_event":
        event = uuid7()
    outcome = None if evidence == "no_outcome" else "CREDITED"
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            await conn.execute(
                text(
                    "UPDATE topup_orders SET status = 'PAID', paid_at = clock_timestamp(), "
                    "paid_event_id = :e, credit_outcome = :o WHERE id = :id"
                ),
                {"id": order, "e": event, "o": outcome},
            )
    _refused(err, "needs the verified telebirr event")


@pytest.mark.parametrize("change", ["credit_outcome = 'WAITING'", "client_key = 'k2', request_hash = :h"])
async def test_order_payment_facts_are_frozen(app_engine: AsyncEngine, clean_db: DbUrls, change: str) -> None:
    user = await _user(app_engine)
    order = await seed_paid_order(clean_db, user, 1000)
    params: dict[str, object] = {"id": order}
    if ":h" in change:
        params["h"] = b"\x01" * 32
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            await conn.execute(text(f"UPDATE topup_orders SET {change} WHERE id = :id"), params)
    _refused(err, "is frozen")


async def test_waiting_order_cannot_be_credited(app_engine: AsyncEngine) -> None:
    """Only its move to CREDITED lets the credit in (ADR-016)."""
    user = await _user(app_engine)
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            order = await insert_paid_topup_order(conn, user, 1000, outcome="WAITING")
            await credit(conn, user, S(1000), LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER, order, "t")
    _refused(err, "credited order")


@pytest.mark.parametrize(
    "sql",
    [
        "ALTER TABLE topup_orders DISABLE TRIGGER topup_orders_payment_guard",
        "ALTER TABLE ledger_entries DISABLE TRIGGER ledger_entries_topup_credit_outcome",
        "ALTER TABLE ledger_entries DROP CONSTRAINT ledger_entries_no_returns",
        "ALTER TABLE topup_orders DROP CONSTRAINT topup_orders_no_money_out",
        "DELETE FROM return_refunds",
    ],
)
async def test_app_role_cannot_drop_the_guards(app_engine: AsyncEngine, sql: str) -> None:
    with pytest.raises(DBAPIError) as err:
        async with app_engine.begin() as conn:
            await conn.execute(text(sql))
    assert sqlstate_of(err.value) == "42501"

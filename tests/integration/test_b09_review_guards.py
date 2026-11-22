"""Migration 0007's guards from the B09 reviews (review.md R6, X5, X11, X13), as 0008 leaves them. The refund
and return guards went with the returns (ADR-016).

Everything under test runs as the app role or the read-only role; the superuser only seeds what those roles
can't build one step at a time.
"""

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
)

pytestmark = pytest.mark.slow

S = Santim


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


# ---------------------------------------------------------------- X5: both or neither, at commit
async def test_credited_order_without_credit_cannot_commit(app_engine: AsyncEngine) -> None:
    user = await _user(app_engine)
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            await insert_paid_topup_order(conn, user, 1000)
    _refused(err, "needs its credit")


async def test_waiting_order_commits_without_a_credit(app_engine: AsyncEngine) -> None:
    """ADR-016: paid, and nothing is booked until there is room."""
    user = await _user(app_engine)
    async with tx(app_engine) as conn:
        await insert_paid_topup_order(conn, user, 1000, outcome="WAITING")


@pytest.mark.parametrize("evidence", ["failed_event", "other_amount", "no_report"])
async def test_paid_evidence_says_paid_this_amount(app_engine: AsyncEngine, evidence: str) -> None:
    """M-L1: a FAILED notify of the order was accepted as the proof that it was paid."""
    user, order = await _user(app_engine), uuid7()
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            await conn.execute(
                text(
                    "INSERT INTO topup_orders (id, user_id, amount_santim, status) "
                    "VALUES (:id, :u, 1000, 'PENDING')"
                ),
                {"id": order, "u": user},
            )
            event = await insert_payment_event(
                conn,
                order,
                state={"failed_event": "FAILED", "other_amount": "PAID", "no_report": None}[evidence],
                amount=999 if evidence == "other_amount" else 1000,
            )
            await conn.execute(
                text(
                    "UPDATE topup_orders SET status = 'PAID', paid_at = clock_timestamp(), "
                    "paid_event_id = :e, credit_outcome = 'CREDITED' WHERE id = :id"
                ),
                {"id": order, "e": event},
            )
    _refused(err, "PAID for this amount")


# ---------------------------------------------------------------- X13, S-L4: what the gateway's role can read
@pytest.mark.parametrize(
    "sql",
    [
        "SELECT telebirr_trade_no FROM topup_orders",
        "SELECT telebirr_refund_no FROM return_refunds",
        "SELECT trade_no FROM settlement_items",
        "SELECT response_json FROM idempotency_keys",
        "SELECT * FROM topup_orders",
    ],
)
async def test_readonly_cannot_read_references_or_payloads(readonly_engine: AsyncEngine, sql: str) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        async with readonly_engine.connect() as conn:
            await conn.execute(text(sql))


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE return_refunds SET attempts = attempts",
        "ALTER TABLE topup_orders DISABLE TRIGGER topup_orders_outcome_at_commit",
        "INSERT INTO wallet_returns DEFAULT VALUES",
        "DELETE FROM webhook_messages",
        "UPDATE idempotency_claims SET key = key",
    ],
)
async def test_app_role_cannot_drop_the_guards(app_engine: AsyncEngine, sql: str) -> None:
    with pytest.raises(DBAPIError) as err:
        async with app_engine.begin() as conn:
            await conn.execute(text(sql))
    assert sqlstate_of(err.value) == "42501"

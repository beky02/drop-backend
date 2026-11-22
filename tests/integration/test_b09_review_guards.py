"""Migration 0007: the guards from the B09 reviews (review.md R1, R6, X5, X11, X13). All but the three
`DISABLE TRIGGER` ownership checks fail without it.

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
from app.modules.wallet.interface import LedgerType, RefType, credit, debit
from app.shared.db import sqlstate_of, tx
from app.shared.ids import uuid7
from tests._db import (
    DbUrls,
    insert_paid_topup_order,
    insert_payment_event,
    insert_user,
    seed_paid_order,
    seed_return_refund,
)

pytestmark = pytest.mark.slow

S = Santim
NEW_RETURN = text("INSERT INTO wallet_returns (id, user_id, amount_santim) VALUES (:r, :u, :a)")
NEW_REFUND = text(
    "INSERT INTO return_refunds (id, kind, return_id, order_id, user_id, amount_santim) "
    "VALUES (:id, 'RETURN', :r, :o, :u, :a)"
)
SEND = text("UPDATE return_refunds SET status = 'SENT', attempts = :n WHERE id = :id")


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
async def test_refund_without_debit_cannot_commit(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    """M-M3: a refund the worker would pay out with the wallet untouched."""
    user = await _user(app_engine, 5000)
    order = await seed_paid_order(clean_db, user, 5000)
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            values = {"id": uuid7(), "r": uuid7(), "o": order, "u": user, "a": 5000}
            await conn.execute(NEW_RETURN, values)
            await conn.execute(NEW_REFUND, values)
    _refused(err, "needs its debit")


async def test_credited_order_without_credit_cannot_commit(app_engine: AsyncEngine) -> None:
    user = await _user(app_engine)
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            await insert_paid_topup_order(conn, user, 1000)
    _refused(err, "needs its credit")


async def test_over_cap_order_without_refund_cannot_commit(app_engine: AsyncEngine) -> None:
    user = await _user(app_engine)
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            await insert_paid_topup_order(conn, user, 1000, outcome="OVER_CAP")
    _refused(err, "needs its refund")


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


async def test_over_cap_refund_never_failed(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    """M-L2: neither credited nor refunded."""
    user = await _user(app_engine)
    refund = await seed_return_refund(clean_db, user, 1000, kind="OVER_CAP")
    async with tx(app_engine) as conn:
        await conn.execute(SEND, {"id": refund, "n": 1})
    with pytest.raises(DBAPIError):
        async with tx(app_engine) as conn:
            await conn.execute(
                text("UPDATE return_refunds SET status = 'FAILED' WHERE id = :id"), {"id": refund}
            )


async def test_refund_insert_refuses_repeatable_read(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    """K-11: two snapshots each saw the room."""
    user = await _user(app_engine, 5000)
    order = await seed_paid_order(clean_db, user, 5000)
    async with app_engine.connect() as raw:
        conn = await raw.execution_options(isolation_level="REPEATABLE READ")
        await conn.begin()
        values = {"id": uuid7(), "r": uuid7(), "o": order, "u": user, "a": 4000}
        await conn.execute(NEW_RETURN, values)
        with pytest.raises(DBAPIError) as err:
            await conn.execute(NEW_REFUND, values)
        await conn.rollback()
    _refused(err, "READ COMMITTED")


# ---------------------------------------------------------------- R1: when FAILED and reversed are possible
@pytest.mark.parametrize("what", ["second_attempt", "reported_paid", "from_review"])
async def test_failed_only_when_certain(app_engine: AsyncEngine, clean_db: DbUrls, what: str) -> None:
    user = await _user(app_engine)
    refund = await seed_return_refund(clean_db, user, 1000)
    async with tx(app_engine) as conn:
        await conn.execute(SEND, {"id": refund, "n": 2 if what == "second_attempt" else 1})
        if what == "reported_paid":
            await conn.execute(
                text("UPDATE return_refunds SET reported_paid_at = clock_timestamp() WHERE id = :id"),
                {"id": refund},
            )
        if what == "from_review":
            await conn.execute(
                text("UPDATE return_refunds SET status = 'REVIEW' WHERE id = :id"), {"id": refund}
            )
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            await conn.execute(
                text("UPDATE return_refunds SET status = 'FAILED' WHERE id = :id"), {"id": refund}
            )
    _refused(err, "may only move forward")


async def test_no_reversal_once_reported_paid(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    user = await _user(app_engine, 1000)
    refund = await seed_return_refund(clean_db, user, 1000)
    async with tx(app_engine) as conn:
        entry = await debit(
            conn, user, S(1000), LedgerType.RETURN_TO_TELEBIRR_DEBIT, RefType.RETURN, refund, "r"
        )
        await conn.execute(SEND, {"id": refund, "n": 1})
        await conn.execute(text("UPDATE return_refunds SET status = 'FAILED' WHERE id = :id"), {"id": refund})
        await conn.execute(
            text("UPDATE return_refunds SET reported_paid_at = clock_timestamp() WHERE id = :id"),
            {"id": refund},
        )
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            await credit(
                conn, user, S(1000), LedgerType.RETURN_REVERSAL, RefType.RETURN, refund, "v",
                reverses=entry.id,
            )  # fmt: skip
    _refused(err, "reported paid")


@pytest.mark.parametrize(
    "change", ["reported_paid_at = NULL", "failure_code = 'NOT_PAID'", "failure_code = NULL"]
)
async def test_review_facts_are_sticky(app_engine: AsyncEngine, clean_db: DbUrls, change: str) -> None:
    """M-H3: a stored window code was overwritten by the next message."""
    user = await _user(app_engine)
    refund = await seed_return_refund(clean_db, user, 1000)
    async with tx(app_engine) as conn:
        await conn.execute(SEND, {"id": refund, "n": 1})
        await conn.execute(
            text(
                "UPDATE return_refunds SET status = 'REVIEW', failure_code = 'REFUND_WINDOW_EXPIRED', "
                "reported_paid_at = clock_timestamp() WHERE id = :id"
            ),
            {"id": refund},
        )
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            await conn.execute(text(f"UPDATE return_refunds SET {change} WHERE id = :id"), {"id": refund})
    _refused(err, "may only move forward")


async def test_blocked_order_takes_no_new_refund(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    user = await _user(app_engine, 5000)
    order = await seed_paid_order(clean_db, user, 5000)
    async with tx(app_engine) as conn:
        await conn.execute(
            text("UPDATE topup_orders SET refunds_blocked_at = clock_timestamp() WHERE id = :o"), {"o": order}
        )
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            values = {"id": uuid7(), "r": uuid7(), "o": order, "u": user, "a": 1000}
            await conn.execute(NEW_RETURN, values)
            await conn.execute(NEW_REFUND, values)
    _refused(err, "refund needs")


async def test_reported_paid_keeps_the_room_used(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    """M-M1 (b): a refund reported paid after it failed offered its room again."""
    user = await _user(app_engine, 5000)
    first = await seed_return_refund(clean_db, user, 1000)
    async with tx(app_engine) as conn:
        await conn.execute(SEND, {"id": first, "n": 1})
        await conn.execute(text("UPDATE return_refunds SET status = 'FAILED' WHERE id = :i"), {"i": first})
        await conn.execute(
            text("UPDATE return_refunds SET reported_paid_at = clock_timestamp() WHERE id = :i"), {"i": first}
        )
        order = (
            await conn.execute(text("SELECT order_id FROM return_refunds WHERE id = :i"), {"i": first})
        ).scalar_one()
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            values = {"id": uuid7(), "r": uuid7(), "o": order, "u": user, "a": 1000}
            await conn.execute(NEW_RETURN, values)
            await conn.execute(NEW_REFUND, values)
    _refused(err, "more than the top-up")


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
        "ALTER TABLE return_refunds DISABLE TRIGGER return_refunds_debit_at_commit",
        "ALTER TABLE topup_orders DISABLE TRIGGER topup_orders_outcome_at_commit",
        "ALTER TABLE ledger_entries DISABLE TRIGGER ledger_entries_return_not_paid",
        "DELETE FROM webhook_messages",
        "UPDATE idempotency_claims SET key = key",
    ],
)
async def test_app_role_cannot_drop_the_guards(app_engine: AsyncEngine, sql: str) -> None:
    with pytest.raises(DBAPIError) as err:
        async with app_engine.begin() as conn:
            await conn.execute(text(sql))
    assert sqlstate_of(err.value) == "42501"

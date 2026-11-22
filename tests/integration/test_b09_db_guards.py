"""Migration 0006 guards (B09 plan D12): the database refuses payments, returns and refunds that nothing
backs, whatever code path (or bug) issues the statement. Everything here runs as the app role."""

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
    fail_return_refund,
    insert_paid_topup_order,
    insert_payment_event,
    insert_user,
    seed_paid_order,
    seed_return_refund,
)

pytestmark = pytest.mark.slow

S = Santim
RETURN = LedgerType.RETURN_TO_TELEBIRR_DEBIT
PENDING_ORDER = text(
    "INSERT INTO topup_orders (id, user_id, amount_santim, status) VALUES (:id, :u, 1000, 'PENDING')"
)
REFUND_INSERT = text(
    "INSERT INTO return_refunds (id, kind, return_id, order_id, user_id, amount_santim, status) "
    "VALUES (:id, :k, :r, :o, :u, :a, :s)"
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


@pytest.mark.parametrize("change", ["credit_outcome = 'OVER_CAP'", "client_key = 'k2', request_hash = :h"])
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


async def test_over_cap_order_cannot_be_credited(app_engine: AsyncEngine) -> None:
    """Credited and refunded to telebirr would pay the user twice (plan D2)."""
    user = await _user(app_engine)
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            order = await insert_paid_topup_order(conn, user, 1000, outcome="OVER_CAP")
            await credit(conn, user, S(1000), LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER, order, "t")
    _refused(err, "credited order")


# ---------------------------------------------------------------- returns
@pytest.mark.parametrize("what", ["no_refund", "other_amount", "other_user", "sent", "second_debit"])
async def test_return_debit_needs_refund(app_engine: AsyncEngine, clean_db: DbUrls, what: str) -> None:
    user, other = await _user(app_engine, 5000), await _user(app_engine, 5000)
    refund = await seed_return_refund(clean_db, other if what == "other_user" else user, 1000)
    async with tx(app_engine) as conn:
        if what == "sent":
            await conn.execute(
                text("UPDATE return_refunds SET status = 'SENT', attempts = 1 WHERE id = :id"), {"id": refund}
            )
        if what == "second_debit":
            await debit(conn, user, S(1000), RETURN, RefType.RETURN, refund, "first")
    ref = uuid7() if what == "no_refund" else refund
    amount = S(999 if what == "other_amount" else 1000)
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            await debit(conn, user, amount, RETURN, RefType.RETURN, ref, "r")
    if what == "second_debit":
        assert "ledger_entries_one_debit_per_refund_uq" in str(err.value.orig)
    else:
        _refused(err, "needs its queued refund")


@pytest.mark.parametrize("what", ["queued", "sent", "succeeded", "review", "other_refund"])
async def test_reversal_needs_failed_refund(app_engine: AsyncEngine, clean_db: DbUrls, what: str) -> None:
    user = await _user(app_engine, 5000)
    refund = await seed_return_refund(clean_db, user, 1000)
    second = await seed_return_refund(clean_db, user, 1000)
    async with tx(app_engine) as conn:
        entry = await debit(conn, user, S(1000), RETURN, RefType.RETURN, refund, "r")
        steps = {"sent": ["SENT"], "succeeded": ["SENT", "SUCCEEDED"], "review": ["SENT", "REVIEW"]}
        for status in steps.get(what, []):
            await conn.execute(
                text("UPDATE return_refunds SET status = :s, attempts = 1 WHERE id = :id"),
                {"s": status, "id": refund},
            )
        ref = refund
        if what == "other_refund":  # a FAILED refund of the same amount doesn't back another refund's debit
            ref = second
            await fail_return_refund(conn, ref)
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            await credit(
                conn, user, S(1000), LedgerType.RETURN_REVERSAL, RefType.RETURN, ref, "rv", reverses=entry.id
            )
    _refused(err, "needs its failed refund")


async def test_reversal_of_failed_refund_goes_through(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    user = await _user(app_engine, 5000)
    refund = await seed_return_refund(clean_db, user, 1000)
    async with tx(app_engine) as conn:
        entry = await debit(conn, user, S(1000), RETURN, RefType.RETURN, refund, "r")
        await fail_return_refund(conn, refund)
        back = await credit(
            conn, user, S(1000), LedgerType.RETURN_REVERSAL, RefType.RETURN, refund, "rv", reverses=entry.id
        )
        await conn.execute(
            text("UPDATE return_refunds SET reversal_entry_id = :e WHERE id = :id"),
            {"e": back.id, "id": refund},
        )
    assert back.balance_after_santim == 5000


# ---------------------------------------------------------------- refunds
@pytest.mark.parametrize(
    ("path", "change"),
    [
        ([], "status = 'SUCCEEDED'"),
        ([], "status = 'FAILED'"),
        ([], "status = 'REVIEW'"),
        (["SENT"], "status = 'QUEUED'"),
        (["SENT"], "attempts = 0"),
        (["SENT"], "amount_santim = 1"),
        (["SENT"], "kind = 'OVER_CAP', return_id = NULL"),
        (["SENT", "SUCCEEDED"], "status = 'FAILED'"),
        (["SENT", "SUCCEEDED"], "attempts = 5"),
        (["SENT", "FAILED"], "status = 'SUCCEEDED'"),
        (["SENT", "REVIEW"], "status = 'SENT'"),
    ],
)
async def test_refund_forward_only(
    app_engine: AsyncEngine, clean_db: DbUrls, path: list[str], change: str
) -> None:
    user = await _user(app_engine)
    refund = await seed_return_refund(clean_db, user, 1000)
    async with tx(app_engine) as conn:
        for status in path:
            await conn.execute(
                text("UPDATE return_refunds SET status = :s, attempts = 1 WHERE id = :id"),
                {"s": status, "id": refund},
            )
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            await conn.execute(text(f"UPDATE return_refunds SET {change} WHERE id = :id"), {"id": refund})
    _refused(err, "may only move forward")


@pytest.mark.parametrize(
    "what", ["not_queued", "pending_order", "other_users_order", "over_cap_order", "over_cap_part"]
)
async def test_refund_insert_rules(app_engine: AsyncEngine, clean_db: DbUrls, what: str) -> None:
    user, other = await _user(app_engine), await _user(app_engine)
    order, return_id = uuid7(), uuid7()
    async with tx(app_engine) as conn:
        if what == "pending_order":
            await conn.execute(
                PENDING_ORDER,
                {"id": order, "u": user},
            )
        else:
            owner = other if what == "other_users_order" else user
            outcome = "OVER_CAP" if what.startswith("over_cap") else "CREDITED"
            order = await seed_paid_order(clean_db, owner, 1000, outcome=outcome)
        await conn.execute(
            text("INSERT INTO wallet_returns (id, user_id, amount_santim) VALUES (:id, :u, 500)"),
            {"id": return_id, "u": user},
        )
    over_cap = what == "over_cap_part"
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            await conn.execute(
                REFUND_INSERT,
                {
                    "id": uuid7(),
                    "k": "OVER_CAP" if over_cap else "RETURN",
                    "r": None if over_cap else return_id,
                    "o": order,
                    "u": user,
                    "a": 500,
                    "s": "SENT" if what == "not_queued" else "QUEUED",
                },
            )
    _refused(err, "refund")


async def test_refund_room_never_exceeded(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    user = await _user(app_engine, 5000)
    order = await seed_paid_order(clean_db, user, 1000)

    async def refund(amount: int) -> uuid.UUID:
        return_id, refund_id = uuid7(), uuid7()
        async with tx(app_engine) as conn:
            await conn.execute(
                text("INSERT INTO wallet_returns (id, user_id, amount_santim) VALUES (:id, :u, :a)"),
                {"id": return_id, "u": user, "a": amount},
            )
            values = {"id": refund_id, "k": "RETURN", "r": return_id, "o": order, "u": user, "a": amount}
            await conn.execute(REFUND_INSERT, {**values, "s": "QUEUED"})
            await debit(conn, user, S(amount), RETURN, RefType.RETURN, refund_id, f"r:{refund_id}")
        return refund_id

    first = await refund(700)
    with pytest.raises(DBAPIError) as err:
        await refund(301)
    _refused(err, "more than the top-up")
    async with tx(app_engine) as conn:
        await fail_return_refund(conn, first)
    await refund(1000)  # a FAILED refund gives its room back


@pytest.mark.parametrize(
    "sql",
    [
        "ALTER TABLE topup_orders DISABLE TRIGGER topup_orders_payment_guard",
        "ALTER TABLE return_refunds DISABLE TRIGGER return_refunds_write_guard",
        "ALTER TABLE ledger_entries DISABLE TRIGGER ledger_entries_return_link",
        "DROP INDEX ledger_entries_one_debit_per_refund_uq",
        "DELETE FROM return_refunds",
    ],
)
async def test_app_role_cannot_drop_the_guards(app_engine: AsyncEngine, sql: str) -> None:
    with pytest.raises(DBAPIError) as err:
        async with app_engine.begin() as conn:
            await conn.execute(text(sql))
    assert sqlstate_of(err.value) == "42501"

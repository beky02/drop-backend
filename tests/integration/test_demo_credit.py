"""B16a (plan §3.3): `wallet.demo_credit`, the one way demo money goes in. A `TEST_CREDIT` with ref `TEST`,
under the ETB 1,000 cap, idempotent on its ledger key. Where the database refuses it (0001's guard, fail
closed outside dev, test and staging) the refusal is 409 `FLAG_OFF`, never a 500, and nothing is written."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.money import BALANCE_CAP_SANTIM, Santim
from app.modules.wallet.interface import LedgerType, RefType, demo_credit, get_balance
from app.shared.db import tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.ids import uuid7
from tests._db import insert_user

pytestmark = pytest.mark.slow

KEY = "signup:demo-credit"


async def _user(engine: AsyncEngine) -> uuid.UUID:
    async with tx(engine) as conn:
        return uuid.UUID(await insert_user(conn))


async def _rows(engine: AsyncEngine, user_id: uuid.UUID) -> int:
    async with engine.connect() as conn:
        sql = text("SELECT count(*) FROM ledger_entries WHERE user_id = :u")
        return int((await conn.execute(sql, {"u": user_id})).scalar_one())


@pytest.fixture
async def production_database(migrator_engine: AsyncEngine) -> AsyncIterator[None]:
    """The database says production while the process says test (what start-up refuses: a disagreement)."""
    async with migrator_engine.begin() as conn:
        await conn.execute(text("UPDATE deployment SET env = 'production'"))
    try:
        yield
    finally:
        async with migrator_engine.begin() as conn:
            await conn.execute(text("DELETE FROM deployment"))
            await conn.execute(text("INSERT INTO deployment (env) VALUES ('test')"))


async def test_demo_credit_books_test_credit_once(app_engine: AsyncEngine) -> None:
    user = await _user(app_engine)
    async with tx(app_engine) as conn:
        entry = await demo_credit(conn, user, Santim(5000), ref_id=user, idem_key=KEY)
    assert (entry.type, entry.ref_type, entry.ref_id) == (LedgerType.TEST_CREDIT, RefType.TEST, user)
    assert (entry.amount_santim, entry.balance_after_santim, entry.wallet_version) == (5000, 5000, 1)
    assert not entry.replayed
    async with tx(app_engine) as conn:
        again = await demo_credit(conn, user, Santim(5000), ref_id=user, idem_key=KEY)
        assert await get_balance(conn, user) == 5000
    assert again.replayed and again.id == entry.id
    assert await _rows(app_engine, user) == 1


async def test_demo_credit_over_the_cap_is_409_balance_cap(app_engine: AsyncEngine) -> None:
    user = await _user(app_engine)
    async with tx(app_engine) as conn:
        await demo_credit(conn, user, Santim(BALANCE_CAP_SANTIM), ref_id=user, idem_key=KEY)
    with pytest.raises(ProblemError) as refused:
        async with tx(app_engine) as conn:
            ref = uuid7()
            await demo_credit(conn, user, Santim(100), ref_id=ref, idem_key=f"test-credit:{ref}")
    assert (refused.value.code, refused.value.status) == (ErrorCode.BALANCE_CAP, 409)
    assert await _rows(app_engine, user) == 1


@pytest.mark.usefixtures("production_database")
async def test_database_refusal_is_409_flag_off(app_engine: AsyncEngine) -> None:
    user = await _user(app_engine)
    with pytest.raises(ProblemError) as refused:
        async with tx(app_engine) as conn:
            await demo_credit(conn, user, Santim(5000), ref_id=user, idem_key=KEY)
    assert (refused.value.code, refused.value.status) == (ErrorCode.FLAG_OFF, 409)
    assert await _rows(app_engine, user) == 0
    async with app_engine.connect() as conn:
        assert await get_balance(conn, user) == 0

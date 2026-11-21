"""B03 criterion 3: 200 concurrent 1-santim debits on a 100-santim wallet → exactly 100 succeed."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text

from app.core.money import Santim
from app.modules.invariants.interface import check_all
from app.modules.wallet.interface import LedgerType, RefType, credit, debit
from app.shared.db import create_engine, snapshot, tx
from app.shared.errors import ProblemError
from app.shared.ids import uuid7
from tests._db import DbUrls, approved_adjustment, insert_user

pytestmark = pytest.mark.slow

N_DEBITS = 200
START_SANTIM = 100


async def test_200_concurrent_debits_exactly_100_succeed(clean_db: DbUrls) -> None:
    engine = create_engine(clean_db.app, pool_size=20, max_overflow=0)  # queue depth well under lock_timeout
    readonly = create_engine(clean_db.readonly, pool_size=1, max_overflow=0)
    try:
        async with tx(engine) as conn:
            u = uuid.UUID(await insert_user(conn))
            await credit(conn, u, Santim(START_SANTIM), LedgerType.TEST_CREDIT, RefType.TEST, uuid7(), "seed")
            # B07: an ADMIN_ADJUSTMENT needs its own two-admin approval (one ledger entry per approval)
            approvals = [await approved_adjustment(conn, u, -1) for _ in range(N_DEBITS)]

        start = asyncio.Event()

        async def one(i: int) -> str:
            await start.wait()
            try:
                async with tx(engine) as conn:
                    # not BID_DEBIT: a BID_DEBIT with no bid is itself an invariant violation
                    await debit(
                        conn, u, Santim(1), LedgerType.ADMIN_ADJUSTMENT, RefType.ADMIN, approvals[i], f"d-{i}"
                    )
                return "OK"
            except ProblemError as e:
                return str(e.code)

        tasks = [asyncio.create_task(one(i)) for i in range(N_DEBITS)]
        start.set()
        outcomes = await asyncio.gather(*tasks)

        assert outcomes.count("OK") == 100
        assert outcomes.count("INSUFFICIENT_FUNDS") == 100
        async with tx(engine) as conn:
            balance = (
                await conn.execute(text("SELECT balance_santim FROM wallets WHERE user_id=:u"), {"u": u})
            ).scalar_one()
            total, n, debits = (
                await conn.execute(
                    text(
                        "SELECT sum(amount_santim), count(*), count(*) FILTER (WHERE amount_santim < 0) "
                        "FROM ledger_entries WHERE user_id=:u"
                    ),
                    {"u": u},
                )
            ).one()
            afters = [
                int(r[0])
                for r in await conn.execute(
                    text(
                        "SELECT balance_after_santim FROM ledger_entries "
                        "WHERE user_id=:u AND amount_santim < 0 "
                        "ORDER BY wallet_version"
                    ),
                    {"u": u},
                )
            ]
        assert balance == 0
        assert (int(total), n, debits) == (0, 101, 100)
        assert afters == list(range(99, -1, -1))  # one strictly serial chain: 99, 98, … 0
        async with snapshot(readonly) as conn:
            assert await check_all(conn) == []
    finally:
        await engine.dispose()
        await readonly.dispose()

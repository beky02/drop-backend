"""B09c (R13 = A): a join waits a true 50 ms for its wallet while it holds the drop `FOR SHARE`.

A chain of writers on the wallet can't stretch it (K2-9): the bound is one `statement_timeout` on the wallet
statement, not a `lock_timeout` per wait. The drop is measured from outside by a probe that takes the row
`FOR UPDATE`, as the engine's start or an admin command does: its longest wait must stay under 50 + 25 ms.

B13a (H1): the coarse bound alone (300 ms, now 500) doesn't tell the join from the one before B09c, which
waits about 250 ms under this chain, gets the wallet and answers 201. So the test also requires the misses:
B09c's join answered 503 in 20 of 20 trials, the old one never does.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.modules.registrations.service import entry_key, join
from app.shared.db import tx
from app.shared.errors import ProblemError
from app.shared.idempotency import request_hash
from tests._drops import insert_drop, insert_product
from tests._payments import PayRig
from tests._perf import report
from tests._wallet_wait import DROP_WAIT_GUARD_MS, TRIALS, drop_probe, wallet_chain

pytestmark = pytest.mark.slow

JOIN_GUARD_MS = 50.0 + DROP_WAIT_GUARD_MS
# B13 (D1 = A): `make verify`'s bound still tells B09c's join from the one before it (2 s per wait, chained);
# `make perf` keeps the tight one.
# B13a: 500 ms (it was 300): the old join waited 214-268 ms here, under either cap, and only MIN_MISSES fails
# it. The cap still rules out a join that holds the drop for a lock wait, at 7x today's worst (71.8 ms).
COARSE_JOIN_WAIT_MS = 500.0
MIN_MISSES = TRIALS // 2  # B13a H1: far from both B09c's 20 of 20 and the old join's 0
FEE = 1000


async def _open_drop(pay: PayRig) -> uuid.UUID:
    async with tx(pay.engine) as conn:
        product = await insert_product(conn)
        drop, _ = await insert_drop(conn, product, entry_fee_santim=FEE, start_in=timedelta(hours=2))
    return drop


async def _join(pay: PayRig, user: uuid.UUID, drop: uuid.UUID, key: str) -> int:
    """The join as the router runs it (its own `tx()`), below the per-user rate limit: the status."""
    req_hash = request_hash("POST", f"/drops/{drop}/registrations", None)
    try:
        async with tx(pay.engine) as conn:
            return (await join(conn, user, drop, key, req_hash)).status_code
    except ProblemError as exc:
        assert exc.status == 503, exc
        assert exc.retry_after == 1
        return exc.status


async def _left_nothing(pay: PayRig, user: uuid.UUID, drop: uuid.UUID, key: str) -> None:
    regs = "SELECT count(*) FROM registrations WHERE drop_id = :d AND user_id = :u"
    assert await pay.count(regs, d=drop, u=user) == 0
    entries = "SELECT count(*) FROM ledger_entries WHERE user_id = :u AND idempotency_key = :k"
    assert await pay.count(entries, u=user, k=entry_key(drop)) == 0
    keys = "SELECT count(*) FROM idempotency_keys WHERE user_id = :u AND key = :k"
    assert await pay.count(keys, u=user, k=key) == 0


async def test_join_wallet_wait_is_a_true_50_ms_under_a_chain(pay: PayRig) -> None:
    await _true_50_ms_under_a_chain(pay, COARSE_JOIN_WAIT_MS)


@pytest.mark.perf
async def test_join_wallet_wait_is_a_true_50_ms_under_a_chain_tight(pay: PayRig) -> None:
    await _true_50_ms_under_a_chain(pay, JOIN_GUARD_MS, report_as="join_chain")


async def _true_50_ms_under_a_chain(pay: PayRig, guard_ms: float, report_as: str | None = None) -> None:
    _, user = await pay.user()
    await pay.fund(user, 50_000)
    drops = [await _open_drop(pay) for _ in range(TRIALS)]
    longest: list[float] = []
    busy: list[tuple[uuid.UUID, str]] = []
    async with wallet_chain(pay, user):
        for drop in drops:
            key = str(uuid.uuid4())
            async with drop_probe(pay, drop) as waits:
                status = await _join(pay, user, drop, key)
            longest.append(round(max(waits, default=0.0), 1))
            assert status in (201, 503)
            if status == 503:
                await _left_nothing(pay, user, drop, key)
                busy.append((drop, key))
    print("\nB09c criterion 5: longest drop wait per join (ms)", sorted(longest), "busy", len(busy))  # noqa: T201
    if report_as:
        figures = {"max_ms": max(longest), "p50_ms": sorted(longest)[len(longest) // 2], "misses": len(busy)}
        report("wallet_wait", figures, key=report_as)
    assert max(longest) < guard_ms, longest
    assert len(busy) >= MIN_MISSES, (len(busy), longest)  # the old join never misses: it waits and gets it
    for drop, key in busy:  # nothing was stored: the same key is judged again
        assert await _join(pay, user, drop, key) == 201


async def test_join_waits_for_a_brief_holder(pay: PayRig) -> None:
    _, user = await pay.user()
    await pay.fund(user, 50_000)
    drop = await _open_drop(pay)

    async def hold() -> None:
        async with tx(pay.engine) as conn:
            await conn.execute(text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": user})
            await asyncio.sleep(0.02)

    holder = asyncio.create_task(hold())
    await asyncio.sleep(0.005)
    assert await _join(pay, user, drop, str(uuid.uuid4())) == 201
    await holder
    regs = "SELECT count(*) FROM registrations WHERE drop_id = :d AND user_id = :u"
    assert await pay.count(regs, d=drop, u=user) == 1

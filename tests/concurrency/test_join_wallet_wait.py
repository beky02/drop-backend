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
import time
import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.modules.registrations import service as registrations
from app.modules.registrations.service import JOIN_IN_PROGRESS, entry_key, join
from app.modules.wallet.interface import spend as wallet_spend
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
    """The join as the router runs it (B20a: the service owns its transactions), below the per-user rate
    limit: the status. These drops start in 2 h, so every join here takes the drop `FOR SHARE` (B09c's
    50 ms)."""
    return (await _join_answer(pay, user, drop, key))[0]


async def _join_answer(pay: PayRig, user: uuid.UUID, drop: uuid.UUID, key: str) -> tuple[int, str | None]:
    """The status and, for a 503, its detail (the join gate's or the wallet's)."""
    req_hash = request_hash("POST", f"/drops/{drop}/registrations", None)
    try:
        return (await join(pay.engine, user, drop, key, req_hash, may_retry=None)).status_code, None
    except ProblemError as exc:
        assert exc.status == 503, exc
        assert exc.retry_after == 1
        return exc.status, exc.detail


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
async def test_join_wallet_wait_is_a_true_50_ms_under_a_chain_tight(
    pay: PayRig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B09l finding 4: the guard (50 + 25 ms) stays as it is; the report says which part of the hold grew, the
    wallet wait (the join's `spend`) or the rest."""
    spends: list[float] = []

    async def timed_spend(*args: Any, **kwargs: Any) -> Any:
        began = time.perf_counter()
        try:
            return await wallet_spend(*args, **kwargs)
        finally:
            spends.append((time.perf_counter() - began) * 1000)

    monkeypatch.setattr(registrations, "spend", timed_spend)
    await _true_50_ms_under_a_chain(pay, JOIN_GUARD_MS, report_as="join_chain", spends=spends)


async def _true_50_ms_under_a_chain(
    pay: PayRig, guard_ms: float, report_as: str | None = None, spends: list[float] | None = None
) -> None:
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
        if spends is not None and len(spends) == len(longest):  # B09l finding 4: the hold in its two parts
            figures["wallet_wait_max_ms"] = round(max(spends), 1)
            figures["rest_max_ms"] = round(max(w - s for w, s in zip(longest, spends, strict=True)), 1)
        report("wallet_wait", figures, key=report_as)
    assert max(longest) < guard_ms, longest
    assert len(busy) >= MIN_MISSES, (len(busy), longest)  # the old join never misses: it waits and gets it
    for drop, key in busy:  # nothing was stored: the same key is judged again
        assert await _join(pay, user, drop, key) == 201


# ---------------------------------------------------------------- B09l finding 1 (criterion 1)
BURST = 20  # one user's join + leave limit per minute (ADR-011): what one account can send at once
# B09l: `make verify`'s cap tells the gate from the queue it replaces (about BURST × 55 ms, 1.1 s, before it);
# `make perf` keeps the tight 50 + 25 ms, as for one join under a chain.
COARSE_BURST_WAIT_MS = 500.0


@pytest.mark.parametrize("one_key", [False, True], ids=["keys", "one_key"])
async def test_one_users_joins_hold_the_drop_once(pay: PayRig, one_key: bool) -> None:
    await _burst_holds_the_drop_once(pay, COARSE_BURST_WAIT_MS, one_key=one_key)


@pytest.mark.perf
@pytest.mark.parametrize("one_key", [False, True], ids=["keys", "one_key"])
async def test_one_users_joins_hold_the_drop_once_tight(pay: PayRig, one_key: bool) -> None:
    report_as = "join_burst_one_key" if one_key else "join_burst"
    await _burst_holds_the_drop_once(pay, JOIN_GUARD_MS, report_as=report_as, one_key=one_key)


async def _burst_holds_the_drop_once(
    pay: PayRig, guard_ms: float, report_as: str | None = None, *, one_key: bool
) -> None:
    """BURST joins of one user to one drop, all at once, while the user's wallet is held: the drop is held for
    one join's 50 ms, not BURST of them. Before B09l each had its own 50 ms in turn: with their own keys in
    the insert's queue, with one key (B09l review) on the key lock, since a failed join stores nothing."""
    _, user = await pay.user()
    await pay.fund(user, 50_000)
    drop = await _open_drop(pay)
    keys = [str(uuid.uuid4())] * BURST if one_key else [str(uuid.uuid4()) for _ in range(BURST)]
    async with tx(pay.engine) as holder:
        await holder.execute(text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": user})
        async with drop_probe(pay, drop) as waits:
            burst = await asyncio.gather(*(_join_answer(pay, user, drop, key) for key in keys))
    longest = round(max(waits, default=0.0), 1)
    turned_away = sum(detail == JOIN_IN_PROGRESS for _, detail in burst)
    print(f"\nB09l criterion 1: {BURST} joins, longest drop wait {longest} ms, {turned_away} gate 503s")  # noqa: T201
    if report_as:
        report("wallet_wait", {"max_ms": longest, "gate_503s": turned_away}, key=report_as)
    assert [status for status, _ in burst] == [503] * BURST  # the wallet is held throughout
    assert longest < guard_ms, sorted(waits)[-5:]
    # B09l review: the longest wait alone can't tell the gate from a waiting lock (the probe gets in at each
    # hand-off); the gate turns the others away at once, a waiting lock never does
    assert turned_away >= BURST // 2, burst
    for key in set(keys):
        await _left_nothing(pay, user, drop, key)
    answers = [await _join(pay, user, drop, key) for key in keys]  # nothing was stored: judged again
    joined = [201] * BURST if one_key else [200] * (BURST - 1) + [201]  # one key: then its replays
    assert sorted(answers) == joined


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

"""B09b: a lost notify is credited within 5 minutes under a backlog, one failed query and a deploy.

From `docs/tasks/B09/probes/concurrency.py.txt` (N1, N2, N4, N6, N7), with R12 = A (payable orders first) and
K2-5, K2-10. Each test reads only what a run did: who was asked, in what order, what the DB holds and what
alerted.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import event

import app.modules.topups.reconcile as reconcile_mod
from app.entrypoints.worker import reconcile_topups
from app.modules.topups import repo
from app.shared.db import create_engine, db_now_ms, tx
from app.shared.ports import OrderStatus, TelebirrUnavailable
from tests._db import insert_user
from tests._payments import PayRig
from tests._perf import report

pytestmark = pytest.mark.slow
QUEUE_BUILD_GUARD_MS = 3000  # B09b criterion 1
CLAIM_GUARD_MS = 50

# Due orders of many users, `age` seconds old, due since 10 s.
DUE = (
    "INSERT INTO topup_orders (id, user_id, amount_santim, status, created_at, next_check_at) "
    "SELECT gen_random_uuid(), (CAST(:users AS uuid[]))[1 + n % cardinality(CAST(:users AS uuid[]))], 100, "
    "'PENDING', date_trunc('milliseconds', clock_timestamp()) - make_interval(secs => :age), "
    "date_trunc('milliseconds', clock_timestamp()) - make_interval(secs => :since) "
    "FROM generate_series(1, CAST(:n AS int)) AS n"
)
HISTORY = (
    "INSERT INTO topup_orders (id, user_id, amount_santim, status, created_at, paid_at) "
    "SELECT gen_random_uuid(), (CAST(:users AS uuid[]))[1 + n % cardinality(CAST(:users AS uuid[]))], 100, "
    "'PAID', date_trunc('milliseconds', clock_timestamp()) - interval '9 days', "
    "date_trunc('milliseconds', clock_timestamp()) - interval '9 days' "
    "FROM generate_series(1, 200000) AS n"
)
OLD_S, YOUNG_S = 30 * 60, 5 * 60


async def users_of(pay: PayRig, n: int) -> list[str]:
    async with tx(pay.engine) as conn:
        return [str(await insert_user(conn)) for _ in range(n)]


async def due(pay: PayRig, users: list[str], n: int, *, age: int = OLD_S, since: int = 10) -> None:
    await pay.as_superuser(DUE, users=users, n=n, age=age, since=since)


class Unpaid:
    """telebirr: still pending, after `latency_s`. Records who was asked, in order."""

    def __init__(self, latency_s: float = 0.005) -> None:
        self.asked: list[uuid.UUID] = []
        self.latency_s = latency_s

    async def query_order(self, order_id: uuid.UUID) -> OrderStatus:
        self.asked.append(order_id)
        await asyncio.sleep(self.latency_s)
        return OrderStatus(order_id, "PENDING", 100, None, None)


class Down(Unpaid):
    async def query_order(self, order_id: uuid.UUID) -> OrderStatus:
        self.asked.append(order_id)
        raise TelebirrUnavailable("503")


class Gate(Unpaid):
    def __init__(self) -> None:
        super().__init__()
        self.got = asyncio.Event()

    async def query_order(self, order_id: uuid.UUID) -> OrderStatus:
        self.asked.append(order_id)
        self.got.set()
        await asyncio.Event().wait()  # never answers
        raise AssertionError


@pytest.fixture
def alerts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []
    monkeypatch.setattr("sentry_sdk.capture_message", lambda message, **_: seen.append(message))
    return seen


async def one_order(pay: PayRig, n: int, *, age_s: int, due_for_s: int = 1) -> uuid.UUID:
    """An order of its own user, `age_s` old and due for `due_for_s` (the newest due of all by default)."""
    session, _ = await pay.user(n)
    order = await pay.order(session)
    await pay.age_order(order, 120 + due_for_s)  # due 2 minutes after creation
    await pay.as_superuser(
        "UPDATE topup_orders SET created_at = created_at - make_interval(secs => :s) WHERE id = :id",
        s=age_s - 120 - due_for_s,
        id=order,
    )
    return order


# ---------------------------------------------------------------- criterion 1 (K2-1, S2-4)
@pytest.mark.perf  # B13: a run claims for 45 s, so how many it asks depends on the machine
async def test_3000_due_asked_in_one_run_with_stale_stats(pay: PayRig) -> None:
    pay.expect_violations = True  # PAID history with no events behind it
    users = await users_of(pay, 100)
    await pay.as_superuser(HISTORY, users=users)
    await due(pay, users, 50)
    await pay.as_superuser("ANALYZE topup_orders")  # the planner now expects about 50 due
    await due(pay, users, 2950)
    port = Unpaid(latency_s=0.3)
    began = time.monotonic()
    asked = await reconcile_topups(pay.worker_ctx(port))
    run_ms = (time.monotonic() - began) * 1000
    report("b09b_reconcile", {"asked": asked, "run_ms": round(run_ms, 1)}, key="due_3000")
    assert asked == 3000
    assert len(set(port.asked)) == 3000


@pytest.mark.perf  # B13
async def test_claim_cost_with_a_large_backlog(pay: PayRig) -> None:
    """S2-4 (1.9, 23.5 and 130 ms per one-row claim at 1.5k, 20k and 100k due): the queue is built once per
    run, and a claim by primary key costs the same whatever the backlog. Statistics taken at 50 due."""
    users = await users_of(pay, 100)
    await due(pay, users, 50)
    await pay.as_superuser("ANALYZE topup_orders")
    figures: dict[str, dict[str, float]] = {}
    total = 50
    for target in (3_000, 20_000, 100_000):
        await due(pay, users, target - total)
        total = target
        async with pay.engine.connect() as conn:
            now = await db_now_ms(conn)
            began = time.monotonic()
            ids = await repo.due_queue(conn, now, now - timedelta(minutes=20), reconcile_mod.QUEUE_MAX)
            build_ms = (time.monotonic() - began) * 1000
        lease = now + timedelta(seconds=55)
        claims = []
        for n in range(10):
            async with tx(pay.engine) as conn:
                began = time.monotonic()
                got = await repo.claim(conn, ids[n * 24 : (n + 1) * 24], now, lease)
                claims.append((time.monotonic() - began) * 1000)
            assert len(got) == 24
        per_claim = sorted(claims)[len(claims) // 2]
        figures[f"due_{target}"] = {"queue_ms": build_ms, "claim_p50_ms": per_claim}
    report("b09b_reconcile", figures, key="claim_cost")  # the numbers go into ADR-015
    for size, cost in figures.items():
        assert cost["queue_ms"] < QUEUE_BUILD_GUARD_MS, (size, cost)
        assert cost["claim_p50_ms"] < CLAIM_GUARD_MS, (size, cost)


# ---------------------------------------------------------------- criterion 2 (K2-2) and R12 = A
@pytest.mark.parametrize("age_s", [OLD_S, YOUNG_S], ids=["old", "young"])
async def test_one_order_user_asked_within_first_26(pay: PayRig, age_s: int) -> None:
    await due(pay, await users_of(pay, 25), 1000, age=age_s)
    victim = await one_order(pay, 0, age_s=age_s)
    port = Unpaid()
    await reconcile_topups(pay.worker_ctx(port))
    assert len(port.asked) == 1001
    assert port.asked.index(victim) < 26


async def test_r12_young_orders_first(pay: PayRig) -> None:
    """Young (under 20 minutes): still payable, or paid with the notify maybe lost. They go first, fair."""
    await due(pay, await users_of(pay, 10), 200, age=OLD_S, since=100)
    young_users = await users_of(pay, 3)
    await due(pay, young_users, 15, age=YOUNG_S, since=5)  # due later than every old one
    port = Unpaid()
    await reconcile_topups(pay.worker_ctx(port))
    owners = {
        r.id: (str(r.user_id), r.created_at)
        for r in await pay.rows("SELECT id, user_id, created_at FROM topup_orders")
    }
    young = [owners[o][0] in young_users for o in port.asked]
    assert young[:15] == [True] * 15
    assert not any(young[15:])
    assert {owners[o][0] for o in port.asked[:3]} == set(young_users)  # fair inside the group


# ---------------------------------------------------------------- criterion 3 (K2-4, K2-5)
async def _wait_for_second(pay: PayRig, low: int, high: int) -> None:
    for _ in range(700):
        if low <= (await pay.api.db_now()).second <= high:
            return
        await asyncio.sleep(0.1)
    raise AssertionError("the DB clock never got there")


async def test_startup_run_late_in_the_minute(pay: PayRig) -> None:
    """K2-4: a run that starts 32-40 s into the minute (a deploy), and its query fails. The next tick asks
    again. The worker's own alignment: called as the worker calls it."""
    order = await one_order(pay, 0, age_s=1200, due_for_s=100)
    await _wait_for_second(pay, 32, 40)
    await reconcile_mod.reconcile(pay.engine, Down(), timeout_ms=5000, concurrency=24)  # type: ignore[arg-type]
    now = await pay.api.db_now()
    next_tick = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
    await pay.age_order(order, int((next_tick - now).total_seconds()) + 1)  # one second into the next tick
    port = Unpaid()
    await reconcile_mod.reconcile(pay.engine, port, timeout_ms=5000, concurrency=24)  # type: ignore[arg-type]
    assert port.asked == [order]


async def test_failed_query_keeps_its_place(pay: PayRig) -> None:
    """K2-5: under a backlog, an order whose query failed is next in line at the next tick, not behind
    everything that came due after it."""
    order = await one_order(pay, 0, age_s=200, due_for_s=80)
    await reconcile_topups(pay.worker_ctx(Down()))
    await pay.age_order(order, 60)  # the next tick
    await due(pay, await users_of(pay, 30), 30, age=YOUNG_S, since=40)
    port = Unpaid()
    await reconcile_topups(pay.worker_ctx(port))
    assert port.asked[0] == order


# ---------------------------------------------------------------- criterion 4 (K2-6, K2-7)
async def test_outage_alerts(pay: PayRig, alerts: list[str]) -> None:
    orders = [await one_order(pay, n, age_s=900) for n in range(5)]
    await reconcile_topups(pay.worker_ctx(Down()))
    assert "reconciliation queries failing" in alerts
    assert "reconciliation late" not in alerts  # one failure is allowed for
    for order in orders:
        await pay.age_order(order, 60)
    await reconcile_topups(pay.worker_ctx(Down()))
    assert "reconciliation late" in alerts  # a second chance lost: before 300 s is missed


async def test_failed_claim_alerts_and_run_goes_on(pay: PayRig, alerts: list[str]) -> None:
    await due(pay, await users_of(pay, 12), 12)
    claims = 0

    def flaky(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        nonlocal claims
        if "SKIP LOCKED" in statement:
            claims += 1
            if claims == 2:
                raise RuntimeError("one transient error")

    sync_engine = pay.engine.sync_engine
    event.listen(sync_engine, "before_cursor_execute", flaky)
    try:
        port = Unpaid()
        ctx = pay.worker_ctx(port)
        ctx["reconcile_concurrency"] = 2
        await reconcile_topups(ctx)
    finally:
        event.remove(sync_engine, "before_cursor_execute", flaky)
    assert sorted(port.asked) == sorted(set(port.asked))
    assert len(port.asked) == 12
    assert "reconciliation claim failed" in alerts


async def test_deploy_ends_the_leases_of_killed_queries(pay: PayRig) -> None:
    """Review finding 1: arq cancels the run at SIGTERM, killing the calls in flight. Their leases end with
    the run, so the startup run of the same tick asks again: the restart costs no chance."""
    order = await one_order(pay, 0, age_s=1200)
    placed = (await pay.stored_order(order)).next_check_at
    gate = Gate()
    run = asyncio.create_task(reconcile_topups(pay.worker_ctx(gate)))
    await gate.got.wait()
    assert (await pay.stored_order(order)).check_lease_until is not None  # the call is out
    run.cancel()
    await asyncio.gather(run, return_exceptions=True)
    stored = await pay.stored_order(order)
    assert stored.check_lease_until is None
    assert stored.next_check_at == placed  # its place, too
    port = Unpaid()
    await reconcile_topups(pay.worker_ctx(port))  # the new worker's startup run
    assert port.asked == [order]


async def test_cancelled_run_alerts(pay: PayRig, alerts: list[str]) -> None:
    await one_order(pay, 0, age_s=900)
    gate = Gate()
    run = asyncio.create_task(reconcile_topups(pay.worker_ctx(gate)))
    await gate.got.wait()
    run.cancel()
    await asyncio.gather(run, return_exceptions=True)
    assert "reconciliation run cancelled" in alerts


async def test_failed_run_alerts(pay: PayRig, alerts: list[str]) -> None:
    nowhere = create_engine("postgresql+asyncpg://drop:drop@127.0.0.1:1/drop", pool_size=1, max_overflow=0)
    try:
        with pytest.raises(Exception):  # noqa: B017 - whatever the driver raises for no server
            await reconcile_mod.reconcile(nowhere, Unpaid(), timeout_ms=5000, concurrency=2)  # type: ignore[arg-type]
    finally:
        await nowhere.dispose()
    assert "reconciliation run failed" in alerts


# ---------------------------------------------------------------- criterion 5 (K2-10, M2-L8)
async def test_unanswerable_after_24_h_one_case_slow_gap(pay: PayRig, alerts: list[str]) -> None:
    order = await one_order(pay, 0, age_s=24 * 3600 + 10)
    port = Down()
    for _ in range(7):  # seven ticks
        await reconcile_topups(pay.worker_ctx(port))
        await pay.age_order(order, 60)
    assert 2 <= len(port.asked) <= 3  # the first, then every third tick
    assert await pay.count("SELECT count(*) FROM finance_cases WHERE kind = 'QUERY_UNANSWERED'") == 1
    assert alerts.count("finance case: QUERY_UNANSWERED=1") == 1
    assert await pay.count("SELECT count(*) FROM payment_events WHERE merch_order_id = :o", o=order) == 0
    stored = await pay.stored_order(order)
    assert stored.status == "PENDING"
    assert stored.next_check_at is not None

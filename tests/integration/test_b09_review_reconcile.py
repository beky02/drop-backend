"""Review R4 and X1 (K-2, K-3, K-6, K-7, S-H3, M-M4, M-L8): reconciliation keeps criterion 3 when a query
fails, when telebirr is slow and when one account tries to take all of it.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta
from typing import Any

import pytest

import app.modules.topups.reconcile as reconcile_mod
from app.entrypoints.worker import reconcile_topups
from app.shared.ports import OrderStatus, TelebirrUnavailable
from tests._db import DbUrls
from tests._keys import KeySet
from tests._payments import PayRig, pay_rig

pytestmark = pytest.mark.slow

ORDERS = "SELECT count(*) FROM topup_orders"


class _Port:
    """The real mock adapter, with `query_order` replaced."""

    def __init__(self, real: Any) -> None:
        self.real = real

    def __getattr__(self, name: str) -> Any:
        return getattr(self.real, name)


class _Down(_Port):
    async def query_order(self, order_id: uuid.UUID) -> OrderStatus:
        raise TelebirrUnavailable("503")


class _Gate(_Port):
    """Holds telebirr's answer until `go`."""

    def __init__(self, real: Any) -> None:
        super().__init__(real)
        self.got, self.go = asyncio.Event(), asyncio.Event()

    async def query_order(self, order_id: uuid.UUID) -> OrderStatus:
        answer: OrderStatus = await self.real.query_order(order_id)
        self.got.set()
        await self.go.wait()
        return answer


# ---------------------------------------------------------------- X1: the schedule
@pytest.mark.parametrize("age_s", [130, 1200, 40_000])
async def test_failed_query_is_asked_again_next_tick(pay: PayRig, age_s: int) -> None:
    """K-2: one failure used to push the next question out by a whole gap (480 s to a credit)."""
    session, user = await pay.user()
    order = await pay.order(session)
    await pay.age_order(order, age_s)
    await pay.lose_notify(order)
    began = await pay.api.db_now()
    placed = (await pay.stored_order(order)).next_check_at
    await reconcile_topups(pay.worker_ctx(_Down(pay.api.telebirr.adapter)))
    stored = await pay.stored_order(order)
    assert stored.next_check_at == placed  # B09b, K2-5: it keeps its place
    assert began < stored.check_lease_until < began + timedelta(seconds=60)
    await pay.age_order(order, 60)
    assert await pay.reconcile() == 1
    assert await pay.balance(user) == 5000


async def test_cancelled_query_is_asked_again_next_tick(pay: PayRig) -> None:
    """A worker stopped mid-call (a deploy): its lease ends with the run (B09b review finding 1)."""
    session, _ = await pay.user()
    order = await pay.order(session)
    await pay.age_order(order, 1200)
    gate = _Gate(pay.api.telebirr.adapter)
    run = asyncio.create_task(reconcile_topups(pay.worker_ctx(gate)))
    await gate.got.wait()
    run.cancel()
    await asyncio.gather(run, return_exceptions=True)
    assert (await pay.stored_order(order)).check_lease_until is None
    assert await pay.reconcile() == 1


async def test_check_now_beats_a_stale_answer(pay: PayRig) -> None:
    """K-7: "not paid", asked before the payment, expired the order over the notify that made it due."""
    session, user = await pay.user()
    order = await pay.order(session)
    await pay.age_order(order, 24 * 3600 + 5)
    gate = _Gate(pay.api.telebirr.adapter)
    run = asyncio.create_task(reconcile_topups(pay.worker_ctx(gate)))
    await gate.got.wait()  # telebirr's answer: not paid
    await pay.lose_notify(order)
    later = (await pay.api.db_now() + timedelta(minutes=6)).isoformat()
    body = pay.signed(await pay.payment_fields(order, notifyTime=later))
    assert (await pay.hook(body)).status_code == 200  # plan D16: due for a query now
    gate.go.set()
    await run
    stored = await pay.stored_order(order)
    assert stored.status == "PENDING"
    assert stored.next_check_at is not None
    assert await pay.reconcile() == 1
    assert await pay.balance(user) == 5000


async def test_expiry_is_judged_when_the_question_was_asked(pay: PayRig) -> None:
    """K-6: asked just inside 24 h, answered just after: a payment in between was lost."""
    session, _ = await pay.user()
    order = await pay.order(session)
    await pay.age_order(order, 24 * 3600 - 2)
    gate = _Gate(pay.api.telebirr.adapter)
    run = asyncio.create_task(reconcile_topups(pay.worker_ctx(gate)))
    await gate.got.wait()
    await pay.lose_notify(order)
    await asyncio.sleep(2.2)
    gate.go.set()
    await run
    stored = await pay.stored_order(order)
    assert stored.status == "PENDING"
    assert stored.next_check_at is not None


# ---------------------------------------------------------------- R4: one account can't take all of it
async def test_claims_are_fair_per_user(pay: PayRig) -> None:
    attacker, _ = await pay.user(0)
    victim, _ = await pay.user(1)
    for _ in range(30):
        await pay.age_order(await pay.order(attacker, 100), 900)
    theirs = await pay.order(victim)
    await pay.age_order(theirs, 130)  # the newest due of all
    asked: list[uuid.UUID] = []

    class Recorder(_Port):
        async def query_order(self, order_id: uuid.UUID) -> OrderStatus:
            asked.append(order_id)
            answer: OrderStatus = await self.real.query_order(order_id)
            return answer

    await reconcile_topups(pay.worker_ctx(Recorder(pay.api.telebirr.adapter)))
    assert asked.index(theirs) <= 1
    assert len(asked) == 31


async def test_one_slow_answer_never_holds_the_others(pay: PayRig) -> None:
    """K-3, M-M4: batches of eight waited for their slowest call."""
    session, _ = await pay.user()
    orders = [await pay.order(session, 100) for _ in range(30)]
    for order in orders:
        await pay.age_order(order, 900)
    await pay.age_order(orders[0], 60)  # asked first
    done_before_slow: list[uuid.UUID] = []
    slow_done = False

    class OneSlow(_Port):
        async def query_order(self, order_id: uuid.UUID) -> OrderStatus:
            nonlocal slow_done
            if order_id == orders[0]:
                await asyncio.sleep(1.5)
                slow_done = True
            answer: OrderStatus = await self.real.query_order(order_id)
            if not slow_done:
                done_before_slow.append(order_id)
            return answer

    await reconcile_topups(pay.worker_ctx(OneSlow(pay.api.telebirr.adapter)))
    assert len(done_before_slow) == 29


async def test_backlog_alerts(pay: PayRig, monkeypatch: pytest.MonkeyPatch) -> None:
    session, _ = await pay.user()
    order = await pay.order(session)
    await pay.age_order(order, 120 + 200)  # due for 200 s
    alerts: list[str] = []
    monkeypatch.setattr("sentry_sdk.capture_message", lambda m, **_: alerts.append(m))
    monkeypatch.setattr(reconcile_mod, "claims_until", lambda tick, _: tick)  # no capacity at all
    await pay.reconcile()
    assert alerts == ["reconciliation late"]


async def test_no_backlog_no_alert(pay: PayRig, monkeypatch: pytest.MonkeyPatch) -> None:
    session, _ = await pay.user()
    await pay.age_order(await pay.order(session), 3600)
    alerts: list[str] = []
    monkeypatch.setattr("sentry_sdk.capture_message", lambda m, **_: alerts.append(m))
    await pay.reconcile()
    assert alerts == []


async def test_five_new_orders_in_15_minutes(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> None:
    async with pay_rig(clean_db, telebirr_keys, redis_url, topup_new_orders_window_max=5) as rig:
        session, _ = await rig.user()
        key = uuid.uuid4()
        assert (await rig.topup(session, 1000, key)).status_code == 201
        for _ in range(4):
            assert (await rig.topup(session, 1000)).status_code == 201
        refused = await rig.topup(session, 1000)
        assert (refused.status_code, refused.json()["code"]) == (429, "RATE_LIMITED")
        assert 880 <= int(refused.headers["retry-after"]) <= 900
        assert (await rig.topup(session, 1000, key)).status_code == 201  # the same order again
        assert await rig.count(ORDERS) == 5
        other, _ = await rig.user(1)
        assert (await rig.topup(other, 1000)).status_code == 201  # per user


async def test_twenty_new_orders_in_a_day(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> None:
    async with pay_rig(clean_db, telebirr_keys, redis_url, topup_new_orders_day_max=20) as rig:
        session, _ = await rig.user()
        for _ in range(20):
            await rig.order(session, 1000)
        refused = await rig.topup(session, 1000)
        assert (refused.status_code, refused.json()["code"]) == (429, "RATE_LIMITED")
        assert 1 <= int(refused.headers["retry-after"]) <= 24 * 3600
        await rig.as_superuser("UPDATE topup_orders SET created_at = created_at - interval '25 hours'")
        assert (await rig.topup(session, 1000)).status_code == 201


async def test_order_limit_holds_under_concurrency(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> None:
    async with pay_rig(clean_db, telebirr_keys, redis_url, topup_new_orders_window_max=5) as rig:
        session, _ = await rig.user()
        answers = await asyncio.gather(*(rig.topup(session, 1000) for _ in range(12)))
        assert sorted(a.status_code for a in answers) == [201] * 5 + [429] * 7
        assert await rig.count(ORDERS) == 5

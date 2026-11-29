"""B09: `POST /wallet/topups` and `GET /wallet/topups/{orderId}` (plan §3.1, D2, D6, D7)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.shared.db import db_now_ms, tx
from app.shared.ports import CreateOrderRequest
from tests._bidders import live_drop, register
from tests._db import DbUrls, set_test_flags
from tests._drops import DEFAULT_PHASES
from tests._keys import KeySet
from tests._payments import PayRig, pay_rig

pytestmark = pytest.mark.slow

ORDERS = "SELECT count(*) FROM topup_orders"


class _Down(httpx.AsyncBaseTransport):
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)


async def test_create_201_payload(pay: PayRig) -> None:
    session, user = await pay.user()
    resp = await pay.topup(session, 5000)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    order = body["id"]
    assert body == {
        "id": order,
        "amountSantim": 5000,
        "status": "PENDING",
        "payableUntil": body["payableUntil"],
        "telebirrPayload": body["telebirrPayload"],
        "balanceAfterSantim": None,
        "notCreditedReason": None,
    }
    created = (await pay.stored_order(order)).created_at
    assert datetime.fromisoformat(body["payableUntil"]) == created + timedelta(minutes=15)  # review R5
    assert body["telebirrPayload"]["merchOrderId"] == order
    at_telebirr = pay.mock.orders[order]
    assert at_telebirr.amount_santim == 5000
    assert at_telebirr.notify_url == pay.api.settings.telebirr_notify_url
    assert await pay.balance(user) == 0  # nothing is credited here


async def test_same_key_same_order(pay: PayRig) -> None:
    session, _ = await pay.user()
    key = uuid.uuid4()
    first = await pay.topup(session, 5000, key)
    again = await pay.topup(session, 5000, key)
    assert (again.status_code, again.json()) == (201, first.json())
    assert await pay.count(ORDERS) == 1
    await pay.pay(uuid.UUID(first.json()["id"]))
    later = await pay.topup(session, 5000, key)
    assert later.json() == {**first.json(), "telebirrPayload": None}  # as stored, but nothing to pay (R9)
    assert await pay.count(ORDERS) == 1


async def test_same_key_concurrent_one_order(pay: PayRig) -> None:
    session, _ = await pay.user()
    key = uuid.uuid4()
    results = await asyncio.gather(*(pay.topup(session, 5000, key) for _ in range(5)))
    assert {r.status_code for r in results} == {201}
    assert len({r.json()["id"] for r in results}) == 1
    assert await pay.count(ORDERS) == 1


async def test_same_key_other_amount_422(pay: PayRig) -> None:
    session, _ = await pay.user()
    key = uuid.uuid4()
    assert (await pay.topup(session, 5000, key)).status_code == 201
    assert (await pay.topup(session, 6000, key)).status_code == 422
    assert await pay.count(ORDERS) == 1


async def test_retry_after_telebirr_502_reuses_order(pay: PayRig) -> None:
    session, user = await pay.user()
    key = uuid.uuid4()
    client = pay.api.telebirr.adapter._client
    working = client._transport
    client._transport = _Down()
    failed = await pay.topup(session, 5000, key)
    assert (failed.status_code, failed.json()["code"]) == (502, "INTERNAL")
    other_amount = await pay.topup(session, 7000, key)
    assert other_amount.status_code == 422  # the key already stands for a 5000 order
    client._transport = working
    retried = await pay.topup(session, 5000, key)
    assert retried.status_code == 201, retried.text
    assert await pay.count(ORDERS) == 1
    await pay.pay(uuid.UUID(retried.json()["id"]))
    assert await pay.balance(user) == 5000


async def test_paid_before_the_retry_has_no_payload(pay: PayRig) -> None:
    """The create reached telebirr and the user paid, but our answer was lost: a retry has nothing to pay."""
    session, _ = await pay.user()
    key = uuid.uuid4()
    real = pay.api.telebirr.adapter.create_order

    async def answer_lost(request: CreateOrderRequest) -> Any:
        from app.shared.ports import TelebirrUnavailable

        await real(request)
        raise TelebirrUnavailable("answer lost")

    pay.api.telebirr.adapter.create_order = answer_lost  # type: ignore[method-assign]
    assert (await pay.topup(session, 5000, key)).status_code == 502
    order = await pay.one("SELECT id FROM topup_orders")
    assert (await pay.pay(order.id)).status_code == 200
    body = (await pay.topup(session, 5000, key)).json()
    assert (body["status"], body["telebirrPayload"], body["balanceAfterSantim"]) == ("PAID", None, 5000)


async def test_flag_off_409_nothing_written(pay: PayRig) -> None:
    session, _ = await pay.user()
    await set_test_flags(pay.urls, TOPUP_ENABLED=False)
    resp = await pay.topup(session)
    assert (resp.status_code, resp.json()["code"]) == (409, "FLAG_OFF")
    assert await pay.count(ORDERS) == 0
    assert pay.mock.orders == {}


async def test_retry_after_flag_off_gets_no_payload(pay: PayRig) -> None:
    session, _ = await pay.user()
    key = uuid.uuid4()
    client = pay.api.telebirr.adapter._client
    working = client._transport
    client._transport = _Down()
    assert (await pay.topup(session, 5000, key)).status_code == 502
    client._transport = working
    await set_test_flags(pay.urls, TOPUP_ENABLED=False)
    retried = await pay.topup(session, 5000, key)
    assert (retried.status_code, retried.json()["code"]) == (409, "FLAG_OFF")
    assert pay.mock.orders == {}


async def test_flag_off_during_the_call_hands_out_no_payload(pay: PayRig) -> None:
    session, _ = await pay.user()
    real = pay.api.telebirr.adapter.create_order

    async def then_switch_off(request: CreateOrderRequest) -> Any:
        payload = await real(request)
        await set_test_flags(pay.urls, TOPUP_ENABLED=False)
        return payload

    pay.api.telebirr.adapter.create_order = then_switch_off  # type: ignore[method-assign]
    resp = await pay.topup(session)
    assert (resp.status_code, resp.json()["code"]) == (409, "FLAG_OFF")


@pytest.mark.parametrize("amount", [99, 100_001, 0, -5000, "5000", 5000.0, True, None, 10**20])
async def test_amount_rules_422(pay: PayRig, amount: object) -> None:
    session, _ = await pay.user()
    resp = await pay.topup(session, amount)
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION")
    assert await pay.count(ORDERS) == 0


async def test_needs_session_consent_and_key(pay: PayRig) -> None:
    client, body = pay.api.client, {"amountSantim": 5000}
    assert (await client.post("/v1/wallet/topups", json=body)).status_code == 401
    fresh = await pay.api.login("251911000777")
    no_consent = await client.post("/v1/wallet/topups", json=body, headers=pay.api.write_headers(fresh))
    assert (no_consent.status_code, no_consent.json()["code"]) == (403, "CONSENT_REQUIRED")
    session, _ = await pay.user()
    no_key = await client.post("/v1/wallet/topups", json=body, headers=pay.api.bearer(session))
    assert no_key.status_code == 422


async def test_no_tx_open_during_telebirr_call(pay: PayRig) -> None:
    """Rule 3: no pooled connection, so no transaction, is held while telebirr is called."""
    session, _ = await pay.user()
    real = pay.api.telebirr.adapter.create_order
    held: list[int] = []

    async def look(request: CreateOrderRequest) -> Any:
        held.append(pay.engine.pool.checkedout())  # type: ignore[attr-defined]
        return await real(request)

    pay.api.telebirr.adapter.create_order = look  # type: ignore[method-assign]
    assert (await pay.topup(session)).status_code == 201
    assert held == [0]


async def test_in_flight_cap_503(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> None:
    async with pay_rig(clean_db, telebirr_keys, redis_url, topup_max_in_flight=1) as rig:
        session, _ = await rig.user()
        real = rig.api.telebirr.adapter.create_order
        entered, release = asyncio.Event(), asyncio.Event()

        async def slow(request: CreateOrderRequest) -> Any:
            entered.set()
            await release.wait()
            return await real(request)

        rig.api.telebirr.adapter.create_order = slow  # type: ignore[method-assign]
        first = asyncio.create_task(rig.topup(session))
        await asyncio.wait_for(entered.wait(), 5)
        key = uuid.uuid4()
        busy = await rig.topup(session, 5000, key)
        assert busy.status_code == 503
        assert busy.headers["Retry-After"] == "1"
        release.set()
        assert (await first).status_code == 201
        assert (await rig.topup(session, 5000, key)).status_code == 201
        assert await rig.count(ORDERS) == 2  # the busy one's order was continued


async def test_rate_limited(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> None:
    async with pay_rig(clean_db, telebirr_keys, redis_url, rate_limit_topups_count=2) as rig:
        session, _ = await rig.user()
        assert [(await rig.topup(session)).status_code for _ in range(3)] == [201, 201, 429]
        other, _ = await rig.user(1)
        assert (await rig.topup(other)).status_code == 201  # per user


# ---------------------------------------------------------------- cap
async def test_cap_at_create_409(pay: PayRig) -> None:
    session, user = await pay.user()
    await pay.fund(user, 95_000)
    over = await pay.topup(session, 5001)
    assert (over.status_code, over.json()["code"]) == (409, "BALANCE_CAP")
    assert await pay.count(ORDERS) == 0
    exactly = await pay.order(session, 5000)
    await pay.pay(exactly)
    assert await pay.balance(user) == 100_000


async def test_abandoned_sheets_lock_out_20_minutes_at_most(pay: PayRig) -> None:
    """ADR-016 (reverses plan D2): an open order holds its room, and an abandoned one gives it back."""
    session, _ = await pay.user()
    orders = [await pay.order(session, 50_000) for _ in range(2)]
    assert (await pay.topup(session, 50_000)).json()["code"] == "BALANCE_CAP"
    for order in orders:
        await pay.age_order(order, 20 * 60 + 1)  # nobody paid, nobody asked telebirr
    assert (await pay.topup(session, 50_000)).status_code == 201


# ---------------------------------------------------------------- final phase (plan D6)
async def _in_drop(pay: PayRig, user: uuid.UUID | None, started_ago: timedelta) -> uuid.UUID:
    drop = await live_drop(
        pay.engine,
        phases=DEFAULT_PHASES,
        started_ago=started_ago,
        deadline_in=timedelta(minutes=5),
    )
    if user is not None:
        async with tx(pay.engine) as conn:
            await register(conn, drop, user, 0, await db_now_ms(conn))
    return drop


async def _pause(pay: PayRig, drop: uuid.UUID, ago: timedelta = timedelta(0)) -> None:
    async with tx(pay.engine) as conn:
        await conn.execute(
            text("UPDATE drops SET status = 'PAUSED', paused_at = :at WHERE id = :d"),
            {"d": drop, "at": await db_now_ms(conn) - ago},
        )


@pytest.mark.parametrize("state", ["live", "paused"])
async def test_final_phase_409(pay: PayRig, state: str) -> None:
    session, user = await pay.user()
    drop = await _in_drop(pay, user, timedelta(minutes=46))
    if state == "paused":
        await _pause(pay, drop)
    resp = await pay.topup(session)
    assert (resp.status_code, resp.json()["code"]) == (409, "TOPUP_CLOSED_FINAL_PHASE")
    assert await pay.count(ORDERS) == 0


async def test_earlier_phase_ok(pay: PayRig) -> None:
    session, user = await pay.user()
    await _in_drop(pay, user, timedelta(minutes=44))
    assert (await pay.topup(session)).status_code == 201


async def test_paused_before_the_final_phase_ok(pay: PayRig) -> None:
    """A pause freezes the phase: 50 min on the wall, 30 min of live time."""
    session, user = await pay.user()
    drop = await _in_drop(pay, user, timedelta(minutes=50))
    await _pause(pay, drop, ago=timedelta(minutes=20))
    assert (await pay.topup(session)).status_code == 201


async def test_spectator_ok(pay: PayRig) -> None:
    session, _ = await pay.user()
    await _in_drop(pay, None, timedelta(minutes=46))
    assert (await pay.topup(session)).status_code == 201


async def test_order_made_earlier_is_credited_in_the_final_phase(pay: PayRig) -> None:
    session, user = await pay.user()
    order = await pay.order(session, 5000)
    await _in_drop(pay, user, timedelta(minutes=46))
    assert (await pay.pay(order)).status_code == 200
    assert await pay.balance(user) == 5000


@pytest.mark.parametrize(("column", "code"), [("break_until", "ON_BREAK"), ("excluded_until", "EXCLUDED")])
async def test_break_and_excluded_409(pay: PayRig, column: str, code: str) -> None:
    session, user = await pay.user()
    await pay.restrict(user, column)
    resp = await pay.topup(session)
    assert (resp.status_code, resp.json()["code"]) == (409, code)
    assert ("breakUntil" in resp.json()) is (code == "ON_BREAK")


@pytest.mark.parametrize(("column", "code"), [("break_until", "ON_BREAK"), ("excluded_until", "EXCLUDED")])
async def test_break_and_excluded_409_while_safer_play_off(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str, column: str, code: str
) -> None:
    """B20c plan D4 (security-privacy m2): with safer play off a new top-up still answers ON_BREAK for a break
    taken before (and EXCLUDED), as the contract says; only the join and the bid stop checking breaks."""
    async with pay_rig(clean_db, telebirr_keys, redis_url, safer_play_enabled=False) as pay:
        session, user = await pay.user()
        await pay.restrict(user, column)
        resp = await pay.topup(session)
        assert (resp.status_code, resp.json()["code"]) == (409, code)


# ---------------------------------------------------------------- poll
async def test_poll_pending_then_paid_with_balance_after(pay: PayRig) -> None:
    session, user = await pay.user()
    await pay.fund(user, 1000)
    order = await pay.order(session, 5000)
    pending = (await pay.poll(session, order)).json()
    assert (pending["status"], pending["telebirrPayload"], pending["balanceAfterSantim"]) == (
        "PENDING",
        None,
        None,
    )
    await pay.pay(order)
    await pay.fund(user, 300)
    paid = (await pay.poll(session, order)).json()
    assert (paid["status"], paid["balanceAfterSantim"]) == ("PAID", 6000)  # at the credit, not now


async def test_other_users_order_404(pay: PayRig) -> None:
    owner, _ = await pay.user()
    other, _ = await pay.user(1)
    order = await pay.order(owner)
    for target in (order, uuid.uuid4()):
        resp = await pay.poll(other, target)
        assert (resp.status_code, resp.json()["code"]) == (404, "NOT_FOUND")
    assert (await pay.poll(owner, "nope")).status_code == 422

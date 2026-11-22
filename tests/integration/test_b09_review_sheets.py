"""Review R5 (S-M1, S-M2, M-L5, M-L6, C-H1): no payment sheet goes out that the rules wouldn't allow now."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

import pytest

from app.shared.db import db_now_ms, tx
from app.shared.ports import CreateOrderRequest, OrderPayload, TelebirrUnavailable
from tests._bidders import live_drop, register
from tests._db import set_test_flags
from tests._drops import DEFAULT_PHASES
from tests._payments import PayRig

pytestmark = pytest.mark.slow

RULES = [
    ("flag", "FLAG_OFF"),
    ("break_until", "ON_BREAK"),
    ("excluded_until", "EXCLUDED"),
    ("final", "TOPUP_CLOSED_FINAL_PHASE"),
    ("cap", "BALANCE_CAP"),
]


async def _forbid(pay: PayRig, user: uuid.UUID, rule: str) -> None:
    if rule == "flag":
        await set_test_flags(pay.urls, TOPUP_ENABLED=False)
    elif rule == "final":
        drop = await live_drop(pay.engine, phases=DEFAULT_PHASES, started_ago=timedelta(minutes=46))
        async with tx(pay.engine) as conn:
            await register(conn, drop, user, 0, await db_now_ms(conn))
    elif rule == "cap":
        await pay.fund(user, 100_000)
    else:
        await pay.restrict(user, rule)


async def _unfinished(pay: PayRig) -> tuple[dict[str, Any], uuid.UUID, uuid.UUID]:
    """An order whose create call failed: its retry is what would hand out the sheet."""
    session, user = await pay.user()
    key = uuid.uuid4()
    adapter = pay.api.telebirr.adapter
    real = adapter.create_order

    async def down(_: CreateOrderRequest) -> OrderPayload:
        raise TelebirrUnavailable("down")

    adapter.create_order = down  # type: ignore[method-assign,assignment]
    assert (await pay.topup(session, 5000, key)).status_code == 502
    adapter.create_order = real  # type: ignore[method-assign]
    return session, user, key


@pytest.mark.parametrize(("rule", "code"), RULES)
async def test_retry_runs_every_check_again(pay: PayRig, rule: str, code: str) -> None:
    session, user, key = await _unfinished(pay)
    await _forbid(pay, user, rule)
    again = await pay.topup(session, 5000, key)
    assert (again.status_code, again.json()["code"]) == (409, code)
    assert "telebirrPayload" not in again.json()
    assert pay.mock.orders == {}  # telebirr wasn't even asked


@pytest.mark.parametrize(("rule", "code"), RULES)
async def test_checked_again_after_the_call(pay: PayRig, rule: str, code: str) -> None:
    session, user = await pay.user()
    adapter = pay.api.telebirr.adapter
    real = adapter.create_order

    async def meanwhile(request: CreateOrderRequest) -> OrderPayload:
        await _forbid(pay, user, rule)
        return await real(request)

    adapter.create_order = meanwhile  # type: ignore[method-assign]
    resp = await pay.topup(session, 5000)
    assert (resp.status_code, resp.json()["code"]) == (409, code)
    stored = "SELECT count(*) FROM idempotency_keys WHERE user_id = :u AND response_json ? 'telebirrPayload'"
    assert await pay.count(stored, u=user) == 0


async def test_orders_carry_the_expiry_to_telebirr(pay: PayRig) -> None:
    session, _ = await pay.user()
    body = (await pay.topup(session, 5000)).json()
    created = (await pay.stored_order(body["id"])).created_at
    until = datetime.fromisoformat(body["payableUntil"])
    assert until == created + timedelta(minutes=15)
    assert pay.mock.orders[body["id"]].expires_at == until


async def test_expired_order_gets_no_sheet(pay: PayRig) -> None:
    session, _, key = await _unfinished(pay)
    (row,) = await pay.rows("SELECT id FROM topup_orders")
    await pay.age_order(row.id, 901)
    again = await pay.topup(session, 5000, key)
    assert (again.status_code, again.json()["telebirrPayload"]) == (201, None)
    assert again.json()["status"] == "PENDING"
    assert pay.mock.orders == {}


async def test_paid_order_retry_needs_no_checks(pay: PayRig) -> None:
    """Nothing is left to pay, so a break doesn't turn the answer into an error."""
    session, user = await pay.user()
    key = uuid.uuid4()
    adapter = pay.api.telebirr.adapter
    real = adapter.create_order

    async def then_lost(request: CreateOrderRequest) -> OrderPayload:
        await real(request)
        raise TelebirrUnavailable("the answer was lost")

    adapter.create_order = then_lost  # type: ignore[method-assign]
    assert (await pay.topup(session, 5000, key)).status_code == 502
    (row,) = await pay.rows("SELECT id FROM topup_orders")
    assert (await pay.pay(row.id)).status_code == 200
    await pay.restrict(user, "break_until")
    again = await pay.topup(session, 5000, key)
    assert (again.status_code, again.json()["status"], again.json()["telebirrPayload"]) == (201, "PAID", None)


async def test_stored_answer_replays_as_it_was(pay: PayRig) -> None:
    """Rule 5: a replay is the stored response, word for word. The sheet in it was already handed out and
    telebirr stops taking it at `payableUntil`; a payment inside that is still credited (ADR-009)."""
    session, _ = await pay.user()
    key = uuid.uuid4()
    first = await pay.topup(session, 5000, key)
    await set_test_flags(pay.urls, TOPUP_ENABLED=False)
    again = await pay.topup(session, 5000, key)
    assert (again.status_code, again.json()) == (201, first.json())

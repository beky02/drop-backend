"""B09g: DROP never sends money to telebirr, and a payment over the limit waits (spec criteria 1-7).

Nothing here uses a name that B09 didn't have, so on 3345470 these fail on behaviour.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.adapters.telebirr.mock import MockTelebirr
from app.shared.db import sqlstate_of, tx
from app.shared.ports import TelebirrPort
from tests._db import set_test_flags
from tests._payments import PayRig
from tests._waiting import credits, make_room, over_limit, reported, worker_tick

pytestmark = pytest.mark.slow


# ---------------------------------------------------------------- criteria 1 and 2
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/v1/wallet/returns"),
        ("GET", f"/v1/wallet/returns/{uuid.UUID(int=1)}"),
        ("POST", "/v1/webhooks/telebirr/refund"),
    ],
)
async def test_money_out_routes_are_gone(pay: PayRig, method: str, path: str) -> None:
    session, _ = await pay.user()
    body = {"amountSantim": 100} if method == "POST" else None
    resp = await pay.api.client.request(method, path, json=body, headers=pay.api.write_headers(session))
    assert resp.status_code == 404
    app = pay.api.client._transport.app  # type: ignore[attr-defined]
    served = " ".join(app.openapi()["paths"])  # a 404 of a live route would look the same
    assert "returns" not in served and "telebirr/refund" not in served


async def test_wallet_has_no_return_fields(pay: PayRig) -> None:
    session, _ = await pay.user()
    wallet = await pay.wallet(session)
    assert "refundableSantim" not in wallet
    assert wallet["waitingTopupSantim"] == 0


def test_port_has_no_payout() -> None:
    allowed = {
        "exchange_auth_code",
        "create_order",
        "query_order",
        "fetch_settlement",
        "verify_notify",
        "aclose",
    }
    for cls in (TelebirrPort, MockTelebirr):
        assert {name for name in vars(cls) if not name.startswith("_")} == allowed


async def test_over_limit_payment_asks_telebirr_for_nothing(pay: PayRig) -> None:
    """From the first call to the last job: only ever create, query and the report."""
    adapter = pay.api.telebirr.adapter
    real, asked = adapter._post, []

    async def noted(path: str, operation: str, fields: dict[str, str], **how: Any) -> Any:
        asked.append(operation)
        return await real(path, operation, fields, **how)

    adapter._post = noted  # type: ignore[method-assign]
    await over_limit(pay)
    await pay.reconcile()
    await pay.settle()
    await worker_tick(pay)
    assert set(asked) <= {"AUTH_TOKEN", "CREATE_ORDER", "ORDER_QUERY", "SETTLEMENT"}
    assert {"CREATE_ORDER", "SETTLEMENT"} <= set(asked)  # it was listening


# ---------------------------------------------------------------- criterion 3
NO_RETURNS = "ledger_entries_no_returns"


@pytest.mark.parametrize(
    ("type_", "amount", "before"),
    [("RETURN_TO_TELEBIRR_DEBIT", -1000, 1000), ("RETURN_REVERSAL", 1000, 0)],
)
async def test_db_refuses_return_entries(pay: PayRig, type_: str, amount: int, before: int) -> None:
    """The constraint itself: as the superuser with every trigger off."""
    _, user = await pay.user()
    with pytest.raises(DBAPIError) as err:
        await pay.as_superuser(
            "INSERT INTO ledger_entries (id, user_id, type, amount_santim, balance_before_santim, "
            "balance_after_santim, ref_type, ref_id, idempotency_key, wallet_version, reverses_entry_id) "
            "VALUES (gen_random_uuid(), :u, CAST(:t AS text), :a, :b, :after, 'RETURN', gen_random_uuid(), "
            "'return', 1, "
            "CASE WHEN CAST(:t AS text) = 'RETURN_REVERSAL' THEN gen_random_uuid() END)",
            u=user,
            t=type_,
            a=amount,
            b=before,
            after=before + amount,
        )
    assert NO_RETURNS in str(err.value.orig)


@pytest.mark.parametrize(
    ("sql", "state"),
    [
        (
            "INSERT INTO wallet_returns (id, user_id, amount_santim) VALUES (gen_random_uuid(), :u, 100)",
            "42501",
        ),
        ("UPDATE return_refunds SET attempts = attempts", "42501"),
        ("UPDATE topup_orders SET refunded_santim = 100 WHERE user_id = :u", "23514"),
        ("UPDATE topup_orders SET refunds_blocked_at = clock_timestamp() WHERE user_id = :u", "23514"),
        ("UPDATE topup_orders SET credit_outcome = 'OVER_CAP' WHERE user_id = :u", "23514"),
    ],
)
async def test_db_refuses_money_out(pay: PayRig, sql: str, state: str) -> None:
    _, user, _ = await over_limit(pay)
    with pytest.raises(DBAPIError) as err:
        async with tx(pay.engine) as conn:
            await conn.execute(text(sql), {"u": user} if ":u" in sql else {})
    assert sqlstate_of(err.value) == state


async def test_db_refuses_the_payout_outcome(pay: PayRig) -> None:
    """The CHECK itself: as the superuser with every trigger off."""
    _, _, order = await over_limit(pay)
    with pytest.raises(DBAPIError, match="credit_outcome_check"):
        await pay.as_superuser("UPDATE topup_orders SET credit_outcome = 'OVER_CAP' WHERE id = :o", o=order)


async def test_db_credited_needs_its_credit(pay: PayRig) -> None:
    _, _, order = await over_limit(pay)
    assert (await pay.stored_order(order)).credit_outcome == "WAITING"
    with pytest.raises(DBAPIError, match="needs its credit"):
        async with tx(pay.engine) as conn:
            await conn.execute(
                text("UPDATE topup_orders SET credit_outcome = 'CREDITED' WHERE id = :o"), {"o": order}
            )


async def test_db_credited_never_waits_again(pay: PayRig) -> None:
    session, _ = await pay.user()
    (order,) = await pay.credited(session, 5000)
    with pytest.raises(DBAPIError, match="frozen"):
        async with tx(pay.engine) as conn:
            await conn.execute(
                text("UPDATE topup_orders SET credit_outcome = 'WAITING' WHERE id = :o"), {"o": order}
            )


# ---------------------------------------------------------------- criterion 4
async def test_over_limit_payment_waits(pay: PayRig) -> None:
    session, user, order = await over_limit(pay)
    stored = await pay.stored_order(order)
    assert (stored.status, stored.credit_outcome, stored.refunded_santim) == ("PAID", "WAITING", 0)
    assert await credits(pay, user) == []
    assert await pay.balance(user) == 100_000
    assert await pay.cases() == {"PAYMENT_OVER_CAP"}
    polled = (await pay.poll(session, order)).json()
    assert (polled["status"], polled["notCreditedReason"], polled["balanceAfterSantim"]) == (
        "PAID",
        "BALANCE_CAP",
        None,
    )


async def test_waiting_is_shown(pay: PayRig) -> None:
    session, _, _ = await over_limit(pay)
    wallet = await pay.wallet(session)
    shown = (wallet["balanceSantim"], wallet["waitingTopupSantim"], wallet["topupRoomSantim"])
    assert shown == (100_000, 5000, 0)


async def test_waiting_takes_up_room(pay: PayRig) -> None:
    session, user, _ = await over_limit(pay)
    await make_room(pay, user, 3000)  # room for 3000, but 5000 waits
    assert (await pay.wallet(session))["topupRoomSantim"] == 0
    assert (await pay.topup(session, 1000)).json()["code"] == "BALANCE_CAP"


# ---------------------------------------------------------------- criterion 5
async def test_credited_once_there_is_room(pay: PayRig) -> None:
    session, user, order = await over_limit(pay)
    await make_room(pay, user, 4999)
    await worker_tick(pay)
    assert await credits(pay, user) == []  # one santim short
    await make_room(pay, user, 1)
    await worker_tick(pay)
    await worker_tick(pay)
    assert await credits(pay, user) == [5000]
    assert await pay.balance(user) == 100_000  # exactly the limit
    polled = (await pay.poll(session, order)).json()
    assert (polled["notCreditedReason"], polled["balanceAfterSantim"]) == (None, 100_000)
    assert (await pay.wallet(session))["waitingTopupSantim"] == 0


async def test_replayed_notify_never_credits_a_waiting_payment(pay: PayRig) -> None:
    session, user = await pay.user()
    order = await pay.order(session, 5000)
    await pay.fund(user, 100_000)
    body = await pay.pay_notify(order)
    for _ in range(3):
        assert (await pay.hook(body)).status_code == 200
    await make_room(pay, user, 5000)
    assert (await pay.hook(body)).status_code == 200
    await worker_tick(pay)
    assert await credits(pay, user) == [5000]


async def test_oldest_first_each_that_fits(pay: PayRig) -> None:
    session, user = await pay.user()
    orders = [await pay.order(session, amount) for amount in (30_000, 8000, 5000)]
    await pay.fund(user, 100_000)
    for order in orders:
        assert (await pay.pay(order)).status_code == 200
    await make_room(pay, user, 14_000)  # not the oldest, which is too big, but both of the others
    await worker_tick(pay)
    assert await credits(pay, user) == [8000, 5000]
    assert await pay.balance(user) == 99_000
    await make_room(pay, user, 29_000)
    await worker_tick(pay)
    assert await credits(pay, user) == [8000, 5000, 30_000]


@pytest.mark.parametrize("gate", ["flag_off", "break_until", "excluded_until"])
async def test_waiting_credit_is_never_gated(pay: PayRig, gate: str) -> None:
    _, user, _ = await over_limit(pay)
    if gate == "flag_off":
        await set_test_flags(pay.urls, TOPUP_ENABLED=False)
    else:
        await pay.restrict(user, gate)
    await make_room(pay, user, 5000)
    await worker_tick(pay)
    assert await credits(pay, user) == [5000]


async def test_invariant_sees_a_credit_that_is_overdue(pay: PayRig) -> None:
    _, user, order = await over_limit(pay)
    await make_room(pay, user, 5000)
    assert await pay.violations() == []  # the worker has a few minutes
    await pay.as_superuser(
        "UPDATE ledger_entries SET created_at = created_at - interval '6 minutes' WHERE user_id = :u", u=user
    )
    await pay.as_superuser(
        "UPDATE topup_orders SET paid_at = paid_at - interval '6 minutes' WHERE id = :o", o=order
    )
    pay.expect_violations = True
    assert await pay.violations() == ["topup_waiting_with_room"]


# ---------------------------------------------------------------- criterion 6
async def test_open_topup_reserves_room(pay: PayRig) -> None:
    session, _ = await pay.user()
    await pay.order(session, 60_000)
    assert (await pay.wallet(session))["topupRoomSantim"] == 40_000
    assert (await pay.topup(session, 40_100)).json()["code"] == "BALANCE_CAP"
    assert (await pay.topup(session, 40_000)).status_code == 201


async def test_retry_excludes_its_own_order(pay: PayRig) -> None:
    session, _ = await pay.user()
    key = uuid.uuid4()
    adapter = pay.api.telebirr.adapter
    real, calls = adapter.create_order, 0

    async def first_is_lost(request: Any) -> Any:
        nonlocal calls
        calls += 1
        made = await real(request)
        if calls == 1:
            raise RuntimeError("the answer was lost")
        return made

    adapter.create_order = first_is_lost  # type: ignore[method-assign]
    assert (await pay.topup(session, 100_000, key)).status_code >= 500
    assert (await pay.wallet(session))["topupRoomSantim"] == 0
    again = await pay.topup(session, 100_000, key)
    assert (again.status_code, again.json()["telebirrPayload"] is not None) == (201, True)


@pytest.mark.parametrize("how", ["failed", "too_old", "credited"])
async def test_room_comes_back(pay: PayRig, how: str) -> None:
    session, _ = await pay.user()
    order = await pay.order(session, 60_000)
    assert (await pay.wallet(session))["topupRoomSantim"] == 40_000
    if how == "failed":
        await pay.pay(order, "fail")
    elif how == "too_old":
        await pay.age_order(order, 20 * 60 + 1)
    else:
        await pay.pay(order)
    room = (await pay.wallet(session))["topupRoomSantim"]
    assert room == (40_000 if how == "credited" else 100_000)


async def test_room_is_held_past_payable_for_a_lost_notify(pay: PayRig) -> None:
    session, _ = await pay.user()
    order = await pay.order(session, 60_000)
    await pay.age_order(order, 16 * 60)
    assert (await pay.wallet(session))["topupRoomSantim"] == 40_000


# ---------------------------------------------------------------- criterion 7
@pytest.mark.parametrize("about", ["our_order", "unknown"])
async def test_settlement_refund_is_a_case(pay: PayRig, about: str) -> None:
    session, user = await pay.user()
    (order,) = await pay.credited(session, 5000)
    subject = order if about == "our_order" else uuid.uuid4()
    await reported(pay, [{"kind": "REFUND", "id": str(subject), "amount": "50.00"}])
    for _ in range(2):
        assert await pay.settle()
    assert await pay.cases() == {"SETTLEMENT_REFUND_UNEXPECTED"}
    assert await pay.balance(user) == 5000  # the report never moves a balance


async def test_waiting_payment_refunded_at_telebirr_is_never_credited(pay: PayRig) -> None:
    """telebirr gave the waiting payment back from its side: crediting it later would pay it twice."""
    session, user, order = await over_limit(pay)
    await reported(pay, [{"kind": "REFUND", "id": str(order), "amount": "50.00"}])
    assert await pay.settle()
    await make_room(pay, user, 5000)
    await worker_tick(pay)
    assert await credits(pay, user) == []
    assert "SETTLEMENT_REFUND_UNEXPECTED" in await pay.cases()
    wallet = await pay.wallet(session)
    assert wallet["waitingTopupSantim"] == 5000  # finance's now (B09f)
    assert wallet["topupRoomSantim"] == 5000  # it never comes in, so it takes up no room (review M4)
    for table, column in (("ledger_entries", "created_at"), ("topup_orders", "paid_at")):
        await pay.as_superuser(
            f"UPDATE {table} SET {column} = {column} - interval '6 minutes' WHERE user_id = :u", u=user
        )
    assert await pay.violations() == []  # it isn't overdue


BAD_ROWS: dict[str, Any] = {
    "kind": {"kind": "OTHER"},
    "refund_with_their_id": {"kind": "REFUND", "id": "RF-000123", "amount": "50.00"},
    "amount": {"kind": "PAYMENT", "id": str(uuid.UUID(int=2)), "amount": "5O.00"},
    "trade_no": {"kind": "PAYMENT", "id": str(uuid.UUID(int=3)), "amount": "1.00", "tradeNo": "T" * 129},
    "not_an_object": "a row",
}


@pytest.mark.parametrize("bad", sorted(BAD_ROWS))
async def test_bad_row_keeps_the_rest(pay: PayRig, bad: str) -> None:
    session, _ = await pay.user()
    (order,) = await pay.credited(session, 5000)
    await reported(pay, [BAD_ROWS[bad], {"kind": "PAYMENT", "id": str(order), "amount": "50.00"}])
    assert not await pay.settle()
    assert await pay.count("SELECT count(*) FROM payment_events WHERE source = 'settlement'") == 3
    assert await pay.count("SELECT count(*) FROM settlement_items") == 1
    assert await pay.cases() == {"SETTLEMENT_MALFORMED"}


async def test_unreadable_rows_keep_the_report(pay: PayRig) -> None:
    await reported(pay, "no json")
    assert not await pay.settle()
    assert await pay.count("SELECT count(*) FROM payment_events WHERE source = 'settlement'") == 3
    assert await pay.cases() == {"SETTLEMENT_MALFORMED"}


# ---------------------------------------------------------------- money review: what telebirr calls refunded
BAD_REFUNDS: dict[str, dict[str, str]] = {
    "negative": {"amount": "-50.00"},
    "no_cents": {"amount": "50"},
    "one_decimal": {"amount": "50.0"},
    "no_amount": {},
    "trade_no": {"amount": "50.00", "tradeNo": "T" * 129},
}


@pytest.mark.parametrize("bad", [*sorted(BAD_REFUNDS), "repeated_key"])
async def test_refund_row_with_a_bad_field_still_holds(pay: PayRig, bad: str) -> None:
    """H2, M1: we can't read all of the row, but it says REFUND and names the order."""
    _, user, order = await over_limit(pay)
    if bad == "repeated_key":
        rows: str | list[Any] = f'[{{"kind":"REFUND","id":"{order}","amount":"50.00","amount":"5.00"}}]'
    else:
        rows = [{"kind": "REFUND", "id": str(order), **BAD_REFUNDS[bad]}]
    await reported(pay, rows)
    assert not await pay.settle()
    await make_room(pay, user, 5000)
    await worker_tick(pay)
    assert await credits(pay, user) == []
    assert {"SETTLEMENT_MALFORMED", "SETTLEMENT_REFUND_UNEXPECTED"} <= await pay.cases()


async def test_repeated_key_keeps_the_rest(pay: PayRig) -> None:
    """M1: one ambiguous row doesn't discard the day."""
    session, _ = await pay.user()
    (order,) = await pay.credited(session, 5000)
    bad = f'{{"kind":"PAYMENT","id":"{uuid.UUID(int=4)}","amount":"1.00","amount":"2.00"}}'
    good = json.dumps({"kind": "PAYMENT", "id": str(order), "amount": "50.00"})
    await reported(pay, f"[{bad},{good}]")
    assert not await pay.settle()
    assert await pay.count("SELECT count(*) FROM settlement_items") == 1
    assert await pay.cases() == {"SETTLEMENT_MALFORMED"}


@pytest.mark.parametrize("settled_by", ["notify", "query"])
async def test_refund_reported_before_it_settled_is_never_credited(pay: PayRig, settled_by: str) -> None:
    """H3: telebirr refunded a payment before we had heard of it."""
    session, user = await pay.user()
    order = await pay.order(session, 5000)
    notify = await pay.pay_notify(order)
    await reported(pay, [{"kind": "REFUND", "id": str(order), "amount": "50.00"}])
    assert await pay.settle()
    if settled_by == "notify":
        assert (await pay.hook(notify)).status_code == 200
    else:
        await pay.age_order(order, 14 * 60)  # due, and not late as well (B09e)
        assert await pay.reconcile() == 1
    await worker_tick(pay)
    stored = await pay.stored_order(order)
    assert (stored.status, stored.credit_outcome) == ("PAID", "WAITING")
    assert await credits(pay, user) == []
    assert await pay.cases() == {"SETTLEMENT_REFUND_UNEXPECTED"}  # not "over the cap": it had room


async def test_signed_refund_notify_holds_the_credit(pay: PayRig) -> None:
    """M2: telebirr's word of its own refund, the day before settlement says it."""
    _, user, order = await over_limit(pay)
    fields = await pay.payment_fields(order)
    fields |= {"notifyType": "REFUND", "status": "SUCCEEDED", "refundRequestNo": str(uuid.uuid4())}
    assert (await pay.hook(pay.signed(fields))).status_code == 400
    await make_room(pay, user, 5000)
    await worker_tick(pay)
    assert await credits(pay, user) == []
    assert {"REFUND_NOTIFIED", "WEBHOOK_MALFORMED"} <= await pay.cases()


async def test_invariant_sees_a_credit_after_a_refund_report(pay: PayRig) -> None:
    """L2: if the hold ever fails, the books say so."""
    session, _ = await pay.user()
    (order,) = await pay.credited(session, 5000)
    await reported(pay, [{"kind": "REFUND", "id": str(order), "amount": "50.00"}])
    assert await pay.settle()
    assert await pay.violations() == []  # reported after the credit: finance's case only
    await pay.as_superuser(
        "UPDATE finance_cases SET created_at = created_at - interval '1 hour' WHERE subject_id = :o", o=order
    )
    pay.expect_violations = True
    assert await pay.violations() == ["topup_credited_after_refund"]

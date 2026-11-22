"""The B09 reviews' money probes as regression tests (docs/tasks/B09/review.md R1, R2, R3, R7, X2, X4, X6,
X11, X12). They assert what the decisions say. All fail on 8c3b4ca except the small-return controls.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text

import app.modules.topups.refunds as refunds_mod
import app.modules.wallet.service as wallet_service
from app.modules.lifecycle.interface import CommandContext, apply_command, lock, run_action
from app.shared.db import db_now_ms, tx
from app.shared.ids import uuid7
from app.shared.ports import RefundRequest, RefundResult
from tests._drops import insert_drop, insert_product
from tests._payments import PAYMENT_HOOK, REFUND_HOOK, PayRig

pytestmark = pytest.mark.slow

REVERSAL = "RETURN_REVERSAL"
FINAL = "NOT_PAID"  # a code telebirr is known to mean as final


async def _returned(pay: PayRig, amount: int = 5000) -> tuple[dict[str, Any], uuid.UUID, Any]:
    """A credited top-up, all of it returned: (session, user, its one QUEUED refund)."""
    session, user = await pay.user()
    await pay.credited(session, amount)
    await pay.returned(session, amount)
    (refund,) = await pay.refunds()
    return session, user, refund


async def _say(pay: PayRig, refund: Any, status: str, **over: str) -> None:
    resp = await pay.hook(pay.signed(await pay.refund_fields(refund, status, **over)), REFUND_HOOK)
    assert resp.status_code == 200, resp.text


async def _refund(pay: PayRig, refund: Any) -> Any:
    return await pay.one("SELECT * FROM return_refunds WHERE id = :i", i=refund.id)


async def _report_paid(pay: PayRig, refund: Any, how: str) -> None:
    """telebirr says it paid this refund, in a way that doesn't decide by itself."""
    now = await pay.api.db_now()
    if how == "stale_notify":
        await _say(pay, refund, "SUCCEEDED", notifyTime=(now - timedelta(days=2)).isoformat())
    elif how == "other_amount":
        await _say(pay, refund, "SUCCEEDED", amount="49.99")
    elif how == "payment_route":
        body = pay.signed(await pay.refund_fields(refund, "SUCCEEDED"))
        assert (await pay.hook(body, PAYMENT_HOOK)).status_code == 400
    else:
        day = (now - timedelta(days=1)).isoformat()
        await pay.simulate(f"/simulate/refund/{refund.id}?outcome=success&deliver=false")
        pay.mock.refunds[str(refund.id)].at = day
        assert await pay.settle()


def _low_ceiling(monkeypatch: pytest.MonkeyPatch, santim: int) -> None:
    """A reversal that doesn't fit. The real ETB 2,000 boundary is tested in test_wallet.py."""
    monkeypatch.setattr(wallet_service, "BALANCE_HARD_CEILING_SANTIM", santim)


# ---------------------------------------------------------------- R1: reversed only when certain
async def test_old_failed_notify_after_a_second_attempt_never_reverses(pay: PayRig) -> None:
    """M-H1: attempt 1 refused, attempt 2 paid with its answer lost, then 1's signed FAILED arrives."""
    _, user, refund = await _returned(pay)
    await pay.simulate("/simulate/refunds?mode=unavailable")
    await pay.send_refunds()
    old_failed = pay.signed(await pay.refund_fields(refund, "FAILED", failureCode=FINAL))
    await pay.simulate("/simulate/refunds?mode=lost")
    await pay.refunds_due()
    await pay.send_refunds()
    assert (await pay.hook(old_failed, REFUND_HOOK)).status_code == 200
    assert (await _refund(pay, refund)).status == "REVIEW"
    assert await pay.balance(user) == 0
    assert sum(o.refunded_santim for o in pay.mock.orders.values()) == 5000
    assert "REFUND_REVIEW" in await pay.cases()


async def test_failed_notify_while_the_retry_is_out_never_reverses(pay: PayRig) -> None:
    _, user, refund = await _returned(pay)
    await pay.simulate("/simulate/refunds?mode=unavailable")
    await pay.send_refunds()
    old_failed = pay.signed(await pay.refund_fields(refund, "FAILED", failureCode=FINAL))
    await pay.simulate("/simulate/refunds?mode=success")
    adapter = pay.api.telebirr.adapter
    real = adapter.refund

    async def overtaken(request: RefundRequest) -> RefundResult:
        assert (await pay.hook(old_failed, REFUND_HOOK)).status_code == 200
        return await real(request)

    adapter.refund = overtaken  # type: ignore[method-assign]
    await pay.refunds_due()
    await pay.send_refunds()
    assert await pay.balance(user) == 0
    assert (await _refund(pay, refund)).status == "SUCCEEDED"  # a success still ends a review


@pytest.mark.parametrize("code", [None, FINAL, "REFUND_FAILED"])
async def test_window_review_is_sticky(pay: PayRig, code: str | None) -> None:
    """M-H3: a later generic FAILED reversed it and overwrote the window code."""
    _, user, refund = await _returned(pay)
    await pay.simulate("/simulate/refunds?mode=window")
    await pay.send_refunds()
    await _say(pay, refund, "FAILED", **({} if code is None else {"failureCode": code}))
    after = await _refund(pay, refund)
    assert (after.status, after.failure_code) == ("REVIEW", "REFUND_WINDOW_EXPIRED")
    assert await pay.balance(user) == 0


@pytest.mark.parametrize("how", ["stale_notify", "other_amount", "payment_route", "settlement"])
async def test_a_success_report_blocks_a_later_reversal(pay: PayRig, how: str) -> None:
    """M-H2: reported paid, then FAILED: money in the balance and at telebirr."""
    _, user, refund = await _returned(pay)
    await pay.simulate("/simulate/refunds?mode=pending")
    await pay.send_refunds()
    await _report_paid(pay, refund, how)
    held = await _refund(pay, refund)
    assert held.status == "REVIEW"
    assert held.reported_paid_at is not None
    await _say(pay, refund, "FAILED", failureCode=FINAL)
    assert await pay.balance(user) == 0
    assert (await _refund(pay, refund)).status == "REVIEW"


@pytest.mark.parametrize("how", ["stale_notify", "settlement"])
async def test_a_success_report_stops_a_waiting_reversal(
    pay: PayRig, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    """K-4: it was booked as soon as there was room."""
    _, user, refund = await _returned(pay)
    await pay.simulate("/simulate/refunds?mode=pending")
    await pay.send_refunds()
    _low_ceiling(monkeypatch, 4999)
    await _say(pay, refund, "FAILED", failureCode=FINAL)
    assert "REVERSAL_BLOCKED" in await pay.cases()
    await _report_paid(pay, refund, how)
    monkeypatch.undo()  # room
    await pay.send_refunds()
    assert (await _refund(pay, refund)).reversal_entry_id is None
    assert await pay.balance(user) == 0


async def test_reported_paid_before_it_was_sent_is_never_sent(pay: PayRig) -> None:
    _, user, refund = await _returned(pay)
    await _say(pay, refund, "SUCCEEDED")
    assert await pay.send_refunds() == 0
    assert await pay.balance(user) == 0
    assert pay.mock.refunds == {}
    assert await pay.cases() == {"REFUND_UNEXPECTED"}


async def test_processing_is_never_sent_again(pay: PayRig) -> None:
    """M-M5: each "processing" was resent, so a normal asynchronous failure could never reverse."""
    _, user, refund = await _returned(pay)
    await pay.simulate("/simulate/refunds?mode=pending")
    assert await pay.send_refunds() == 1
    await pay.refunds_due()
    assert await pay.send_refunds() == 0
    waiting = await _refund(pay, refund)
    assert (waiting.status, waiting.attempts) == ("SENT", 1)
    assert waiting.waiting_since is not None
    await _say(pay, refund, "FAILED", failureCode=FINAL)
    assert await pay.balance(user) == 5000


@pytest.mark.parametrize("mode", ["pending", "unavailable"])
async def test_no_answer_in_24_h_goes_to_finance(pay: PayRig, mode: str) -> None:
    _, user, refund = await _returned(pay)
    await pay.simulate(f"/simulate/refunds?mode={mode}")
    await pay.send_refunds()
    await pay.as_superuser("UPDATE return_refunds SET created_at = created_at - interval '25 hours'")
    await pay.send_refunds()
    assert (await _refund(pay, refund)).status == "REVIEW"
    assert "REFUND_OVERDUE" in await pay.cases()
    await pay.refunds_due()
    assert await pay.send_refunds() == 0  # so finance can settle it by hand
    await _say(pay, refund, "FAILED", failureCode=FINAL)
    assert await pay.balance(user) == 0


async def test_refused_topup_leaves_the_pool(pay: PayRig) -> None:
    """M-M1 (a): four returns in a row went to the order telebirr refuses; the older one was never tried."""
    session, user = await pay.user()
    older, newest = await pay.credited(session, 3000, 3000)
    pay.mock.orders[str(newest)].refunded_santim = 3000
    await pay.returned(session, 3000)
    await pay.send_refunds()
    assert await pay.balance(user) == 6000
    assert await pay.cases() == {"REFUND_REFUSED"}
    assert (await pay.wallet(session))["refundableSantim"] == 3000
    again = await pay.returned(session, 3000)
    await pay.send_refunds()
    assert (await pay.follow(session, again))["status"] == "DONE"
    assert (await pay.stored_order(older)).refunded_santim == 3000


async def test_reported_paid_after_failure_keeps_the_room_used(pay: PayRig) -> None:
    """M-M1 (b): telebirr had returned all of it and we offered it again."""
    session, _, refund = await _returned(pay)
    await pay.simulate("/simulate/refunds?mode=pending")
    await pay.send_refunds()
    await _say(pay, refund, "FAILED", failureCode=FINAL)
    await _say(pay, refund, "SUCCEEDED")
    assert (await pay.wallet(session))["refundableSantim"] == 0
    assert (await pay.give_back(session, 5000)).json()["code"] == "INSUFFICIENT_REFUNDABLE"
    pay.expect_violations = True
    assert await pay.violations() == ["refunded_and_reversed"]


async def test_free_text_never_becomes_a_code(pay: PayRig) -> None:
    """S-L3: `drop_readonly` and finance cases see the code."""
    await _returned(pay)
    await pay.simulate("/simulate/refunds?mode=fail&code=ABEBE_KEBEDE")
    await pay.send_refunds()
    assert (await pay.refunds())[0].failure_code == "UNKNOWN_CODE"
    assert (await pay.one("SELECT code FROM finance_cases")).code == "UNKNOWN_CODE"


# ---------------------------------------------------------------- R2: the cap
@pytest.mark.parametrize("how", ["gate", "start", "cancel"])
async def test_failed_return_never_jams_a_drop(pay: PayRig, how: str) -> None:
    """M-B1, C-H2: a reversal filled a wallet to the ceiling, and with it every refund of the drop failed."""
    session, user = await pay.user()
    victim, victim_id = await pay.user(1)
    await pay.credited(victim, 5000)
    late = await pay.order(session, 100_000)  # created while there was room
    await pay.credited(session, 100_000)
    async with tx(pay.engine) as conn:
        product = await insert_product(conn)
        drop, _ = await insert_drop(conn, product, entry_fee_santim=1000, min_registrations=5)
    for who in (session, victim):
        joined = await pay.api.client.post(
            f"/v1/drops/{drop}/registrations", headers=pay.api.write_headers(who)
        )
        assert joined.status_code == 201, joined.text
    await pay.credited(session, 1000)
    await pay.returned(session, 100_000)
    assert (await pay.topup(session, 100)).json()["code"] == "BALANCE_CAP"
    assert (await pay.pay(late)).status_code == 200
    assert (await pay.stored_order(late)).credit_outcome == "OVER_CAP"

    await pay.simulate(f"/simulate/refunds?mode=fail&code={FINAL}")
    await pay.send_refunds()
    assert await pay.balance(user) == 100_000  # only what had room

    if how == "cancel":
        async with tx(pay.engine) as conn:
            locked = await lock(conn, drop)
            ctx = CommandContext(uuid7(), uuid7(), uuid7(), "supplier failed", "review")
            await apply_command(conn, "cancel", locked, await db_now_ms(conn), ctx)
    else:
        shift = "10 minutes" if how == "gate" else "-1 second"
        async with tx(pay.engine) as conn:
            await conn.execute(
                text(
                    "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) "
                    "+ CAST(CAST(:s AS text) AS interval) WHERE id = :d"
                ),
                {"s": shift, "d": drop},
            )
        await run_action(pay.engine, how, drop)  # type: ignore[arg-type]
    status = (await pay.one("SELECT status FROM drops WHERE id = :d", d=drop)).status
    assert status == ("CANCELLED" if how == "cancel" else "POSTPONED")
    assert await pay.balance(victim_id) == 5000
    assert await pay.balance(user) == 101_000


async def test_money_on_its_way_out_fills_the_cap(pay: PayRig) -> None:
    session, _ = await pay.user()
    await pay.credited(session, 50_000)
    await pay.returned(session, 30_000)
    assert (await pay.wallet(session))["topupRoomSantim"] == 50_000
    assert (await pay.topup(session, 50_100)).json()["code"] == "BALANCE_CAP"
    await pay.send_refunds()
    assert (await pay.wallet(session))["topupRoomSantim"] == 80_000


async def test_reported_paid_no_longer_fills_the_cap(pay: PayRig) -> None:
    session, _, refund = await _returned(pay)
    assert (await pay.wallet(session))["topupRoomSantim"] == 95_000
    await pay.simulate("/simulate/refunds?mode=pending")
    await pay.send_refunds()
    await _report_paid(pay, refund, "stale_notify")  # it can never be reversed now
    assert (await pay.wallet(session))["topupRoomSantim"] == 100_000


# ---------------------------------------------------------------- R3, R7: what a return may take
async def test_return_uses_the_newest_20(pay: PayRig) -> None:
    session, user = await pay.user()
    orders = await pay.credited(session, *[100] * 25)
    assert (await pay.wallet(session))["refundableSantim"] == 2000
    assert (await pay.give_back(session, 2100)).json()["code"] == "INSUFFICIENT_REFUNDABLE"
    await pay.returned(session, 2000)
    assert {r.order_id for r in await pay.refunds()} == set(orders[-20:])
    versions = await pay.rows(
        "SELECT wallet_version, balance_after_santim FROM ledger_entries WHERE user_id = :u "
        "AND type = 'RETURN_TO_TELEBIRR_DEBIT' ORDER BY wallet_version",
        u=user,
    )
    assert [(r.wallet_version, r.balance_after_santim) for r in versions] == [
        (25 + n, 2500 - 100 * n) for n in range(1, 21)
    ]
    assert (await pay.wallet(session))["refundableSantim"] == 500
    await pay.returned(session, 500)  # and again for more


async def test_last_remainder_under_one_birr(pay: PayRig) -> None:
    """M-L9, C-M4: 70 santim could never leave DROP."""
    session, user = await pay.user()
    await pay.credited(session, 5000)
    await pay.returned(session, 4930)
    assert (await pay.wallet(session))["refundableSantim"] == 70
    assert (await pay.give_back(session, 69)).status_code == 422
    await pay.returned(session, 70)
    assert await pay.balance(user) == 0


@pytest.mark.parametrize("amount", [0, 1, 99])
async def test_small_return_only_as_the_remainder(pay: PayRig, amount: int) -> None:
    session, user = await pay.user()
    await pay.credited(session, 5000)
    resp = await pay.give_back(session, amount)
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION")
    assert await pay.balance(user) == 5000


# ---------------------------------------------------------------- X2: an answer is never lost
async def test_stored_answer_is_applied_again_not_asked_again(
    pay: PayRig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M-M2: the signed final refusal was stored, then ignored: the retry turned it into a review."""
    _, user, refund = await _returned(pay)
    await pay.simulate(f"/simulate/refunds?mode=fail&code={FINAL}")
    adapter = pay.api.telebirr.adapter
    real, calls = adapter.refund, []

    async def counted(request: RefundRequest) -> RefundResult:
        calls.append(request.refund_request_id)
        return await real(request)

    adapter.refund = counted  # type: ignore[method-assign]

    async def crash(*_: object) -> None:
        raise RuntimeError("the worker died")

    original = refunds_mod.apply_answer
    monkeypatch.setattr(refunds_mod, "apply_answer", crash)
    await pay.send_refunds()
    monkeypatch.setattr(refunds_mod, "apply_answer", original)
    await pay.refunds_due()
    await pay.send_refunds()
    after = await _refund(pay, refund)
    assert (after.status, after.attempts, len(calls)) == ("FAILED", 1, 1)
    assert await pay.balance(user) == 5000


async def test_busy_wallet_never_turns_a_refusal_into_review(pay: PayRig) -> None:
    """K-5: two seconds of contention was enough."""
    _, user, refund = await _returned(pay)
    await pay.simulate(f"/simulate/refunds?mode=fail&code={FINAL}")
    async with tx(pay.engine) as conn:
        await conn.execute(text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": user})
        await pay.send_refunds()
    await pay.refunds_due()
    await pay.send_refunds()
    assert (await _refund(pay, refund)).status == "FAILED"
    assert await pay.balance(user) == 5000


# ---------------------------------------------------------------- X4: the sweep and the invariants
async def test_blocked_reversals_never_starve_the_sweep(pay: PayRig, monkeypatch: pytest.MonkeyPatch) -> None:
    users = []
    for n, amount in enumerate((5000, 1000)):
        session, user = await pay.user(n)
        await pay.credited(session, amount)
        await pay.returned(session, amount)
        users.append(user)
    _low_ceiling(monkeypatch, 999)
    await pay.simulate(f"/simulate/refunds?mode=fail&code={FINAL}")
    await pay.send_refunds()
    _low_ceiling(monkeypatch, 4999)  # only the second fits
    monkeypatch.setattr(refunds_mod, "SWEEP_LIMIT", 1)
    for _ in range(3):
        await pay.send_refunds()
    assert await pay.balance(users[1]) == 1000
    assert await pay.balance(users[0]) == 0


async def test_invariants_see_a_reversal_that_now_fits(pay: PayRig, monkeypatch: pytest.MonkeyPatch) -> None:
    await _returned(pay)
    _low_ceiling(monkeypatch, 4999)
    await pay.simulate(f"/simulate/refunds?mode=fail&code={FINAL}")
    await pay.send_refunds()
    assert await pay.violations() == []  # just blocked: waiting is not corruption
    await pay.as_superuser("UPDATE return_refunds SET finished_at = finished_at - interval '6 minutes'")
    pay.expect_violations = True
    assert await pay.violations() == ["return_reversal_missing"]


# ---------------------------------------------------------------- X6, X11, X12
async def test_every_transition_has_its_evidence(pay: PayRig) -> None:
    session, _ = await pay.user()
    (paid,) = await pay.credited(session, 5000)
    await pay.returned(session, 5000)
    unpaid = await pay.order(session, 2000)
    del pay.mock.orders[str(paid)]
    await pay.send_refunds()
    await pay.age_order(unpaid, 25 * 3600)
    await pay.reconcile()
    (refund,) = await pay.refunds()
    assert refund.status == "REVIEW"
    assert (await pay.stored_order(unpaid)).status == "EXPIRED"
    linked = await pay.one("SELECT source FROM payment_events WHERE id = :e", e=refund.answer_event_id)
    assert linked.source == "refund"
    asked = "SELECT count(*) FROM payment_events WHERE source = 'query' AND merch_order_id = :o"
    assert await pay.count(asked, o=unpaid) == 1


async def test_key_is_bound_before_telebirr_is_called(pay: PayRig) -> None:
    """M-L7, C-M1: one key made an order and a return."""
    session, user = await pay.user()
    await pay.credited(session, 5000)
    key = uuid.uuid4()
    adapter = pay.api.telebirr.adapter
    real = adapter.create_order

    async def meanwhile(request: Any) -> Any:
        assert (await pay.give_back(session, 1000, key)).status_code == 422
        return await real(request)

    adapter.create_order = meanwhile  # type: ignore[method-assign]
    assert (await pay.topup(session, 2000, key)).status_code == 201
    assert await pay.balance(user) == 5000


async def test_trade_number_race_is_a_case_not_a_500(pay: PayRig) -> None:
    """K-10."""
    bodies = []
    for n in range(6):
        session, _ = await pay.user(n)
        order = await pay.order(session)
        bodies.append(pay.signed(await pay.payment_fields(order, tradeNo="SAME")))
    answers = await asyncio.gather(*(pay.hook(body) for body in bodies))
    assert [a.status_code for a in answers] == [200] * 6
    assert await pay.count("SELECT count(*) FROM ledger_entries WHERE type = 'TOPUP_CREDIT'") == 1
    assert await pay.cases() == {"PAYMENT_TRADE_NO_REUSED"}

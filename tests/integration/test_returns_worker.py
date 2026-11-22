"""B09 criterion 5 and plan D4, D5, D23: what a refund answer does, and what it must never do."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from app.adapters.telebirr.mock import MockTelebirr
from app.shared.ports import RefundRequest, RefundResult, TelebirrUnavailable
from tests._payments import REFUND_HOOK, PayRig

pytestmark = pytest.mark.slow

RETURN, REVERSAL = "RETURN_TO_TELEBIRR_DEBIT", "RETURN_REVERSAL"


# ---------------------------------------------------------------- criterion 5
async def test_refund_failure_reversal_restores_balance(pay: PayRig) -> None:
    """Criterion 5: the refund fails → the reversal restores the balance exactly; the books hold (fixture)."""
    session, user = await pay.user()
    await pay.credited(session, 5000, 10_000)
    before = await pay.balance(user)
    return_id = await pay.returned(session, 13_000)
    assert await pay.balance(user) == before - 13_000
    await pay.simulate("/simulate/refunds?mode=fail&code=NOT_PAID")

    await pay.send_refunds()

    assert await pay.balance(user) == before
    entries = await pay.ledger(user)
    assert sorted(e for e in entries if e[0] == REVERSAL) == [(REVERSAL, 3000), (REVERSAL, 10_000)]
    reversed_to = await pay.rows(
        "SELECT r.id, e.reverses_entry_id, d.id AS debit_id FROM return_refunds r "
        "JOIN ledger_entries e ON e.id = r.reversal_entry_id "
        "JOIN ledger_entries d ON d.type = 'RETURN_TO_TELEBIRR_DEBIT' AND d.ref_id = r.id"
    )
    assert len(reversed_to) == 2
    for row in reversed_to:
        assert row.reverses_entry_id == row.debit_id
    followed = await pay.follow(session, return_id)
    assert (followed["status"], followed["reversedSantim"]) == ("FAILED", 13_000)
    assert await pay.violations() == []


async def test_partial_failure_reverses_only_the_failed_refund(pay: PayRig) -> None:
    session, user = await pay.user()
    older, newest = await pay.credited(session, 5000, 10_000)
    return_id = await pay.returned(session, 13_000)
    pay.mock.orders[str(older)].refunded_santim = 2500  # telebirr will refuse the 30 from this order

    await pay.send_refunds()

    assert await pay.balance(user) == 5000  # 2000 left + exactly the 3000 that failed
    followed = await pay.follow(session, return_id)
    assert (followed["status"], followed["returnedSantim"], followed["reversedSantim"]) == (
        "FAILED",
        10_000,
        3000,
    )
    assert (await pay.stored_order(newest)).refunded_santim == 10_000
    assert (await pay.stored_order(older)).refunded_santim == 0


async def test_reversal_once_under_retries(pay: PayRig) -> None:
    session, user = await pay.user()
    await pay.credited(session, 5000)
    await pay.returned(session, 5000)
    await pay.simulate("/simulate/refunds?mode=fail")
    await pay.send_refunds()
    for _ in range(3):
        await pay.refunds_due()
        assert await pay.send_refunds() == 0  # FAILED is final
    (refund,) = await pay.refunds()
    body = pay.signed(await pay.refund_fields(refund, "FAILED"))
    assert (await pay.hook(body, REFUND_HOOK)).status_code == 200
    assert (await pay.ledger(user)).count((REVERSAL, 5000)) == 1
    assert await pay.balance(user) == 5000


async def test_failed_refund_restores_balance_but_not_room(pay: PayRig) -> None:
    """Review R1 (replaces plan F10): the order telebirr refused waits for finance."""
    session, user = await pay.user()
    (order,) = await pay.credited(session, 5000)
    await pay.returned(session, 5000)
    await pay.simulate("/simulate/refunds?mode=fail")
    await pay.send_refunds()
    assert await pay.balance(user) == 5000
    assert (await pay.wallet(session))["refundableSantim"] == 0
    assert (await pay.give_back(session, 5000)).json()["code"] == "INSUFFICIENT_REFUNDABLE"
    assert (await pay.stored_order(order)).refunds_blocked_at is not None
    assert await pay.cases() == {"REFUND_REFUSED"}


# ---------------------------------------------------------------- plan D4: unknown is not failed
@pytest.mark.parametrize("mode", ["unavailable", "lost"])
async def test_timeout_never_reverses(pay: PayRig, mode: str) -> None:
    session, user = await pay.user()
    await pay.credited(session, 5000)
    return_id = await pay.returned(session, 5000)
    await pay.simulate(f"/simulate/refunds?mode={mode}")
    for _ in range(4):
        assert await pay.send_refunds() == 1
        assert await pay.balance(user) == 0
        await pay.refunds_due()
    (refund,) = await pay.refunds()
    assert (refund.status, refund.attempts) == ("SENT", 4)
    assert (await pay.follow(session, return_id))["status"] == "PENDING"


async def test_processing_never_reverses_and_is_never_resent(pay: PayRig) -> None:
    """Review R1: "processing" is waited for."""
    session, user = await pay.user()
    await pay.credited(session, 5000)
    return_id = await pay.returned(session, 5000)
    await pay.simulate("/simulate/refunds?mode=pending")
    assert await pay.send_refunds() == 1
    for _ in range(3):
        await pay.refunds_due()
        assert await pay.send_refunds() == 0
        assert await pay.balance(user) == 0
    (refund,) = await pay.refunds()
    assert (refund.status, refund.attempts) == ("SENT", 1)
    assert (await pay.follow(session, return_id))["status"] == "PENDING"


async def test_lost_answer_retry_pays_once(pay: PayRig) -> None:
    session, user = await pay.user()
    (order,) = await pay.credited(session, 5000)
    return_id = await pay.returned(session, 5000)
    await pay.simulate("/simulate/refunds?mode=lost")
    await pay.send_refunds()
    await pay.simulate("/simulate/refunds?mode=success")
    await pay.refunds_due()
    await pay.send_refunds()
    assert len(pay.mock.refunds) == 1
    assert pay.mock.orders[str(order)].refunded_santim == 5000
    assert (await pay.follow(session, return_id))["status"] == "DONE"
    assert await pay.balance(user) == 0


async def test_refusal_after_timeout_goes_to_review(pay: PayRig) -> None:
    """A known refusal on attempt 2 proves nothing about attempt 1."""
    session, user = await pay.user()
    await pay.credited(session, 5000)
    await pay.returned(session, 5000)
    await pay.simulate("/simulate/refunds?mode=unavailable")
    await pay.send_refunds()
    await pay.simulate("/simulate/refunds?mode=fail&code=NOT_PAID")
    await pay.refunds_due()
    await pay.send_refunds()
    (refund,) = await pay.refunds()
    assert (refund.status, refund.failure_code) == ("REVIEW", "NOT_PAID")
    assert await pay.balance(user) == 0  # the debit stands
    assert await pay.cases() == {"REFUND_REVIEW"}


async def test_unknown_code_goes_to_review(pay: PayRig) -> None:
    session, user = await pay.user()
    await pay.credited(session, 5000)
    await pay.returned(session, 5000)
    await pay.simulate("/simulate/refunds?mode=fail&code=SOMETHING_NEW")
    await pay.send_refunds()
    assert (await pay.refunds())[0].status == "REVIEW"
    assert await pay.balance(user) == 0
    assert await pay.cases() == {"REFUND_REVIEW"}


async def test_window_expired_goes_to_review(pay: PayRig) -> None:
    """Plan D5, TDD §2.3: too old to refund → finance settles it by hand."""
    session, user = await pay.user()
    await pay.credited(session, 5000)
    await pay.returned(session, 5000)
    await pay.simulate("/simulate/refunds?mode=window")
    await pay.send_refunds()
    (refund,) = await pay.refunds()
    assert (refund.status, refund.failure_code) == ("REVIEW", "REFUND_WINDOW_EXPIRED")
    case = await pay.one("SELECT * FROM finance_cases")
    assert (case.kind, case.subject_id, case.user_id, case.amount_santim) == (
        "REFUND_REVIEW",
        refund.id,
        user,
        5000,
    )
    assert await pay.balance(user) == 0
    await pay.refunds_due()
    assert await pay.send_refunds() == 0  # REVIEW isn't retried


async def test_order_unknown_at_telebirr_goes_to_review(pay: PayRig) -> None:
    session, user = await pay.user()
    (order,) = await pay.credited(session, 5000)
    await pay.returned(session, 5000)
    del pay.mock.orders[str(order)]
    await pay.send_refunds()
    assert (await pay.refunds())[0].status == "REVIEW"
    assert await pay.balance(user) == 0


async def test_crash_after_claim_same_refund_id(pay: PayRig) -> None:
    session, user = await pay.user()
    await pay.credited(session, 5000)
    await pay.returned(session, 5000)
    adapter = pay.api.telebirr.adapter
    real = adapter.refund
    seen: list[Any] = []

    async def crash(request: RefundRequest) -> RefundResult:
        seen.append(request.refund_request_id)
        raise RuntimeError("the worker died")

    adapter.refund = crash  # type: ignore[method-assign]
    await pay.send_refunds()
    assert (await pay.refunds())[0].attempts == 1  # counted before the call
    assert await pay.balance(user) == 0

    async def record(request: RefundRequest) -> RefundResult:
        seen.append(request.refund_request_id)
        return await real(request)

    adapter.refund = record  # type: ignore[method-assign]
    assert await pay.send_refunds() == 0  # the lease holds
    await pay.refunds_due()
    assert await pay.send_refunds() == 1
    assert len(set(seen)) == 1
    assert (await pay.refunds())[0].status == "SUCCEEDED"


async def test_slow_first_refusal_after_a_second_attempt_never_reverses(pay: PayRig) -> None:
    """Attempt 1's refusal arrives after attempt 2 went out: it decides with the count as it is now."""
    session, user = await pay.user()
    await pay.credited(session, 5000)
    await pay.returned(session, 5000)
    await pay.simulate("/simulate/refunds?mode=fail&code=NOT_PAID")
    adapter: MockTelebirr = pay.api.telebirr.adapter
    real = adapter.refund
    calls = 0

    async def overtaken(request: RefundRequest) -> RefundResult:
        nonlocal calls
        calls += 1
        if calls == 1:
            result = await real(request)
            await pay.refunds_due()
            await pay.send_refunds()  # a second worker takes the refund while this answer is on its way
            return result
        raise TelebirrUnavailable("timed out")

    adapter.refund = overtaken  # type: ignore[method-assign]
    await pay.send_refunds()
    (refund,) = await pay.refunds()
    assert refund.status == "REVIEW"
    assert refund.attempts >= 2
    assert await pay.balance(user) == 0


async def test_backoff(pay: PayRig) -> None:
    session, _ = await pay.user()
    await pay.credited(session, 5000)
    await pay.returned(session, 5000)
    await pay.simulate("/simulate/refunds?mode=unavailable")
    for minutes in (1, 2, 4, 8):
        before = await pay.api.db_now()
        await pay.send_refunds()
        after = await pay.api.db_now()
        due = (await pay.refunds())[0].next_attempt_at
        wait = timedelta(minutes=minutes)
        assert before + wait <= due <= after + wait
        await pay.refunds_due()


async def test_overdue_case_at_24_h(pay: PayRig) -> None:
    session, user = await pay.user()
    await pay.credited(session, 5000)
    await pay.returned(session, 5000)
    await pay.simulate("/simulate/refunds?mode=unavailable")
    await pay.send_refunds()
    assert await pay.cases() == set()
    await pay.as_superuser("UPDATE return_refunds SET created_at = created_at - interval '25 hours'")
    for _ in range(2):
        await pay.send_refunds()
    assert await pay.count("SELECT count(*) FROM finance_cases WHERE kind = 'REFUND_OVERDUE'") == 1
    assert (await pay.refunds())[0].status == "REVIEW"  # review R1: no retry races finance settling it
    assert await pay.balance(user) == 0


# ---------------------------------------------------------------- plan D23
async def test_reversal_at_ceiling_retried(pay: PayRig) -> None:
    """The real ETB 2,000 ceiling. Since review R2 only refunds of spends can take a balance to it (B07)."""
    from app.core.money import Santim
    from app.modules.lifecycle.interface import run_action
    from app.modules.wallet.interface import LedgerType, RefType, debit
    from app.shared.db import tx
    from tests._db import approved_adjustment
    from tests._drops import insert_drop, insert_product

    session, user = await pay.user()
    await pay.credited(session, 100_000)
    async with tx(pay.engine) as conn:
        product = await insert_product(conn)
        drop, _ = await insert_drop(conn, product, entry_fee_santim=1000, min_registrations=5)
    joined = await pay.api.client.post(
        f"/v1/drops/{drop}/registrations", headers=pay.api.write_headers(session)
    )
    assert joined.status_code == 201, joined.text
    await pay.fund(user, 1000)
    await pay.returned(session, 100_000)
    await pay.fund(user, 100_000)
    await pay.as_superuser(
        "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) + interval '10 minutes' "
        "WHERE id = :d",
        d=drop,
    )
    await run_action(pay.engine, "gate", drop)  # postponed: the fee comes back, over the cap
    assert await pay.balance(user) == 101_000
    await pay.simulate("/simulate/refunds?mode=fail")

    await pay.send_refunds()  # 1,010 and a reversal of 1,000 don't fit under 2,000

    assert await pay.balance(user) == 101_000
    assert await pay.cases() == {"REFUND_REFUSED", "REVERSAL_BLOCKED"}
    assert await pay.count("SELECT count(*) FROM return_refunds WHERE status = 'FAILED'") == 1
    assert await pay.count("SELECT count(*) FROM ledger_entries WHERE type = :t", t=REVERSAL) == 0
    assert await pay.violations() == []  # waiting is not corruption
    await pay.send_refunds()
    assert await pay.balance(user) == 101_000

    async with tx(pay.engine) as conn:  # room appears
        approval = await approved_adjustment(conn, user, -1000)
        await debit(
            conn, user, Santim(1000), LedgerType.ADMIN_ADJUSTMENT, RefType.ADMIN, approval, "make-room"
        )
    await pay.send_refunds()
    assert await pay.balance(user) == 200_000  # exactly the ceiling fits
    assert await pay.count("SELECT count(*) FROM ledger_entries WHERE type = :t", t=REVERSAL) == 1


async def test_one_bad_refund_never_stops_the_others(pay: PayRig) -> None:
    session, _ = await pay.user()
    await pay.credited(session, 5000, 10_000)
    await pay.returned(session, 13_000)
    real = pay.api.telebirr.adapter.refund

    async def one_breaks(request: RefundRequest) -> RefundResult:
        if request.amount_santim == 10_000:
            raise RuntimeError("boom")
        return await real(request)

    pay.api.telebirr.adapter.refund = one_breaks  # type: ignore[method-assign]
    await pay.send_refunds()
    assert [(r.amount_santim, r.status) for r in await pay.refunds()] == [
        (10_000, "SENT"),
        (3000, "SUCCEEDED"),
    ]

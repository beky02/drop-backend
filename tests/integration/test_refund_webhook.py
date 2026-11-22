"""B09 plan D9: `POST /webhooks/telebirr/refund`, how a processing refund ends."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import pytest

import app.modules.wallet.service as wallet_service
from tests._payments import REFUND_HOOK, PayRig

pytestmark = pytest.mark.slow

REVERSAL = "RETURN_REVERSAL"


async def _processing(pay: PayRig, *amounts: int) -> tuple[dict[str, Any], uuid.UUID, uuid.UUID, list[Any]]:
    """A return over top-ups of 100 and 50 (or `amounts`), every refund still processing at telebirr."""
    session, user = await pay.user()
    tops = amounts or (5000,)
    await pay.credited(session, *tops)
    return_id = await pay.returned(session, sum(tops))
    await pay.simulate("/simulate/refunds?mode=pending")
    await pay.send_refunds()
    return session, user, return_id, await pay.refunds()


async def _finish(pay: PayRig, refund: Any, outcome: str, code: str = "NOT_PAID") -> bytes:
    await pay.simulate(f"/simulate/refund/{refund.id}?outcome={outcome}&code={code}")
    return pay.api.telebirr.sink.raw[-1]


async def test_success(pay: PayRig) -> None:
    session, user, return_id, (refund,) = await _processing(pay)
    resp = await pay.hook(await _finish(pay, refund, "success"), REFUND_HOOK)
    assert (resp.status_code, resp.content) == (200, b"")
    (after,) = await pay.refunds()
    assert after.status == "SUCCEEDED"
    assert after.telebirr_refund_no.startswith("RF")
    assert (await pay.stored_order(refund.order_id)).refunded_santim == 5000
    assert (await pay.follow(session, return_id))["status"] == "DONE"
    assert await pay.balance(user) == 0


async def test_failed_reverses(pay: PayRig) -> None:
    """An asynchronous failure reverses: telebirr was processing the only attempt (review R1)."""
    session, user, return_id, (refund,) = await _processing(pay)
    await pay.refunds_due()
    assert await pay.send_refunds() == 0  # never a second attempt
    resp = await pay.hook(await _finish(pay, refund, "fail", "NOT_PAID"), REFUND_HOOK)
    assert resp.status_code == 200
    (after,) = await pay.refunds()
    assert (after.status, after.failure_code) == ("FAILED", "NOT_PAID")
    assert await pay.balance(user) == 5000
    assert (await pay.follow(session, return_id))["status"] == "FAILED"


async def test_unknown_code_in_a_notify_goes_to_review(pay: PayRig) -> None:
    """Review R1 (replaces plan D4 b): telebirr's signature doesn't make an unknown code final."""
    _, user, _, (refund,) = await _processing(pay)
    resp = await pay.hook(await _finish(pay, refund, "fail", "ACCOUNT_CLOSED"), REFUND_HOOK)
    assert resp.status_code == 200
    (after,) = await pay.refunds()
    assert (after.status, after.failure_code) == ("REVIEW", "UNKNOWN_CODE")
    assert await pay.balance(user) == 0


async def test_two_partial_refunds_told_apart(pay: PayRig) -> None:
    """Plan F5: two refunds of one order differ only in their request id."""
    session, user = await pay.user()
    await pay.credited(session, 5000)
    await pay.returned(session, 3000)
    await pay.returned(session, 2000)
    await pay.simulate("/simulate/refunds?mode=pending")
    await pay.send_refunds()
    bigger, smaller = await pay.refunds()
    assert bigger.order_id == smaller.order_id
    await pay.hook(await _finish(pay, smaller, "fail"), REFUND_HOOK)
    assert [r.status for r in await pay.refunds()] == ["SENT", "FAILED"]
    assert await pay.balance(user) == 2000


async def test_failed_notify_never_settles_a_review(pay: PayRig) -> None:
    """Review R1: REVIEW is sticky, even to a known code."""
    session, user = await pay.user()
    await pay.credited(session, 5000)
    await pay.returned(session, 5000)
    await pay.simulate("/simulate/refunds?mode=fail&code=SOMETHING_NEW")
    await pay.send_refunds()
    (refund,) = await pay.refunds()
    assert refund.status == "REVIEW"
    body = pay.signed(await pay.refund_fields(refund, "FAILED", failureCode="NOT_PAID"))
    assert (await pay.hook(body, REFUND_HOOK)).status_code == 200
    assert (await pay.refunds())[0].status == "REVIEW"
    assert await pay.balance(user) == 0


async def test_window_in_a_notify_still_goes_to_review(pay: PayRig) -> None:
    _, user, _, (refund,) = await _processing(pay)
    await pay.hook(await _finish(pay, refund, "fail", "REFUND_WINDOW_EXPIRED"), REFUND_HOOK)
    assert (await pay.refunds())[0].status == "REVIEW"
    assert await pay.balance(user) == 0


@pytest.mark.parametrize("forgery", ["other_key", "junk", "nested"])
async def test_forged_400(pay: PayRig, forgery: str) -> None:
    _, user, _, (refund,) = await _processing(pay)
    body = {
        "other_key": pay.signed(await pay.refund_fields(refund, "FAILED"), key="merchant"),
        "junk": b"status=FAILED",
        "nested": b"[" * 8192,
    }[forgery]
    assert (await pay.hook(body, REFUND_HOOK)).status_code == 400
    stored = await pay.one("SELECT * FROM payment_events WHERE source = 'notify.refund'")
    assert stored.signature_valid is False
    assert bytes(stored.raw_bytes) == body[:1024]
    assert (await pay.refunds())[0].status == "SENT"
    assert await pay.balance(user) == 0


@pytest.mark.parametrize("outcome", ["success", "fail"])
async def test_replay_once(pay: PayRig, outcome: str) -> None:
    _, user, _, (refund,) = await _processing(pay)
    body = await _finish(pay, refund, outcome)
    for _ in range(3):
        assert (await pay.hook(body, REFUND_HOOK)).status_code == 200
    reversals = [e for e in await pay.ledger(user) if e[0] == REVERSAL]
    assert len(reversals) == (1 if outcome == "fail" else 0)
    expected = 0 if outcome == "fail" else 5000
    assert (await pay.stored_order(refund.order_id)).refunded_santim == expected
    assert await pay.cases() == ({"REFUND_REFUSED"} if outcome == "fail" else set())


async def test_success_after_reversal_case_only(pay: PayRig) -> None:
    _, user, _, (refund,) = await _processing(pay)
    await pay.hook(await _finish(pay, refund, "fail"), REFUND_HOOK)
    ledger = await pay.ledger(user)
    body = pay.signed(await pay.refund_fields(refund, "SUCCEEDED"))
    assert (await pay.hook(body, REFUND_HOOK)).status_code == 200
    assert await pay.ledger(user) == ledger
    assert (await pay.refunds())[0].status == "FAILED"
    assert await pay.cases() == {"REFUND_REFUSED", "REFUND_AFTER_FAILURE"}
    pay.expect_violations = True  # telebirr says it paid too: the nightly check must shout
    assert await pay.violations() == ["refunded_and_reversed"]


async def test_success_stops_a_waiting_reversal(pay: PayRig, monkeypatch: pytest.MonkeyPatch) -> None:
    """FAILED, the reversal waits for room, then telebirr says it paid: the reversal never books."""
    session, user = await pay.user()
    await pay.credited(session, 5000)
    await pay.returned(session, 5000)
    monkeypatch.setattr(wallet_service, "BALANCE_HARD_CEILING_SANTIM", 4999)
    await pay.simulate("/simulate/refunds?mode=fail")
    await pay.send_refunds()
    blocked = await pay.one("SELECT * FROM return_refunds WHERE reversal_entry_id IS NULL")
    body = pay.signed(await pay.refund_fields(blocked, "SUCCEEDED"))
    assert (await pay.hook(body, REFUND_HOOK)).status_code == 200
    monkeypatch.undo()  # room
    await pay.send_refunds()
    waiting = await pay.one("SELECT * FROM return_refunds WHERE id = :i", i=blocked.id)
    assert waiting.reversal_entry_id is None
    assert await pay.balance(user) == 0
    assert await pay.cases() == {"REFUND_REFUSED", "REVERSAL_BLOCKED", "REFUND_AFTER_FAILURE"}


async def test_failed_after_success_is_a_conflict(pay: PayRig) -> None:
    _, user, _, (refund,) = await _processing(pay)
    await pay.hook(await _finish(pay, refund, "success"), REFUND_HOOK)
    body = pay.signed(await pay.refund_fields(refund, "FAILED"))
    assert (await pay.hook(body, REFUND_HOOK)).status_code == 200
    assert await pay.balance(user) == 0
    assert await pay.cases() == {"REFUND_CONFLICT"}


async def test_stale_failed_never_reverses(pay: PayRig) -> None:
    _, user, _, (refund,) = await _processing(pay)
    old = (await pay.api.db_now() - timedelta(days=2)).isoformat()
    body = pay.signed(await pay.refund_fields(refund, "FAILED", notifyTime=old))
    assert (await pay.hook(body, REFUND_HOOK)).status_code == 200
    assert await pay.balance(user) == 0
    assert (await pay.refunds())[0].status == "SENT"
    assert await pay.cases() == {"REFUND_STALE_NOTIFY"}


@pytest.mark.parametrize(
    ("change", "case"),
    [
        ({"refundRequestNo": str(uuid.uuid4())}, "REFUND_UNKNOWN"),
        ({"amount": "49.99"}, "REFUND_MISMATCH"),
        ({"merchOrderId": str(uuid.uuid4())}, "REFUND_MISMATCH"),
    ],
)
async def test_unusable_200_case_only(pay: PayRig, change: dict[str, str], case: str) -> None:
    _, user, _, (refund,) = await _processing(pay)
    body = pay.signed({**await pay.refund_fields(refund, "FAILED"), **change})
    assert (await pay.hook(body, REFUND_HOOK)).status_code == 200
    assert (await pay.refunds())[0].status == "SENT"
    assert await pay.balance(user) == 0
    assert await pay.cases() == {case}


async def test_payment_notify_on_the_refund_url(pay: PayRig) -> None:
    """Review R6: the wrong kind counts as unverified: 400, nothing applied, a case."""
    _, user, _, (refund,) = await _processing(pay)
    fields = {**await pay.refund_fields(refund, "FAILED"), "notifyType": "PAYMENT", "status": "PAID"}
    assert (await pay.hook(pay.signed(fields), REFUND_HOOK)).status_code == 400
    assert (await pay.refunds())[0].status == "SENT"
    assert await pay.balance(user) == 0
    assert await pay.cases() == {"WEBHOOK_WRONG_KIND"}


async def test_answer_for_an_unsent_refund(pay: PayRig) -> None:
    session, user = await pay.user()
    await pay.credited(session, 5000)
    await pay.returned(session, 5000)
    (refund,) = await pay.refunds()
    body = pay.signed(await pay.refund_fields(refund, "FAILED"))
    assert (await pay.hook(body, REFUND_HOOK)).status_code == 200
    assert await pay.balance(user) == 0
    assert await pay.cases() == {"REFUND_UNEXPECTED"}

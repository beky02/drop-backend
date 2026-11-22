"""B09 criterion 4: `POST /wallet/returns` refunds the user's own top-ups, newest first, as in the golden."""

from __future__ import annotations

import uuid

import pytest

from tests._db import set_test_flags
from tests._payments import PayRig
from tests.golden._golden import params

pytestmark = pytest.mark.slow

RETURN, REVERSAL = "RETURN_TO_TELEBIRR_DEBIT", "RETURN_REVERSAL"


def _at_telebirr(pay: PayRig) -> list[tuple[uuid.UUID, int]]:
    """What telebirr was actually asked to refund, biggest first."""
    sent = [(uuid.UUID(r.order.merch_order_id), r.amount_santim) for r in pay.mock.refunds.values()]
    return sorted(sent, key=lambda row: -row[1])


# ---------------------------------------------------------------- criterion 4
async def test_return_130_refunds_100_then_30(pay: PayRig) -> None:
    """Criterion 4: top-ups of 50 then 100 (the newest); return 130 → refund(100) + refund(30)."""
    session, user = await pay.user()
    older, newest = await pay.credited(session, 5000, 10_000)

    return_id = await pay.returned(session, 13_000)

    assert await pay.ledger(user) == [
        ("TOPUP_CREDIT", 5000),
        ("TOPUP_CREDIT", 10_000),
        (RETURN, -10_000),
        (RETURN, -3000),
    ]
    assert await pay.balance(user) == 2000
    assert await pay.send_refunds() == 2
    assert _at_telebirr(pay) == [(newest, 10_000), (older, 3000)]
    followed = await pay.follow(session, return_id)
    assert (followed["status"], followed["returnedSantim"], followed["reversedSantim"]) == ("DONE", 13_000, 0)
    assert (await pay.stored_order(newest)).refunded_santim == 10_000
    assert (await pay.stored_order(older)).refunded_santim == 3000


async def test_tdd_example_balance_130(pay: PayRig) -> None:
    """TDD §2.3: "a balance of ETB 130 from top-ups of 100 + 50": 20 was spent, all of the balance returns."""
    from app.shared.db import db_now_ms, tx
    from tests._bidders import live_drop, register

    session, user = await pay.user()
    older, newest = await pay.credited(session, 5000, 10_000)
    drop = await live_drop(pay.engine, entry_fee_santim=2000)
    async with tx(pay.engine) as conn:
        await register(conn, drop, user, 2000, await db_now_ms(conn))
    assert (await pay.wallet(session))["refundableSantim"] == 13_000
    await pay.returned(session, 13_000)
    await pay.send_refunds()
    assert _at_telebirr(pay) == [(newest, 10_000), (older, 3000)]
    assert await pay.balance(user) == 0


@pytest.mark.parametrize("row", params("refund_alloc_cases.csv", "case"))
async def test_return_matches_golden(pay: PayRig, row: dict[str, str]) -> None:
    """Every golden row, through the API, the ledger and telebirr."""
    session, user = await pay.user()
    tops = []
    for item in row["topups_newest_first"].split(";"):
        top, paid_text, refunded_text = item.split(":")
        tops.append((top, int(paid_text), int(refunded_text)))
    ids: dict[str, uuid.UUID] = {}
    for name, paid, refunded in reversed(tops):  # oldest first
        (ids[name],) = await pay.credited(session, paid)
        if refunded:  # what the row says was refunded before: a return while this order is the newest
            await pay.returned(session, refunded)
            await pay.send_refunds()
    pay.mock.refunds.clear()
    before = await pay.ledger(user)
    amount = int(row["amount_santim"])

    if row["expected"] == "INSUFFICIENT_REFUNDABLE":
        await pay.fund(user, amount)  # enough balance, not enough top-ups to take it back
        before = await pay.ledger(user)
        refused = await pay.give_back(session, amount)
        assert (refused.status_code, refused.json()["code"]) == (409, "INSUFFICIENT_REFUNDABLE")
        assert await pay.ledger(user) == before
        return

    await pay.returned(session, amount)
    await pay.send_refunds()
    wanted = []
    for item in row["expected"].split(";"):
        name, part = item.split(":")
        wanted.append((ids[name], int(part)))
    assert (await pay.ledger(user))[len(before) :] == [(RETURN, -part) for _, part in wanted]
    assert _at_telebirr(pay) == sorted(wanted, key=lambda w: -w[1])


async def test_newest_means_paid_last_not_created_last(pay: PayRig) -> None:
    """Plan D13."""
    session, _ = await pay.user()
    created_first, created_last = await pay.order(session, 5000), await pay.order(session, 5000)
    await pay.pay(created_last)
    await pay.pay(created_first)
    await pay.returned(session, 5000)
    await pay.send_refunds()
    assert _at_telebirr(pay) == [(created_first, 5000)]


# ---------------------------------------------------------------- the request
async def test_one_debit_per_refund_at_once(pay: PayRig) -> None:
    """Plan D3 and the spec's "immediately": debited before any refund has gone out."""
    session, user = await pay.user()
    await pay.credited(session, 5000, 10_000)
    resp = await pay.give_back(session, 13_000)
    assert resp.status_code == 202
    assert resp.json()["status"] == "PENDING"
    refunds = await pay.refunds()
    assert [(r.status, r.attempts, r.amount_santim) for r in refunds] == [
        ("QUEUED", 0, 10_000),
        ("QUEUED", 0, 3000),
    ]
    debits = await pay.rows(
        "SELECT ref_id, amount_santim FROM ledger_entries WHERE type = :t AND user_id = :u",
        t=RETURN,
        u=user,
    )
    assert {(d.ref_id, -d.amount_santim) for d in debits} == {(r.id, r.amount_santim) for r in refunds}
    assert pay.mock.refunds == {}


async def test_no_network_in_request(pay: PayRig) -> None:
    session, _ = await pay.user()
    await pay.credited(session, 5000)

    async def never(*args: object, **kwargs: object) -> None:
        raise AssertionError("the request must not call telebirr")

    pay.api.telebirr.adapter.refund = never  # type: ignore[assignment,method-assign]
    assert (await pay.give_back(session, 5000)).status_code == 202


async def test_same_key_one_return(pay: PayRig) -> None:
    session, user = await pay.user()
    await pay.credited(session, 10_000)
    key = uuid.uuid4()
    first = await pay.give_back(session, 3000, key)
    again = await pay.give_back(session, 3000, key)
    assert (again.status_code, again.json()) == (202, first.json())
    assert await pay.balance(user) == 7000
    assert len(await pay.refunds()) == 1
    assert (await pay.give_back(session, 4000, key)).status_code == 422


async def test_key_of_a_topup_is_not_a_return(pay: PayRig) -> None:
    session, _ = await pay.user()
    key = uuid.uuid4()
    assert (await pay.topup(session, 5000, key)).status_code == 201
    assert (await pay.give_back(session, 5000, key)).status_code == 422


async def test_insufficient_funds_shortfall(pay: PayRig) -> None:
    session, user = await pay.user()
    await pay.credited(session, 5000)
    resp = await pay.give_back(session, 5300)
    assert resp.status_code == 409
    assert (resp.json()["code"], resp.json()["shortfallSantim"]) == ("INSUFFICIENT_FUNDS", 300)
    assert await pay.balance(user) == 5000
    assert await pay.refunds() == []


async def test_without_a_wallet_nothing_is_written(pay: PayRig) -> None:
    session, user = await pay.user()
    resp = await pay.give_back(session, 100)
    assert (resp.json()["code"], resp.json()["shortfallSantim"]) == ("INSUFFICIENT_FUNDS", 100)
    assert await pay.count("SELECT count(*) FROM wallets WHERE user_id = :u", u=user) == 0


async def test_insufficient_refundable(pay: PayRig) -> None:
    session, user = await pay.user()
    await pay.credited(session, 5000)
    await pay.fund(user, 4000)
    resp = await pay.give_back(session, 6000)
    assert (resp.status_code, resp.json()["code"]) == (409, "INSUFFICIENT_REFUNDABLE")
    assert "shortfallSantim" not in resp.json()
    assert await pay.balance(user) == 9000


async def test_never_another_users_topup(pay: PayRig) -> None:
    rich, _ = await pay.user()
    await pay.credited(rich, 10_000)
    poor, user = await pay.user(1)
    await pay.fund(user, 5000)
    resp = await pay.give_back(poor, 5000)
    assert resp.json()["code"] == "INSUFFICIENT_REFUNDABLE"
    assert (await pay.wallet(poor))["refundableSantim"] == 0


async def test_in_flight_refunds_count_as_used(pay: PayRig) -> None:
    session, user = await pay.user()
    await pay.credited(session, 5000)
    await pay.returned(session, 4000)  # still queued
    await pay.fund(user, 4000)
    assert (await pay.wallet(session))["refundableSantim"] == 1000
    assert (await pay.give_back(session, 1001)).json()["code"] == "INSUFFICIENT_REFUNDABLE"


@pytest.mark.parametrize("amount", [99, 200_001, 0, -1, "500", 500.0, True, None])
async def test_amount_rules_422(pay: PayRig, amount: object) -> None:
    session, _ = await pay.user()
    assert (await pay.give_back(session, amount)).status_code == 422


async def test_return_works_with_flags_off(pay: PayRig) -> None:
    """ADR-009: users always get their money back."""
    session, user = await pay.user()
    await pay.credited(session, 5000)
    await set_test_flags(pay.urls, TOPUP_ENABLED=False, PAID_BIDDING_ENABLED=False, FREE_TOKENS_ENABLED=False)
    return_id = await pay.returned(session, 5000)
    await pay.send_refunds()
    assert (await pay.follow(session, return_id))["status"] == "DONE"
    assert await pay.balance(user) == 0


@pytest.mark.parametrize("column", ["break_until", "excluded_until"])
async def test_return_allowed_on_break(pay: PayRig, column: str) -> None:
    session, user = await pay.user()
    await pay.credited(session, 5000)
    await pay.restrict(user, column)
    assert (await pay.give_back(session, 5000)).status_code == 202


async def test_returns_dont_touch_spend_limits(pay: PayRig) -> None:
    session, user = await pay.user()
    await pay.credited(session, 50_000)
    await pay.returned(session, 50_000)  # more than the ETB 300 daily limit
    assert await pay.count("SELECT count(*) FROM spend_counters WHERE user_id = :u", u=user) == 0


# ---------------------------------------------------------------- follow
@pytest.mark.parametrize(
    ("mode", "status", "returned", "reversed_"),
    [
        (None, "PENDING", 0, 0),
        ("pending", "PENDING", 0, 0),
        ("success", "DONE", 5000, 0),
        ("fail", "FAILED", 0, 5000),
        ("window", "PENDING", 0, 0),
    ],
)
async def test_get_return(pay: PayRig, mode: str | None, status: str, returned: int, reversed_: int) -> None:
    session, _ = await pay.user()
    await pay.credited(session, 5000)
    return_id = await pay.returned(session, 5000)
    if mode:
        await pay.simulate(f"/simulate/refunds?mode={mode}")
        await pay.send_refunds()
    assert await pay.follow(session, return_id) == {
        "returnId": str(return_id),
        "status": status,
        "amountSantim": 5000,
        "returnedSantim": returned,
        "reversedSantim": reversed_,
    }


async def test_other_users_return_404(pay: PayRig) -> None:
    owner, _ = await pay.user()
    await pay.credited(owner, 5000)
    return_id = await pay.returned(owner, 5000)
    other, _ = await pay.user(1)
    resp = await pay.api.client.get(f"/v1/wallet/returns/{return_id}", headers=pay.api.bearer(other))
    assert (resp.status_code, resp.json()["code"]) == (404, "NOT_FOUND")

"""B09h: the behaviour behind the sentences that contract 0.9.1 corrects.

These passed before the wording changed. They pin what the server does, so a change of it has to change the
text as well. B09j changed two on purpose (contract 0.10.0): an unreadable body is 422, and only UTF-8 is
read. They don't read the text (`test_b09h_wording.py`), and they run against our telebirr mock.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any, Final

import pytest

from app.modules.topups import reconcile
from app.shared.db import db_now_ms, tx
from app.shared.idempotency import lock_key
from app.shared.ports import (
    CreateOrderRequest,
    OrderPayload,
    OrderState,
    OrderStatus,
    SettlementReport,
    SettlementRow,
    TelebirrError,
    TelebirrOrderNotFound,
    TelebirrUnavailable,
)
from tests._bidders import live_drop, make_bidders, post_bid, register
from tests._db import ADMIN_A, ADMIN_B, DbUrls
from tests._keys import KeySet
from tests._payments import PayRig, pay_rig

pytestmark = pytest.mark.slow

DAY_S = 24 * 3600
Session = dict[str, Any]


async def _notify(pay: PayRig, order: uuid.UUID, amount: str = "50.00", **over: str) -> int:
    body = pay.signed(await pay.payment_fields(order, amount, **over))
    return (await pay.hook(body)).status_code


def _answers(
    pay: PayRig,
    monkeypatch: pytest.MonkeyPatch,
    state: OrderState | None,
    amount: int = 5000,
    trade_no: str | None = None,
    paid_at: datetime | None = None,
) -> None:
    """What telebirr answers when asked. None: it has no such order."""

    async def query(order: uuid.UUID) -> OrderStatus:
        evidence = {"merchOrderId": str(order)}
        if state is None:
            raise TelebirrOrderNotFound(evidence=evidence)
        return OrderStatus(order, state, amount, trade_no, paid_at, evidence)

    monkeypatch.setattr(pay.api.telebirr.adapter, "query_order", query)


def _settlement_lists(pay: PayRig, monkeypatch: pytest.MonkeyPatch, order: uuid.UUID, amount: int) -> None:
    async def report(day: Any) -> SettlementReport:
        row = SettlementRow("PAYMENT", order, amount, None)
        return SettlementReport(day, (row,), evidence={"day": day.isoformat()})

    monkeypatch.setattr(pay.api.telebirr.adapter, "fetch_settlement", report)


async def _untimely(pay: PayRig, when: str = "old") -> str:
    now = await pay.api.db_now()
    if when == "unreadable":
        return "not a time"
    return (now - timedelta(days=9) if when == "old" else now + timedelta(minutes=9)).isoformat()


async def _unapplied(pay: PayRig, cause: str) -> tuple[Session, uuid.UUID, uuid.UUID]:
    """A PENDING order of 5000 with a reported payment that can't be applied."""
    session, user = await pay.user()
    if cause == "trade":
        other = await pay.order(session, 1000)
        assert await _notify(pay, other, "10.00", tradeNo="TAKEN") == 200
    order = await pay.order(session)
    if cause == "trade":
        assert await _notify(pay, order, tradeNo="TAKEN") == 200
    else:
        assert await _notify(pay, order, "70.00") == 200
    stored = await pay.stored_order(order)
    assert (stored.status, stored.next_check_at) == ("PENDING", None)
    return session, user, order


async def _due(pay: PayRig, order: uuid.UUID) -> None:
    await pay.as_superuser(
        "UPDATE topup_orders SET next_check_at = clock_timestamp() - interval '1 second' WHERE id = :id",
        id=order,
    )


# ---------------------------------------------------------------- K1: when the server asks again
@pytest.mark.parametrize("failure", ["unreachable", "unusable", "not applied"])
async def test_failed_query_is_repeated(pay: PayRig, monkeypatch: pytest.MonkeyPatch, failure: str) -> None:
    session, _ = await pay.user()
    order = await pay.order(session)
    await pay.age_order(order, 3 * DAY_S)

    async def fails(*args: object) -> OrderStatus:
        if failure == "unreachable":
            raise TelebirrUnavailable("down")
        raise TelebirrError("unusable")

    if failure == "not applied":
        _answers(pay, monkeypatch, "PAID")
        monkeypatch.setattr(reconcile, "settle", fails)
    else:
        monkeypatch.setattr(pay.api.telebirr.adapter, "query_order", fails)
    await _due(pay, order)
    for _ in range(3):
        assert await pay.reconcile() == 1
        stored = await pay.stored_order(order)
        assert stored.status == "PENDING"
        # repeated at any age: past 24 h, unanswered, every third tick (B09b); otherwise the next tick
        assert stored.next_check_at <= await pay.api.db_now() + timedelta(seconds=180)
        await pay.age_order(order, 180)


@pytest.mark.parametrize("when", ["old", "ahead", "unreadable"])
async def test_untimely_notify_asks_at_any_age(
    pay: PayRig, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    session, user = await pay.user()
    order = await pay.order(session)
    await pay.age_order(order, 30 * DAY_S)
    _answers(pay, monkeypatch, "PENDING")
    assert await pay.reconcile() == 1
    stored = await pay.stored_order(order)
    assert (stored.status, stored.next_check_at) == ("EXPIRED", None)
    assert await _notify(pay, order, notifyTime=await _untimely(pay, when)) == 200
    _answers(pay, monkeypatch, "PAID")
    assert await pay.reconcile() == 1
    assert await pay.balance(user) == 5000


@pytest.mark.parametrize(
    ("source", "state", "stops"),
    [
        ("answer", "PAID", True),
        ("answer", "FAILED", True),
        ("answer", "EXPIRED", True),
        ("answer", "PENDING", False),
        ("notify", "PAID", True),
        ("notify", "FAILED", False),
        ("notify", "EXPIRED", False),
        ("notify", "PENDING", False),
    ],
)
async def test_which_reports_stop_asking(
    pay: PayRig, monkeypatch: pytest.MonkeyPatch, source: str, state: OrderState, stops: bool
) -> None:
    """All report another amount than the order's."""
    session, _ = await pay.user()
    order = await pay.order(session)
    await pay.age_order(order, 180)
    if source == "answer":
        _answers(pay, monkeypatch, state, 7000)
        assert await pay.reconcile() == 1
    else:
        assert await _notify(pay, order, "70.00", status=state) == 200
    assert ((await pay.stored_order(order)).next_check_at is None) is stops


async def test_closed_order_other_amount_keeps_asking(pay: PayRig, monkeypatch: pytest.MonkeyPatch) -> None:
    """The stop on a failure of another amount is for a pending order only."""
    session, _ = await pay.user()
    order = await pay.order(session)
    assert await _notify(pay, order, status="FAILED") == 200
    await pay.age_order(order, 180)
    _answers(pay, monkeypatch, "FAILED", 7000)
    assert await pay.reconcile() == 1
    stored = await pay.stored_order(order)
    assert (stored.status, stored.next_check_at is not None) == ("FAILED", True)
    assert await pay.cases() == set()


async def test_later_copy_of_untimely_notify_asks_nothing(
    pay: PayRig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review R-2: only a copy that is processed makes the server ask (the webhook's Copies)."""
    session, _ = await pay.user()
    order = await pay.order(session)
    await pay.age_order(order, 30 * DAY_S)
    _answers(pay, monkeypatch, "PENDING")
    body = pay.signed(await pay.payment_fields(order, notifyTime=await _untimely(pay)))
    for _ in range(3):
        assert (await pay.hook(body)).status_code == 200
    assert await pay.reconcile() == 1
    stored = await pay.stored_order(order)
    assert (stored.status, stored.next_check_at) == ("EXPIRED", None)
    assert (await pay.hook(body)).status_code == 200
    assert (await pay.stored_order(order)).next_check_at is None


async def test_untimely_notify_of_unknown_order_is_flagged(pay: PayRig) -> None:
    """Review R-3: nothing to ask about."""
    assert await _notify(pay, uuid.uuid4(), notifyTime=await _untimely(pay)) == 200
    assert await pay.cases() == {"PAYMENT_UNKNOWN_ORDER"}
    assert await pay.count("SELECT count(*) FROM topup_orders") == 0


@pytest.mark.parametrize("source", ["answer", "notify"])
async def test_used_trade_number_stops_asking(
    pay: PayRig, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    session, _ = await pay.user()
    first, second = await pay.order(session), await pay.order(session)
    assert await _notify(pay, first, tradeNo="TAKEN") == 200
    await pay.age_order(second, 180)
    if source == "answer":
        _answers(pay, monkeypatch, "PAID", trade_no="TAKEN")
        assert await pay.reconcile() == 1
    else:
        assert await _notify(pay, second, tradeNo="TAKEN") == 200
    stored = await pay.stored_order(second)
    assert (stored.status, stored.next_check_at) == ("PENDING", None)


@pytest.mark.parametrize(("amount", "asks"), [(5000, True), (7000, False)])
async def test_settlement_asks_only_for_the_amount(
    pay: PayRig, monkeypatch: pytest.MonkeyPatch, amount: int, asks: bool
) -> None:
    _, user, order = await _unapplied(pay, "amount")
    _settlement_lists(pay, monkeypatch, order, amount)
    await pay.settle()
    assert ((await pay.stored_order(order)).next_check_at is not None) is asks
    assert await pay.balance(user) == 0


# ---------------------------------------------------------------- K2: late
async def test_notify_time_is_when_it_was_sent(pay: PayRig) -> None:
    session, user = await pay.user()
    order = await pay.order(session)
    await pay.age_order(order, 14 * 60)
    await pay.lose_notify(order)  # paid at 14 minutes: in time
    sent = await pay.api.db_now() + timedelta(minutes=2)  # at 16, and still fresh
    assert await _notify(pay, order, notifyTime=sent.isoformat()) == 200
    assert await pay.balance(user) == 5000
    assert await pay.cases() == {"PAYMENT_LATE"}


async def test_untimed_late_payment_is_flagged_for_room_only(
    pay: PayRig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not flagged as late, but still flagged for what else is wrong with it."""
    session, user = await pay.user()
    order = await pay.order(session)
    await pay.age_order(order, 3600)
    await pay.fund(user, 100_000)
    _answers(pay, monkeypatch, "PAID")
    assert await pay.reconcile() == 1
    assert await pay.cases() == {"PAYMENT_OVER_CAP"}


# ---------------------------------------------------------------- K3, N2: an untimely or undated notify
async def test_old_amount_judged_when_paid(pay: PayRig) -> None:
    session, _ = await pay.user()
    (order,) = await pay.credited(session, 5000)
    assert await _notify(pay, order, "70.00", notifyTime=await _untimely(pay)) == 200
    assert await pay.cases() == {"PAYMENT_AMOUNT_MISMATCH"}


async def test_notify_without_time_is_malformed(pay: PayRig) -> None:
    session, _ = await pay.user()
    order = await pay.order(session)
    before = await pay.stored_order(order)
    fields = await pay.payment_fields(order)
    del fields["notifyTime"]
    assert (await pay.hook(pay.signed(fields))).status_code == 400
    assert await pay.cases() == {"WEBHOOK_MALFORMED"}
    assert await pay.stored_order(order) == before  # nothing is asked


# ---------------------------------------------------------------- K4: room
@pytest.mark.parametrize(
    ("age_s", "room"), [(16 * 60, 95_000), (20 * 60 - 5, 95_000), (20 * 60 + 1, 100_000)]
)
async def test_room_held_20_minutes_still_payable(pay: PayRig, age_s: int, room: int) -> None:
    session, user = await pay.user()
    order = await pay.order(session)
    await pay.age_order(order, age_s)
    assert (await pay.wallet(session))["topupRoomSantim"] == room
    assert await _notify(pay, order) == 200
    assert await pay.balance(user) == 5000


# ---------------------------------------------------------------- K5: a payment that can't be applied
@pytest.mark.parametrize("cause", ["amount", "trade"])
async def test_unapplied_payment_can_still_be_paid(pay: PayRig, cause: str) -> None:
    session, user, order = await _unapplied(pay, cause)
    before = await pay.balance(user)
    assert await _notify(pay, order, tradeNo="ITS-OWN") == 200
    assert (await pay.poll(session, order)).json()["status"] == "PAID"
    assert await pay.balance(user) == before + 5000


@pytest.mark.parametrize("cause", ["amount", "trade"])
@pytest.mark.parametrize(
    ("via", "ends"),
    [
        ("fresh failed", "FAILED"),
        ("fresh expired", "EXPIRED"),
        ("asked: pending", "EXPIRED"),
        ("asked: pending, other amount", "EXPIRED"),
        ("asked: no such order", "EXPIRED"),
        ("settlement, asked: pending", "EXPIRED"),
    ],
)
async def test_unapplied_payment_can_still_close(
    pay: PayRig, monkeypatch: pytest.MonkeyPatch, cause: str, via: str, ends: str
) -> None:
    """**This pins a known bug, B09i's P1:** money may have moved. B09i flips it, with the contract's text."""
    session, _, order = await _unapplied(pay, cause)
    if via.startswith("fresh"):
        assert await _notify(pay, order, status=ends) == 200
    else:
        await pay.age_order(order, 2 * DAY_S)
        if via.startswith("settlement"):
            _settlement_lists(pay, monkeypatch, order, 5000)
            await pay.settle()
        else:
            assert await _notify(pay, order, notifyTime=await _untimely(pay)) == 200
        amount = 7000 if via.endswith("other amount") else 5000
        _answers(pay, monkeypatch, None if via.endswith("no such order") else "PENDING", amount)
        assert await pay.reconcile() == 1
    assert (await pay.poll(session, order)).json()["status"] == ends


# ---------------------------------------------------------------- the imprecise five
async def test_own_bid_makes_room(pay: PayRig) -> None:
    pay.expect_violations = True  # the balance at the ceiling is set by hand
    api = pay.api
    drop, other = await live_drop(pay.engine), await live_drop(pay.engine)
    (bidder,) = await make_bidders(pay.engine, api.jwt_keys, api.settings, drop, 1)
    assert (await post_bid(api.client, bidder, drop, 1)).status_code == 201
    async with tx(pay.engine) as conn:
        await register(conn, other, bidder.user_id, 0, await db_now_ms(conn))
    await pay.as_superuser("UPDATE wallets SET balance_santim = 200000 WHERE user_id = :u", u=bidder.user_id)
    asked = await api.command(drop, "cancel", reason="the product failed its check", sub=ADMIN_A)
    approval = asked.json()["approvalId"]
    refused = await api.command(drop, "cancel", approval_id=approval, sub=ADMIN_B)
    assert (refused.status_code, refused.json()["code"]) == (409, "BALANCE_CAP")
    assert (await post_bid(api.client, bidder, other, 1)).status_code == 201
    assert (await api.command(drop, "cancel", approval_id=approval, sub=ADMIN_B)).status_code == 200


async def test_bid_in_the_cancelled_drop_makes_no_room(pay: PayRig) -> None:
    """Review R-1: the cancel refunds that bid too."""
    pay.expect_violations = True  # the balance at the ceiling is set by hand
    api = pay.api
    drop = await live_drop(pay.engine)
    first, second = await make_bidders(pay.engine, api.jwt_keys, api.settings, drop, 2)
    assert (await post_bid(api.client, first, drop, 1)).status_code == 201
    assert (await post_bid(api.client, second, drop, 1)).status_code == 201
    await pay.as_superuser("UPDATE wallets SET balance_santim = 200000 WHERE user_id = :u", u=first.user_id)
    asked = await api.command(drop, "cancel", reason="the product failed its check", sub=ADMIN_A)
    approval = asked.json()["approvalId"]
    refused = await api.command(drop, "cancel", approval_id=approval, sub=ADMIN_B)
    assert (refused.status_code, refused.json()["code"]) == (409, "BALANCE_CAP")
    assert (await post_bid(api.client, first, drop, 2)).status_code == 201
    again = await api.command(drop, "cancel", approval_id=approval, sub=ADMIN_B)
    assert (again.status_code, again.json()["code"]) == (409, "BALANCE_CAP")


async def test_oversized_stored_in_part(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> None:
    async with pay_rig(clean_db, telebirr_keys, redis_url, rate_limit_webhook_invalid_ip_count=1) as rig:
        assert (await rig.hook(b"x" * 20_000)).status_code == 400
        assert (await rig.hook(b"y" * 20_000)).status_code == 429
        (stored,) = await rig.rows("SELECT raw_bytes, body_size, body_sha256 FROM payment_events")
        assert (stored.raw_bytes, stored.body_size, stored.body_sha256) == (b"x" * 1024, None, None)


async def test_unverified_within_limit_has_size_and_hash(pay: PayRig) -> None:
    assert (await pay.hook(b"z" * 5000)).status_code == 400
    (stored,) = await pay.rows("SELECT raw_bytes, body_size, body_sha256 FROM payment_events")
    assert (stored.raw_bytes, stored.body_size) == (b"z" * 1024, 5000)
    assert stored.body_sha256 is not None


async def test_order_limit_429_binds_nothing(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> None:
    async with pay_rig(clean_db, telebirr_keys, redis_url, topup_new_orders_window_max=1) as rig:
        session, _ = await rig.user()
        first = await rig.order(session)
        key = uuid.uuid4()
        assert (await rig.topup(session, 1000, key)).status_code == 429
        await rig.age_order(first, 16 * 60)
        assert (await rig.topup(session, 2000, key)).status_code == 201  # another amount, the same key


@pytest.mark.parametrize(("state", "flagged"), [("PAID", True), ("FAILED", False), ("PENDING", False)])
async def test_used_trade_flagged_only_if_it_would_pay(pay: PayRig, state: str, flagged: bool) -> None:
    session, _ = await pay.user()
    first, second = await pay.order(session), await pay.order(session)
    assert await _notify(pay, first, tradeNo="TAKEN") == 200
    assert await _notify(pay, second, tradeNo="TAKEN", status=state) == 200
    assert ("PAYMENT_TRADE_NO_REUSED" in await pay.cases()) is flagged


async def test_trade_number_of_an_unpaid_order_is_free(pay: PayRig) -> None:
    """Review R-7: only a PAID order holds its trade number."""
    session, user = await pay.user()
    first, second = await pay.order(session), await pay.order(session)
    assert await _notify(pay, first, tradeNo="SHARED", status="FAILED") == 200
    assert await _notify(pay, second, tradeNo="SHARED") == 200
    assert await pay.balance(user) == 5000
    assert await pay.cases() == set()


# ---------------------------------------------------------------- N1, N3, N4
@pytest.mark.parametrize("says", ["PAID", "FAILED"])
async def test_refund_reported_first_waits_though_it_fits(pay: PayRig, says: str) -> None:
    """Review R-6: a refund notify holds the order whatever status it carries."""
    session, user = await pay.user()
    order = await pay.order(session)
    assert await _notify(pay, order, notifyType="REFUND", status=says) == 400
    assert await _notify(pay, order) == 200
    assert await pay.credit_waiting() == 0
    body = (await pay.poll(session, order)).json()
    assert (body["status"], body["notCreditedReason"]) == ("PAID", "BALANCE_CAP")
    assert await pay.balance(user) == 0


UNREADABLE: Final = {
    "not UTF-8": b'{"amountSantim": 5000\xff}',
    "latin-1": '{"amountSantim": 5000, "note": "caf\xe9"}'.encode("latin-1"),
    "integer over 4300 digits": b'{"amountSantim": ' + b"9" * 5000 + b"}",
}
OTHER_ENCODINGS: Final = {
    "UTF-16": '{"amountSantim": 5000}'.encode("utf-16"),
    "UTF-16 LE without a byte-order mark": '{"amountSantim": 5000}'.encode("utf-16-le"),
    "UTF-16 BE without a byte-order mark": '{"amountSantim": 5000}'.encode("utf-16-be"),
    "UTF-32": '{"amountSantim": 5000}'.encode("utf-32"),
    "UTF-32 LE without a byte-order mark": '{"amountSantim": 5000}'.encode("utf-32-le"),
    "UTF-32 BE without a byte-order mark": '{"amountSantim": 5000}'.encode("utf-32-be"),
    "UTF-8 with a byte-order mark": b'\xef\xbb\xbf{"amountSantim": 5000}',
}


async def _refused_before_the_session(pay: PayRig, body: bytes) -> None:
    session, _ = await pay.user()
    signed = {**pay.api.write_headers(session), "content-type": "application/json"}
    for headers in (signed, {"content-type": "application/json"}):
        resp = await pay.api.client.post("/v1/wallet/topups", content=body, headers=headers)
        assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION")
        assert [e["type"] for e in resp.json()["errors"]] == ["json_invalid"]
        assert resp.headers["content-type"] == "application/problem+json"
    assert (await pay.wallet(session))["topupRoomSantim"] == 100_000  # no order was made


@pytest.mark.parametrize("name", UNREADABLE)
async def test_unreadable_body_is_422(pay: PayRig, name: str) -> None:
    """Review R-11, decided in B09j (R15-A): malformed JSON's answer, before the session is checked. It was
    FastAPI's own 400."""
    await _refused_before_the_session(pay, UNREADABLE[name])


async def test_a_body_nested_too_deep_is_over_the_cap(pay: PayRig) -> None:
    """B28b (contract 0.13.42): JSON nested deeper than the reader takes (about 10,000 levels) is longer than
    the public cap (16 KiB holds 8,191 levels), so it now gets the cap's 413, still before the session, and
    no order made. The reader's own refusal is `tests/unit/test_json_body.py`'s (and the admin paths',
    `test_b09j_bodies.py`)."""
    body = b"[" * 100_000 + b"]" * 100_000
    session, _ = await pay.user()
    signed = {**pay.api.write_headers(session), "content-type": "application/json"}
    for headers in (signed, {"content-type": "application/json"}):
        resp = await pay.api.client.post("/v1/wallet/topups", content=body, headers=headers)
        assert (resp.status_code, resp.json()["code"]) == (413, "VALIDATION")
        assert resp.headers["content-type"] == "application/problem+json"
    assert (await pay.wallet(session))["topupRoomSantim"] == 100_000  # no order was made


@pytest.mark.parametrize("name", OTHER_ENCODINGS)
async def test_other_json_encodings_are_refused(pay: PayRig, name: str) -> None:
    """B09j R16-A: only UTF-8 without a byte-order mark is read. These were read, and made an order."""
    await _refused_before_the_session(pay, OTHER_ENCODINGS[name])


@pytest.mark.parametrize(
    ("body", "status"),
    [(b'{"amountSantim": ', 422), (b"hello", 422), (b"", 401), (b"[" * 2000 + b"]" * 2000, 401)],
    ids=["malformed", "not JSON", "empty", "2000 levels"],
)
async def test_what_is_checked_before_the_session(pay: PayRig, body: bytes, status: int) -> None:
    """Without a token: a body that isn't JSON is refused first, an empty or readable one after the
    session."""
    headers = {"content-type": "application/json"}
    resp = await pay.api.client.post("/v1/wallet/topups", content=body, headers=headers)
    assert resp.status_code == status


async def test_200_when_nothing_changes(pay: PayRig) -> None:
    session, _ = await pay.user()
    order = await pay.order(session)
    before = await pay.stored_order(order)
    assert await _notify(pay, order, status="PENDING") == 200
    assert await pay.stored_order(order) == before
    assert await pay.cases() == set()


async def test_502_can_follow_a_payment(pay: PayRig, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two requests with one key: the other one's sheet was paid while this one was at telebirr."""
    session, user = await pay.user()
    key = uuid.uuid4()
    adapter = pay.api.telebirr.adapter
    real = adapter.create_order
    calls: list[CreateOrderRequest] = []

    async def first_one_fails(request: CreateOrderRequest) -> OrderPayload:
        calls.append(request)
        if len(calls) > 1:
            return await real(request)
        won = await pay.topup(session, 5000, key)
        assert (await pay.pay(uuid.UUID(won.json()["id"]))).status_code == 200
        raise TelebirrUnavailable("down")

    monkeypatch.setattr(adapter, "create_order", first_one_fails)
    assert (await pay.topup(session, 5000, key)).status_code == 502
    assert await pay.balance(user) == 5000


async def test_503_after_20_minutes_holds_no_room(pay: PayRig) -> None:
    session, user = await pay.user()
    key = uuid.uuid4()
    created = await pay.topup(session, 5000, key)
    await pay.age_order(uuid.UUID(created.json()["id"]), 21 * 60)
    async with tx(pay.engine) as holder:
        await lock_key(holder, user, str(key))
        assert (await pay.topup(session, 5000, key)).status_code == 503
    assert (await pay.wallet(session))["topupRoomSantim"] == 100_000

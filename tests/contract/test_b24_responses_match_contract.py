"""B24: `GET /wallet/ledger`'s bodies match contract 0.13.12 strictly (B09's `strictly`: closed schemas, the
shared `check()` with its `*Santim` integer rule), with every ledger type on one page, each filter, and the
422s and 401 the operation declares (plan §2, criterion 9)."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import pytest

from app.core.money import Santim
from app.modules.wallet.interface import LedgerType, RefType, credit
from app.shared.db import db_now_ms, tx
from app.shared.ids import uuid7
from tests._bidders import live_drop, register
from tests._db import approved_adjustment
from tests._payments import PayRig
from tests.contract.test_b09_responses_match_contract import strictly

pytestmark = pytest.mark.slow
LEDGER = "/wallet/ledger"


async def _bid(pay: PayRig, session: dict[str, Any], drop: uuid.UUID, number: int) -> None:
    resp = await pay.api.client.post(
        f"/v1/drops/{drop}/bids",
        json={"expectedBidNumber": number, "useFreeToken": False},
        headers=pay.api.write_headers(session),
    )
    assert resp.status_code == 201, resp.text


async def _joined(
    pay: PayRig, session: dict[str, Any], user: uuid.UUID, bids: int, rival: tuple[dict[str, Any], uuid.UUID]
) -> uuid.UUID:
    """A live drop the user joins and bids on `bids` times, the rival bidding in between (ALREADY_LEADING)."""
    drop = await live_drop(pay.engine, entry_fee_santim=1000, deadline_in=timedelta(minutes=5))
    for who in (user, rival[1]):
        async with tx(pay.engine) as conn:
            await register(conn, drop, who, 1000, await db_now_ms(conn))
    for number in range(1, bids + 1):
        await _bid(pay, session, drop, number)
        if number < bids:
            await _bid(pay, rival[0], drop, number)
    return drop


async def test_b24_bodies_match_contract(pay: PayRig, contract: dict[str, Any]) -> None:
    c, seen = pay.api.client, set[str]()
    session, user = await pay.user()
    rival = await pay.user(1)
    await pay.fund(rival[1], 10_000)
    bearer = pay.api.bearer(session)
    await pay.credited(session, 10_000)  # TOPUP_CREDIT
    await pay.fund(user, 500)  # TEST_CREDIT
    async with tx(pay.engine) as conn:  # ADMIN_ADJUSTMENT
        approval = await approved_adjustment(conn, user, 300)
        await credit(conn, user, Santim(300), LedgerType.ADMIN_ADJUSTMENT, RefType.ADMIN, approval, "adj")
    cancelled = await _joined(pay, session, user, bids=2, rival=rival)  # ENTRY_FEE_DEBIT, BID_DEBIT
    await pay.api.two_admins(cancelled, "cancel", reason="the supplier could not deliver")  # both refunds
    disputed = await _joined(pay, session, user, bids=1, rival=rival)
    debit = await pay.one(
        "SELECT l.id, l.amount_santim FROM ledger_entries l JOIN bids b ON b.ledger_entry_id = l.id "
        "WHERE b.drop_id = :d AND b.user_id = :u",
        d=disputed,
        u=user,
    )
    assert debit is not None
    dispute = uuid7()
    async with tx(pay.engine) as conn:  # DISPUTE_REFUND
        await credit(
            conn,
            user,
            Santim(-int(debit.amount_santim)),
            LedgerType.DISPUTE_REFUND,
            RefType.DISPUTE,
            dispute,
            f"dispute:{dispute}",
            reverses=debit.id,
        )

    full = await c.get(f"/v1{LEDGER}", headers=bearer)
    strictly(contract, "GET", LEDGER, full, seen)
    items = full.json()["items"]
    assert {i["type"] for i in items} == {t.value for t in LedgerType}  # every type, on one page
    assert {i["group"] for i in items} == {"TOPUP", "ENTRY", "BID", "REFUND", "OTHER"}

    for group in ("TOPUP", "ENTRY", "BID", "REFUND", "OTHER"):
        resp = await c.get(f"/v1{LEDGER}", params={"group": group}, headers=bearer)
        strictly(contract, "GET", LEDGER, resp, seen)
        assert resp.json()["items"] and {i["group"] for i in resp.json()["items"]} == {group}
    code = (await pay.one("SELECT code FROM drops WHERE id = :d", d=cancelled)).code
    for params in (
        {"q": "drp-"},
        {"q": code},
        {"q": "DEMO", "group": "TOPUP"},
        {"q": "zzz"},
        {"q": "D", "cursor": "3"},
    ):
        strictly(contract, "GET", LEDGER, await c.get(f"/v1{LEDGER}", params=params, headers=bearer), seen)
    for bad in ({"group": "bid"}, {"q": "%"}, {"q": ""}, {"q": "a" * 33}):
        resp = await c.get(f"/v1{LEDGER}", params=bad, headers=bearer)
        assert resp.status_code == 422, resp.text
        strictly(contract, "GET", LEDGER, resp, seen)
    strictly(contract, "GET", LEDGER, await c.get(f"/v1{LEDGER}", params={"group": "BID"}), seen)

    assert {f"GET {LEDGER} {s}" for s in (200, 401, 422)} <= seen
    assert f"GET {LEDGER} 422 VALIDATION" in seen

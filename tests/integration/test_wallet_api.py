"""B09: `GET /wallet` and `GET /wallet/ledger` (F1; plan D21, D25)."""

from __future__ import annotations

import re
import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.core.money import Santim
from app.modules.wallet.interface import LedgerType, RefType, credit, refund_spend
from app.shared.db import db_now_ms, tx
from tests._bidders import grant_tokens, live_drop, register
from tests._payments import PayRig

pytestmark = pytest.mark.slow

MS_UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z")
ETHIOPIC = re.compile("[\\u1200-\\u137f]")


async def _ledger(pay: PayRig, session: dict[str, Any], cursor: str | None = None) -> dict[str, Any]:
    params = {} if cursor is None else {"cursor": cursor}
    resp = await pay.api.client.get("/v1/wallet/ledger", params=params, headers=pay.api.bearer(session))
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


async def _bid(pay: PayRig, session: dict[str, Any], drop: uuid.UUID, number: int = 1) -> None:
    resp = await pay.api.client.post(
        f"/v1/drops/{drop}/bids",
        json={"expectedBidNumber": number, "useFreeToken": False},
        headers=pay.api.write_headers(session),
    )
    assert resp.status_code == 201, resp.text


async def test_wallet_fields(pay: PayRig) -> None:
    session, user = await pay.user()
    assert await pay.wallet(session) == {
        "balanceSantim": 0,
        "balanceCapSantim": 100_000,
        "freeTokens": 0,
        "todaySpentSantim": 0,
        "dailyLimitSantim": 30_000,
        "refundableSantim": 0,
        "topupRoomSantim": 100_000,
    }
    await pay.credited(session, 10_000)
    await grant_tokens(pay.engine, user, 2)
    drop = await live_drop(pay.engine, entry_fee_santim=1000)
    async with tx(pay.engine) as conn:
        await register(conn, drop, user, 1000, await db_now_ms(conn))
    lower = await pay.api.client.put(
        "/v1/me/limits", json={"dailyLimitSantim": 20_000}, headers=pay.api.write_headers(session)
    )
    assert lower.status_code == 200
    assert await pay.wallet(session) == {
        "balanceSantim": 9000,
        "balanceCapSantim": 100_000,
        "freeTokens": 2,
        "todaySpentSantim": 1000,
        "dailyLimitSantim": 20_000,
        "refundableSantim": 9000,
        "topupRoomSantim": 91_000,
    }


async def test_refundable_is_min_balance_room(pay: PayRig) -> None:
    session, user = await pay.user()
    await pay.credited(session, 5000)
    await pay.fund(user, 4000)
    assert (await pay.wallet(session))["refundableSantim"] == 5000  # the room
    await pay.returned(session, 5000)
    assert (await pay.wallet(session))["refundableSantim"] == 0


async def test_refundable_is_accepted_exactly(pay: PayRig) -> None:
    session, user = await pay.user()
    await pay.credited(session, 5000, 7000)
    await pay.fund(user, 900)
    most = (await pay.wallet(session))["refundableSantim"]
    assert (await pay.give_back(session, most + 1)).status_code == 409
    assert (await pay.give_back(session, most)).status_code == 202


async def test_over_cap_balance_shown(pay: PayRig) -> None:
    """B03 K1: refunds can take a balance over the cap; the API shows it as it is."""
    session, user = await pay.user()
    await pay.fund(user, 100_000)
    drop = await live_drop(pay.engine, entry_fee_santim=1000)
    async with tx(pay.engine) as conn:
        now = await db_now_ms(conn)
        await register(conn, drop, user, 1000, now)
        await credit(conn, user, Santim(1000), LedgerType.TEST_CREDIT, RefType.TEST, uuid.uuid4(), "more")
        paid = (
            await conn.execute(
                text("SELECT id FROM ledger_entries WHERE user_id = :u AND type = 'ENTRY_FEE_DEBIT'"),
                {"u": user},
            )
        ).scalar_one()
        await refund_spend(
            conn,
            user,
            Santim(1000),
            LedgerType.ENTRY_FEE_REFUND,
            RefType.REGISTRATION,
            drop,
            f"refund:{paid}",
            reverses=paid,
            charged_at=now,
        )
    pay.expect_violations = True  # a refund with no cancelled drop: only the wallet view is under test
    wallet = await pay.wallet(session)
    assert (wallet["balanceSantim"], wallet["balanceCapSantim"]) == (101_000, 100_000)


@pytest.mark.parametrize("locale", ["am", "en", "om"])
async def test_ledger_labels(pay: PayRig, locale: str) -> None:
    session, user = await pay.user()
    changed = await pay.api.client.patch(
        "/v1/me/preferences", json={"locale": locale}, headers=pay.api.write_headers(session)
    )
    assert changed.status_code == 200
    await pay.credited(session, 10_000)
    drop = await live_drop(pay.engine, entry_fee_santim=1000, deadline_in=timedelta(minutes=5))
    async with tx(pay.engine) as conn:
        await register(conn, drop, user, 1000, await db_now_ms(conn))
    await _bid(pay, session, drop)
    await pay.returned(session, 5000)
    await pay.simulate("/simulate/refunds?mode=fail")
    await pay.send_refunds()

    items = (await _ledger(pay, session))["items"]

    assert [i["type"] for i in items] == [
        "RETURN_REVERSAL",
        "RETURN_TO_TELEBIRR_DEBIT",
        "BID_DEBIT",
        "ENTRY_FEE_DEBIT",
        "TOPUP_CREDIT",
    ]
    by_type = {i["type"]: i for i in items}
    for item in items:
        assert MS_UTC.fullmatch(item["createdAt"])
        words = item["label"].replace("Galaxy A17", "")
        assert bool(ETHIOPIC.search(words)) is (locale == "am")
    assert "#1" in by_type["BID_DEBIT"]["label"]
    assert "Galaxy A17" in by_type["BID_DEBIT"]["label"]
    assert "Galaxy A17" in by_type["ENTRY_FEE_DEBIT"]["label"]
    assert by_type["BID_DEBIT"]["dropId"] == str(drop)
    assert by_type["ENTRY_FEE_DEBIT"]["dropId"] == str(drop)
    for money_only in ("TOPUP_CREDIT", "RETURN_TO_TELEBIRR_DEBIT", "RETURN_REVERSAL"):
        assert by_type[money_only]["dropId"] is None
    if locale == "en":
        assert by_type["BID_DEBIT"]["label"] == "Bid #1 · Galaxy A17"
    assert by_type["RETURN_TO_TELEBIRR_DEBIT"]["amountSantim"] == -5000


async def test_ledger_pages_stable(pay: PayRig) -> None:
    session, user = await pay.user()
    for _ in range(120):
        await pay.fund(user, 100)
    first = await _ledger(pay, session)
    await pay.fund(user, 100)  # a new entry doesn't shift the pages
    second = await _ledger(pay, session, first["nextCursor"])
    third = await _ledger(pay, session, second["nextCursor"])
    pages = [first, second, third]
    assert [len(p["items"]) for p in pages] == [50, 50, 20]
    assert third["nextCursor"] is None
    balances = [i["balanceAfterSantim"] for p in pages for i in p["items"]]
    assert balances == list(range(12_000, 0, -100))


async def test_ledger_exact_page_has_no_next(pay: PayRig) -> None:
    session, user = await pay.user()
    for _ in range(50):
        await pay.fund(user, 100)
    page = await _ledger(pay, session)
    assert (len(page["items"]), page["nextCursor"]) == (50, None)


async def test_empty_ledger(pay: PayRig) -> None:
    session, _ = await pay.user()
    assert await _ledger(pay, session) == {"items": [], "nextCursor": None}


@pytest.mark.parametrize("cursor", ["0", "-1", "01", "abc", "1.5", "2147483648", "9" * 64, "9" * 65, "٣", ""])
async def test_bad_cursor_422(pay: PayRig, cursor: str) -> None:
    session, _ = await pay.user()
    resp = await pay.api.client.get(
        "/v1/wallet/ledger", params={"cursor": cursor}, headers=pay.api.bearer(session)
    )
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION")


async def test_only_own_entries(pay: PayRig) -> None:
    owner, _ = await pay.user()
    await pay.credited(owner, 5000)
    other, _ = await pay.user(1)
    assert (await _ledger(pay, other))["items"] == []
    assert (await _ledger(pay, other, "2147483647"))["items"] == []
    assert (await pay.wallet(other))["balanceSantim"] == 0


@pytest.mark.parametrize("path", ["/v1/wallet", "/v1/wallet/ledger"])
async def test_reads_need_a_session_not_consent(pay: PayRig, path: str) -> None:
    assert (await pay.api.client.get(path)).status_code == 401
    unconsented = await pay.api.login("251911000888")
    resp = await pay.api.client.get(path, headers=pay.api.bearer(unconsented))
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "no-store"

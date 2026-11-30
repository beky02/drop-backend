"""B23b: `GET /drops/{dropId}/me`'s `bids`, the caller's own bid receipts (contract 0.13.31, request 017).

Bids go through the real API (`POST /drops/{id}/bids`); bidders are made straight in the DB
(`tests/_bidders.py`). The rig turns the per-drop bid interval down to 1 ms (and the per-user cap up), as
`test_bids_api.py`'s does, so a test can bid twice in a row.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Any, Final

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.fees import DEFAULT_LADDER_SANTIM
from app.modules.invariants.interface import check_all
from app.shared.db import db_now_ms, snapshot, tx
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import Bidder, grant_tokens, live_drop, make_bidders, post_bid, register
from tests._claims import awarded_drop, superuser_sql
from tests._db import DbUrls, set_test_flags
from tests._keys import KeySet

pytestmark = pytest.mark.slow

LADDER: Final = DEFAULT_LADDER_SANTIM
ENTRY: Final = 1_000
FAST_LIMITS: Final[dict[str, Any]] = {"rate_limit_bid_interval_ms": 1, "rate_limit_bid_user_count": 10_000}
RECEIPT: Final = ("bidId", "seq", "bidNumber", "feeSantim", "paidWith", "acceptedAt")


@pytest.fixture
async def rig(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> AsyncIterator[ApiRig]:
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    api, lifespan = await start_api(app_engine, telebirr_keys, clean_db, redis_url, **FAST_LIMITS)
    try:
        yield api
    finally:
        await stop_api(api, lifespan)


async def _bidders(rig: ApiRig, drop: uuid.UUID | None, n: int, **kwargs: Any) -> list[Bidder]:
    return await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, n, **kwargs)


async def _mine(rig: ApiRig, who: Bidder, drop: uuid.UUID) -> dict[str, Any]:
    resp = await rig.client.get(f"/v1/drops/{drop}/me", headers={"Authorization": f"Bearer {who.token}"})
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


async def _bid(rig: ApiRig, who: Bidder, drop: uuid.UUID, n: int) -> dict[str, Any]:
    resp = await post_bid(rig.client, who, drop, n, use_free_token=None)
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _receipt(accepted: dict[str, Any]) -> dict[str, Any]:
    """What `MyBidReceipt` says about a bid: its `BidAccepted`'s six receipt fields, as they were."""
    return {name: accepted[name] for name in RECEIPT}


def _agrees(state: dict[str, Any]) -> None:
    """One snapshot: as many receipts as `bidsUsed`, and `spentSantim` = entry + the BALANCE fees. Santim are
    JSON integers (`200`, never `200.0`: `==` alone wouldn't tell them apart)."""
    bids = state["bids"]
    assert len(bids) == state["bidsUsed"], state
    assert all(type(r["feeSantim"]) is int and r["feeSantim"] > 0 for r in bids), state
    assert type(state["spentSantim"]) is int, state
    paid = sum(r["feeSantim"] for r in bids if r["paidWith"] == "BALANCE")
    assert state["spentSantim"] == state["entryPaidSantim"] + paid, state
    assert [r["seq"] for r in bids] == sorted(r["seq"] for r in bids), state  # oldest first
    assert [r["bidNumber"] for r in bids] == list(range(1, len(bids) + 1)), state


async def test_receipts_are_the_bids_201s_oldest_first(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine, entry_fee_santim=ENTRY)
    a, b = await _bidders(rig, drop, 2, entry_fee_santim=ENTRY)
    mine: list[dict[str, Any]] = []
    for n in (1, 2, 3):
        mine.append(await _bid(rig, a, drop, n))
        if n < 3:
            await _bid(rig, b, drop, n)
    state = await _mine(rig, a, drop)
    assert state["bids"] == [_receipt(x) for x in mine]  # the same values, in the order they were accepted
    assert [r["seq"] for r in state["bids"]] == [1, 3, 5]
    assert [r["feeSantim"] for r in state["bids"]] == [int(f) for f in LADDER[:3]]
    assert {r["paidWith"] for r in state["bids"]} == {"BALANCE"}
    assert all(r["acceptedAt"].endswith("Z") and len(r["acceptedAt"]) == 24 for r in state["bids"])
    assert (state["isRegistered"], state["bidsUsed"], state["isLeader"]) == (True, 3, True)
    _agrees(state)
    others = await _mine(rig, b, drop)
    assert [r["seq"] for r in others["bids"]] == [2, 4]
    _agrees(others)


async def test_empty_without_a_registration_or_a_bid(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    member, bidder = await _bidders(rig, drop, 2)
    (spectator,) = await _bidders(rig, None, 1)
    await _bid(rig, bidder, drop, 1)
    before_first = await _mine(rig, member, drop)
    assert (before_first["isRegistered"], before_first["bidsUsed"], before_first["bids"]) == (True, 0, [])
    stranger = await _mine(rig, spectator, drop)
    assert (stranger["isRegistered"], stranger["bidsUsed"], stranger["bids"]) == (False, 0, [])


async def test_only_my_bids_in_this_drop(rig: ApiRig) -> None:
    one, two = await live_drop(rig.engine), await live_drop(rig.engine)
    a, b = await _bidders(rig, one, 2)
    async with tx(rig.engine) as conn:
        await register(conn, two, a.user_id, 0, await db_now_ms(conn))
    a_one = [await _bid(rig, a, one, 1)]
    b_one = [await _bid(rig, b, one, 1)]
    a_two = [await _bid(rig, a, two, 1)]
    a_one.append(await _bid(rig, a, one, 2))
    assert (await _mine(rig, a, one))["bids"] == [_receipt(x) for x in a_one]
    assert (await _mine(rig, a, two))["bids"] == [_receipt(x) for x in a_two]
    assert (await _mine(rig, b, one))["bids"] == [_receipt(x) for x in b_one]
    assert (await _mine(rig, b, two))["bids"] == []  # not registered there: answered without a bids read


async def test_a_full_ladder_read_while_bidding_agrees_every_time(rig: ApiRig) -> None:
    """Ten bids each (the whole ladder: `maxItems` 10), with `/me` read over and over while they land: every
    answer is one snapshot (criterion 4), and the last one holds all ten receipts (criterion 5)."""
    drop = await live_drop(rig.engine, entry_fee_santim=ENTRY)
    a, b = await _bidders(rig, drop, 2, entry_fee_santim=ENTRY)
    done = asyncio.Event()
    seen: list[dict[str, Any]] = []

    async def read() -> None:
        while not done.is_set():
            seen.append(await _mine(rig, a, drop))

    async def bid() -> None:
        try:
            for n in range(1, len(LADDER) + 1):
                await _bid(rig, a, drop, n)
                await _bid(rig, b, drop, n)
        finally:
            done.set()

    await asyncio.gather(read(), bid())
    counts = [s["bidsUsed"] for s in seen]
    assert any(0 < n < len(LADDER) for n in counts), counts  # reads landed mid-ladder, between bids
    for state in seen:
        _agrees(state)
    last = await _mine(rig, a, drop)
    assert len(last["bids"]) == len(LADDER) == last["bidsUsed"] == last["maxBids"]
    assert [r["feeSantim"] for r in last["bids"]] == [int(f) for f in LADDER]
    assert last["nextBidNumber"] is None
    _agrees(last)
    async with snapshot(rig.engine) as conn:
        assert await check_all(conn) == []


async def test_receipts_stay_after_the_drop_ends(rig: ApiRig) -> None:
    won = await awarded_drop(rig, losers=1, entry_fee_santim=ENTRY)
    for who, leads in ((won.winner, True), (won.losers[0], False)):
        state = await _mine(rig, who, won.drop_id)
        assert (state["isRegistered"], state["isLeader"], len(state["bids"])) == (True, leads, 1)
        assert state["bids"][0]["bidNumber"] == 1
        _agrees(state)


async def test_a_refunded_registration_has_no_receipts(rig: ApiRig) -> None:
    """Plan D1 = A: a cancel refunds the registration, and `/me` answers as not registered, `bids` too. The
    wallet history keeps each receipt's debit (its `feeSantim`) and its refund (the same amount back) under
    the bid's reference, and the entry fee's both ways (ledger-money MINOR 1)."""
    drop = await live_drop(rig.engine, entry_fee_santim=ENTRY)
    a, b = await _bidders(rig, drop, 2, entry_fee_santim=ENTRY)
    for n in (1, 2):
        await _bid(rig, a, drop, n)
        await _bid(rig, b, drop, n)
    before = await _mine(rig, a, drop)
    assert len(before["bids"]) == 2
    _agrees(before)
    await rig.two_admins(drop, "cancel")
    state = await _mine(rig, a, drop)
    refunded = (state["isRegistered"], state["bidsUsed"], state["spentSantim"], state["bids"])
    assert refunded == (False, 0, 0, [])
    ledger = await rig.client.get("/v1/wallet/ledger", headers={"Authorization": f"Bearer {a.token}"})
    assert ledger.status_code == 200, ledger.text
    entries = [e for e in ledger.json()["items"] if e["dropId"] == str(drop)]
    amounts = {(e["type"], e["reference"].rsplit("-", 1)[-1]): e["amountSantim"] for e in entries}
    assert len(amounts) == len(entries) == 2 * len(before["bids"]) + 2, entries  # nothing else, no repeats
    for r in before["bids"]:
        tag = f"B{r['bidNumber']:02d}"  # each bid still quotable from the history, debit and refund alike
        debit, refund = amounts[("BID_DEBIT", tag)], amounts[("DROP_CANCEL_REFUND", tag)]
        assert (debit, refund) == (-r["feeSantim"], r["feeSantim"]), r
    assert (amounts[("ENTRY_FEE_DEBIT", "E")], amounts[("ENTRY_FEE_REFUND", "E")]) == (-ENTRY, ENTRY)
    async with snapshot(rig.engine) as conn:
        assert await check_all(conn) == []


async def test_an_old_token_bid_is_served_as_stored(rig: ApiRig, clean_db: DbUrls) -> None:
    """A FREE_TOKEN bid from before 0.13.2 (test data: written as the superuser past 0004's trigger, with the
    registration's count as the bid would have left it): served as stored, and it adds no money to
    `spentSantim` (B18a)."""
    drop = await live_drop(rig.engine)
    (a,) = await _bidders(rig, drop, 1)
    (token,) = await grant_tokens(rig.engine, a.user_id, 1)
    bid = uuid.uuid4()
    await superuser_sql(
        clean_db.admin,
        "WITH b AS (INSERT INTO bids (id, drop_id, seq, user_id, handle, bid_number, fee_santim, "
        "paid_with, free_token_id, accepted_at, deadline_after, prev_hash, hash) SELECT :b, d.id, 1, :u, "
        "'Hist_1', 1, 200, 'FREE_TOKEN', :t, d.started_at, d.deadline_at, :h, :h FROM drops d "
        "WHERE d.id = :d RETURNING 1) UPDATE registrations SET bids_used = 1 "
        "WHERE drop_id = :d AND user_id = :u AND EXISTS (SELECT 1 FROM b)",
        {"b": bid, "d": drop, "u": a.user_id, "t": token, "h": b"\x00" * 32},
    )
    state = await _mine(rig, a, drop)
    (receipt,) = state["bids"]
    assert (receipt["bidId"], receipt["seq"], receipt["bidNumber"]) == (str(bid), 1, 1)
    assert (receipt["feeSantim"], receipt["paidWith"]) == (200, "FREE_TOKEN")
    assert (state["bidsUsed"], state["spentSantim"]) == (1, 0)
    _agrees(state)

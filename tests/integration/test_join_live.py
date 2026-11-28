"""B20a: join while live through the real API (ADR-019 §1–2, O3, O31): a LIVE drop takes joins until its
deadline, JOIN_CLOSED otherwise with nothing written, the check order, `joinOpen`, `maxBids`, NO_BIDS_LEFT at
the ladder's length, and the `registered` event of a late join. The races are in
`tests/concurrency/test_join_live_races.py`.

Drops are made LIVE straight in the DB (`tests/_bidders.live_drop`); users with `make_bidders` (consented, a
session, a TEST_CREDIT balance). Deadlines are minutes away or in the past: nothing here races the clock.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
from jsonschema import Draft202012Validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.fees import DEFAULT_LADDER_SANTIM
from app.modules.invariants.interface import check_all
from app.shared.db import snapshot, tx
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import Bidder, live_drop, make_bidders, post_bid, snapshot_counts
from tests._db import DbUrls, set_test_flags
from tests._drops import move_status
from tests._keys import KeySet

pytestmark = pytest.mark.slow

FEE = 1000
SHORT_LADDER = (200, 300, 500)
FAST_LIMITS: dict[str, Any] = {"rate_limit_bid_interval_ms": 1, "rate_limit_bid_user_count": 10_000}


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


async def _users(rig: ApiRig, n: int, drop: uuid.UUID | None = None, **kwargs: Any) -> list[Bidder]:
    return await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, n, **kwargs)


async def _join(rig: ApiRig, user: Bidder, drop: uuid.UUID, key: uuid.UUID | None = None) -> httpx.Response:
    return await rig.client.post(f"/v1/drops/{drop}/registrations", headers=user.headers(key))


async def _outbox(rig: ApiRig, topic: str) -> list[dict[str, Any]]:
    async with snapshot(rig.engine) as conn:
        rows = await conn.execute(
            text("SELECT payload FROM outbox WHERE topic = :t ORDER BY id"), {"t": topic}
        )
        return [p if isinstance(p, dict) else json.loads(p) for (p,) in rows]


async def _drop_times(rig: ApiRig, drop: uuid.UUID) -> Any:
    async with snapshot(rig.engine) as conn:
        sql = "SELECT started_at, deadline_at, start_at FROM drops WHERE id = :d"
        return (await conn.execute(text(sql), {"d": drop})).one()


# ------------------------------------------------------------------ criterion 1: a live join
async def test_live_join_before_deadline_charges_once(rig: ApiRig, readonly_engine: AsyncEngine) -> None:
    drop = await live_drop(rig.engine, entry_fee_santim=FEE)
    (user,) = await _users(rig, 1, balance_santim=5000)
    key = uuid.uuid4()
    first = await _join(rig, user, drop, key)
    assert first.status_code == 201, first.text
    assert (first.json()["entryFeeSantim"], first.json()["balanceAfterSantim"]) == (FEE, 4000)
    again = await _join(rig, user, drop, key)  # the same key: the stored 201, charged once
    assert (again.status_code, again.json()) == (201, first.json())
    async with snapshot(rig.engine) as conn:
        debits = await conn.execute(
            text("SELECT count(*) FROM ledger_entries WHERE user_id = :u AND type = 'ENTRY_FEE_DEBIT'"),
            {"u": user.user_id},
        )
        assert debits.scalar_one() == 1
        registered_at = (
            await conn.execute(
                text("SELECT registered_at FROM registrations WHERE drop_id = :d AND user_id = :u"),
                {"d": drop, "u": user.user_id},
            )
        ).scalar_one()
    times = await _drop_times(rig, drop)
    assert times.started_at <= registered_at < times.deadline_at  # decided on the DB clock, before 0:00
    async with snapshot(readonly_engine) as conn:
        assert await check_all(conn) == []


async def test_live_join_writes_registered_with_the_drops_seq(rig: ApiRig, ws_schema: dict[str, Any]) -> None:
    """WS `registered` after a late join (0.13.13): the drop's bid sequence under the lock, and the count."""
    drop = await live_drop(rig.engine, entry_fee_santim=FEE)
    (bidder,) = await _users(rig, 1, drop, entry_fee_santim=FEE)
    assert (await post_bid(rig.client, bidder, drop, 1)).status_code == 201  # seq 1
    (late,) = await _users(rig, 1, balance_santim=5000, prefix="Late")
    assert (await _join(rig, late, drop)).status_code == 201
    events = [e for e in await _outbox(rig, f"drop.{drop}") if e["type"] == "registered"]
    assert events == [{"type": "registered", "dropId": str(drop), "seq": 1, "registeredCount": 2}]
    validator = Draft202012Validator(ws_schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
    message = {**events[0], "serverTime": "2026-12-01T17:00:12.345Z"}
    assert not list(validator.iter_errors(message)), message


# ------------------------------------------------------------------ criterion 3: closed, nothing written
async def _closed_drop(rig: ApiRig, case: str) -> uuid.UUID:
    if case == "not_open_yet":
        return await rig.scheduled_drop(entry_fee_santim=FEE, opens_before_start=timedelta(hours=1))
    if case == "past_deadline":  # LIVE, the closer not run yet
        return await live_drop(rig.engine, entry_fee_santim=FEE, deadline_in=timedelta(minutes=-1))
    drop = await live_drop(rig.engine, entry_fee_santim=FEE)
    async with tx(rig.engine) as conn:
        await move_status(conn, drop, case)
    return drop


@pytest.mark.parametrize(
    "case", ["not_open_yet", "past_deadline", "PAUSED", "AWARDED", "NO_WINNER", "CANCELLED"]
)
async def test_join_closed_cases_write_nothing(rig: ApiRig, case: str) -> None:
    drop = await _closed_drop(rig, case)
    (user,) = await _users(rig, 1, balance_santim=5000)
    before = await snapshot_counts(rig.engine)
    resp = await _join(rig, user, drop)
    assert (resp.status_code, resp.json()["code"]) == (409, "JOIN_CLOSED"), resp.text
    assert await snapshot_counts(rig.engine) == before


# ------------------------------------------------------------------ criterion 7: the check order
async def test_flag_off_comes_before_join_closed(rig: ApiRig, clean_db: DbUrls) -> None:
    """0.13.0's order: FLAG_OFF (a paid entry while paid bidding is off) before JOIN_CLOSED."""
    drop = await live_drop(rig.engine, entry_fee_santim=FEE, deadline_in=timedelta(minutes=-1))
    (user,) = await _users(rig, 1, balance_santim=5000)
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=False)
    resp = await _join(rig, user, drop)
    assert (resp.status_code, resp.json()["code"]) == (409, "FLAG_OFF"), resp.text


async def test_already_joined_answers_before_join_closed(rig: ApiRig, clean_db: DbUrls) -> None:
    """ALREADY_JOINED (200, nothing charged) before every 409, also once joining has closed and with the flag
    off; a refunded registration is JOIN_CLOSED (it never comes back)."""
    drop = await live_drop(rig.engine, entry_fee_santim=FEE, deadline_in=timedelta(minutes=-1))
    (member,) = await _users(rig, 1, drop, entry_fee_santim=FEE)
    free = await live_drop(rig.engine, entry_fee_santim=0)
    (refunded,) = await _users(rig, 1, free, prefix="Refunded")
    async with tx(rig.engine) as conn:  # a free registration needs no refund row to be REFUNDED (0003)
        await conn.execute(
            text("UPDATE registrations SET status = 'REFUNDED' WHERE drop_id = :d AND user_id = :u"),
            {"d": free, "u": refunded.user_id},
        )
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=False)
    before = await snapshot_counts(rig.engine, without=("idempotency",))
    resp = await _join(rig, member, drop)
    assert resp.status_code == 200, resp.text
    assert (resp.json()["entryFeeSantim"], resp.json()["balanceAfterSantim"]) == (FEE, 50_000 - FEE)
    assert await snapshot_counts(rig.engine, without=("idempotency",)) == before  # nothing charged
    resp = await _join(rig, refunded, free)  # an open drop, but this registration never comes back
    assert (resp.status_code, resp.json()["code"]) == (409, "JOIN_CLOSED"), resp.text


# ------------------------------------------------------------------ criterion 8: bidding after a late join
async def test_late_joiner_bids_from_the_first_fee(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine, entry_fee_santim=FEE)
    (late,) = await _users(rig, 1, balance_santim=50_000)
    assert (await _join(rig, late, drop)).status_code == 201
    bid = await post_bid(rig.client, late, drop, 1)
    assert bid.status_code == 201, bid.text
    assert (bid.json()["bidNumber"], bid.json()["feeSantim"]) == (1, DEFAULT_LADDER_SANTIM[0])
    (you,) = [e for e in await _outbox(rig, f"user.{late.user_id}") if e["type"] == "you"]
    assert (you["bidsUsed"], you["maxBids"], you["nextBidNumber"]) == (1, len(DEFAULT_LADDER_SANTIM), 2)


async def test_no_bids_left_at_a_short_ladders_length(rig: ApiRig) -> None:
    """NO_BIDS_LEFT once `bidsUsed` reaches the ladder's length, here 3 (not 10): two players take turns."""
    drop = await live_drop(rig.engine, entry_fee_santim=0, ladder=SHORT_LADDER)
    a, b = await _users(rig, 2, drop)
    for n in (1, 2, 3):
        for who in (a, b):
            resp = await post_bid(rig.client, who, drop, n)
            assert resp.status_code == 201, resp.text
    fourth = await post_bid(rig.client, a, drop, 4)  # b leads: a is not ALREADY_LEADING
    assert (fourth.status_code, fourth.json()["code"]) == (409, "NO_BIDS_LEFT"), fourth.text
    mine = await rig.client.get(f"/v1/drops/{drop}/me", headers=a.headers())
    assert mine.status_code == 200, mine.text
    assert (mine.json()["bidsUsed"], mine.json()["maxBids"], mine.json()["nextBidNumber"]) == (3, 3, None)


# ------------------------------------------------------------------ criteria 9, 10: joinOpen, maxBids
async def test_join_open_on_list_and_detail(rig: ApiRig) -> None:
    open_scheduled = await rig.scheduled_drop(entry_fee_santim=FEE)
    live = await live_drop(rig.engine, entry_fee_santim=FEE)
    past = await live_drop(rig.engine, entry_fee_santim=FEE, deadline_in=timedelta(minutes=-1))
    paused = await live_drop(rig.engine, entry_fee_santim=FEE)
    async with tx(rig.engine) as conn:
        await move_status(conn, paused, "PAUSED")
    expected = {open_scheduled: True, live: True, past: False, paused: False}
    for drop, is_open in expected.items():
        detail = await rig.client.get(f"/v1/drops/{drop}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["joinOpen"] is is_open, (drop, detail.json()["status"])
    listed = (await rig.client.get("/v1/drops", params={"status": "live"})).json()["items"]
    assert {uuid.UUID(i["id"]): i["joinOpen"] for i in listed} == {live: True, past: False, paused: False}
    upcoming = (await rig.client.get("/v1/drops", params={"status": "upcoming"})).json()["items"]
    assert [i["joinOpen"] for i in upcoming if uuid.UUID(i["id"]) == open_scheduled] == [True]


async def test_my_state_max_bids(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine, entry_fee_santim=0, ladder=SHORT_LADDER)
    (member,) = await _users(rig, 1, drop)
    (outsider,) = await _users(rig, 1, prefix="Out")
    for user, registered in ((member, True), (outsider, False)):
        mine = await rig.client.get(f"/v1/drops/{drop}/me", headers=user.headers())
        assert mine.status_code == 200, mine.text
        assert (mine.json()["isRegistered"], mine.json()["maxBids"]) == (registered, len(SHORT_LADDER))


# ------------------------------------------------------------------ exclusive refusals write nothing
async def _exclusive_drop(rig: ApiRig, kind: str) -> uuid.UUID:
    """A drop a join locks `FOR UPDATE` (B20a D1): LIVE, or SCHEDULED past `start_at` (no engine yet)."""
    if kind == "live":
        return await live_drop(rig.engine, entry_fee_santim=FEE)
    drop = await rig.scheduled_drop(entry_fee_santim=FEE)
    async with tx(rig.engine) as conn:
        await conn.execute(
            text(
                "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) "
                "- interval '1 minute', registration_opens_at = date_trunc('milliseconds', "
                "clock_timestamp()) - interval '1 day' WHERE id = :d"
            ),
            {"d": drop},
        )
    return drop


@pytest.mark.parametrize("kind", ["live", "past_start"])
@pytest.mark.parametrize("refusal", ["INSUFFICIENT_FUNDS", "LIMIT_REACHED_DAILY", "FLAG_OFF_IN_THE_DB"])
async def test_exclusive_join_refusals_write_nothing(
    rig: ApiRig, clean_db: DbUrls, monkeypatch: pytest.MonkeyPatch, kind: str, refusal: str
) -> None:
    """Ledger-money review MINOR 1: the join that holds the drop `FOR UPDATE` books its entry fee with no
    savepoint (a bid's options). Its refusals still leave nothing: no registration, ledger row, counters,
    outbox event or stored key, and the wallet unchanged."""
    from app.modules.registrations import service

    drop = await _exclusive_drop(rig, kind)
    (user,) = await _users(rig, 1, balance_santim=500 if refusal == "INSUFFICIENT_FUNDS" else 5000)
    if refusal == "LIMIT_REACHED_DAILY":
        lowered = await rig.client.put("/v1/me/limits", json={"dailyLimitSantim": 0}, headers=user.headers())
        assert lowered.status_code == 200, lowered.text
    if refusal == "FLAG_OFF_IN_THE_DB":  # the app's read says ON (stale), the ADR-009 trigger refuses

        async def stale(*_: object) -> bool:
            return True

        monkeypatch.setattr(service, "is_enabled", stale)
        await set_test_flags(clean_db, PAID_BIDDING_ENABLED=False)
    before = await snapshot_counts(rig.engine)
    async with snapshot(rig.engine) as conn:
        wallet_before = (
            await conn.execute(
                text("SELECT balance_santim, version FROM wallets WHERE user_id = :u"), {"u": user.user_id}
            )
        ).one()
    resp = await _join(rig, user, drop)
    expected = {"INSUFFICIENT_FUNDS": "INSUFFICIENT_FUNDS", "LIMIT_REACHED_DAILY": "LIMIT_REACHED_DAILY"}
    assert (resp.status_code, resp.json()["code"]) == (409, expected.get(refusal, "FLAG_OFF")), resp.text
    if refusal == "INSUFFICIENT_FUNDS":
        assert resp.json()["shortfallSantim"] == FEE - 500
    assert await snapshot_counts(rig.engine) == before
    async with snapshot(rig.engine) as conn:
        wallet_after = (
            await conn.execute(
                text("SELECT balance_santim, version FROM wallets WHERE user_id = :u"), {"u": user.user_id}
            )
        ).one()
    assert tuple(wallet_after) == tuple(wallet_before)
    regs = await rig.client.get(f"/v1/drops/{drop}/me", headers=user.headers())
    assert regs.json()["isRegistered"] is False


# ------------------------------------------------------------------ a cancel refunds a late joiner
async def test_cancel_refunds_a_late_joiner(rig: ApiRig, readonly_engine: AsyncEngine) -> None:
    """Ledger-money review MINOR 2: an entry fee charged while LIVE is refunded by a cancel like any other:
    the refund mirrors the debit, the day's and month's counters get the room back, the invariants hold."""
    from app.core.limits import addis_day_key, addis_month_key

    drop = await live_drop(rig.engine, entry_fee_santim=FEE)
    (late,) = await _users(rig, 1, balance_santim=5000, prefix="Late")
    joined = await _join(rig, late, drop)
    assert joined.status_code == 201, joined.text
    await rig.two_admins(drop, "cancel")
    async with snapshot(rig.engine) as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT type, amount_santim FROM ledger_entries WHERE user_id = :u "
                    "AND type IN ('ENTRY_FEE_DEBIT', 'ENTRY_FEE_REFUND') ORDER BY created_at"
                ),
                {"u": late.user_id},
            )
        ).all()
        registered_at, status = (
            await conn.execute(
                text("SELECT registered_at, status FROM registrations WHERE drop_id = :d AND user_id = :u"),
                {"d": drop, "u": late.user_id},
            )
        ).one()
        counter_rows = await conn.execute(
            text("SELECT period, spent_santim FROM spend_counters WHERE user_id = :u"), {"u": late.user_id}
        )
        counters: dict[str, int] = {str(k): int(v) for k, v in counter_rows.all()}
        balance = (
            await conn.execute(
                text("SELECT balance_santim FROM wallets WHERE user_id = :u"), {"u": late.user_id}
            )
        ).scalar_one()
    assert [(t, int(a)) for t, a in rows] == [("ENTRY_FEE_DEBIT", -FEE), ("ENTRY_FEE_REFUND", FEE)]
    assert status == "REFUNDED"
    assert counters == {
        addis_day_key(registered_at): 0,
        addis_month_key(registered_at): 0,
    }
    assert int(balance) == 5000
    async with snapshot(readonly_engine) as conn:
        assert await check_all(conn) == []

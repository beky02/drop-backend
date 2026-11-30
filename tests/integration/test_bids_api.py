"""`POST /drops/{dropId}/bids` through the real app (B06 criteria 3 and 4, and the spec scope).

The rig turns the per-drop bid interval down to 1 ms (and the per-user cap up), so a test can bid twice in a
row; `test_rate_limits.py` covers the real limits. Bidders are made straight in the DB (`tests/_bidders.py`).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import to_ms
from app.core.fees import DEFAULT_LADDER_SANTIM
from app.core.hashchain import h0, hn, iso_ms
from app.core.limits import DEFAULT_DAILY_LIMIT_SANTIM
from app.core.money import Santim
from app.modules.bids.service import BidCommand, place_bid
from app.modules.flags.interface import clear_cache as clear_flag_cache
from app.modules.invariants.interface import check_all
from app.modules.wallet.interface import LedgerType, RefType, credit
from app.shared.db import db_now_ms, snapshot, tx
from app.shared.idempotency import request_hash
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import (
    Bidder,
    grant_tokens,
    live_drop,
    make_bidders,
    post_bid,
    register,
    snapshot_counts,
)
from tests._db import DbUrls, set_test_flags
from tests._drops import insert_drop, insert_product, move_status
from tests._keys import KeySet

pytestmark = pytest.mark.slow

LADDER = DEFAULT_LADDER_SANTIM


def to_ms_iso(value: str) -> int:
    return to_ms(datetime.fromisoformat(value))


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


async def _bidders(rig: ApiRig, drop: uuid.UUID | None, n: int, **kwargs: Any) -> list[Bidder]:
    return await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, n, **kwargs)


def _params(sql: str, drop: uuid.UUID, params: dict[str, Any]) -> dict[str, Any]:
    return {"d": drop, **params} if ":d" in sql else params


async def _one(rig: ApiRig, drop: uuid.UUID, sql: str, **params: Any) -> Any:
    async with rig.engine.connect() as conn:
        return (await conn.execute(text(sql), _params(sql, drop, params))).one()


async def _wallet(rig: ApiRig, user: uuid.UUID) -> tuple[int, int]:
    async with rig.engine.connect() as conn:
        row = (
            await conn.execute(
                text("SELECT balance_santim, version FROM wallets WHERE user_id = :u"), {"u": user}
            )
        ).one()
    return int(row.balance_santim), int(row.version)


async def _outbox(rig: ApiRig, topic: str) -> list[dict[str, Any]]:
    async with rig.engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT payload FROM outbox WHERE topic = :t ORDER BY id"), {"t": topic}
        )
        return [r.payload if isinstance(r.payload, dict) else json.loads(r.payload) for r in rows]


async def _attempts(rig: ApiRig, user: uuid.UUID) -> list[Any]:
    async with rig.engine.connect() as conn:
        return list(
            await conn.execute(
                text(
                    "SELECT outcome, reason, bid_id, received_at, decided_at, expected_bid_number, "
                    "status_code, response_json, client_meta FROM bid_attempts WHERE user_id = :u "
                    "ORDER BY received_at"
                ),
                {"u": user},
            )
        )


def _problem(resp: Any, code: str) -> dict[str, Any]:
    assert resp.status_code == 409, resp.text
    assert resp.headers["content-type"].startswith("application/problem+json")
    body: dict[str, Any] = resp.json()
    assert body["code"] == code, body
    return body


async def _set_drop(rig: ApiRig, drop: uuid.UUID, sql: str, **params: Any) -> None:
    async with tx(rig.engine) as conn:
        await conn.execute(text(sql), _params(sql, drop, params))


# ------------------------------------------------------------------ an accepted bid
async def test_accepted_bid_writes_everything(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine, entry_fee_santim=1000)
    (alice,) = await _bidders(rig, drop, 1, entry_fee_santim=1000, balance_santim=20_000)
    before = await _wallet(rig, alice.user_id)
    resp = await post_bid(rig.client, alice, drop, 1)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["seq"] == 1 and body["bidNumber"] == 1 and body["feeSantim"] == LADDER[0]
    assert body["paidWith"] == "BALANCE" and body["balanceAfterSantim"] == before[0] - LADDER[0]
    assert set(body) == {
        "bidId",
        "seq",
        "bidNumber",
        "feeSantim",
        "paidWith",
        "acceptedAt",
        "deadlineAt",
        "balanceAfterSantim",
    }
    assert await _wallet(rig, alice.user_id) == (before[0] - LADDER[0], before[1] + 1)
    bid_id = uuid.UUID(body["bidId"])
    bid = await _one(rig, drop, "SELECT * FROM bids WHERE drop_id = :d")
    assert (bid.id, bid.seq, bid.user_id, bid.handle, bid.bid_number, bid.fee_santim, bid.paid_with) == (
        bid_id,
        1,
        alice.user_id,
        alice.handle,
        1,
        LADDER[0],
        "BALANCE",
    )
    assert iso_ms(bid.accepted_at) == body["acceptedAt"] and iso_ms(bid.deadline_after) == body["deadlineAt"]
    debit = await _one(rig, drop, "SELECT * FROM ledger_entries WHERE id = :l", l=bid.ledger_entry_id)
    assert (debit.type, debit.amount_santim, debit.ref_type, debit.ref_id) == (
        "BID_DEBIT",
        -LADDER[0],
        "BID",
        bid_id,
    )
    counters = await _one(
        rig,
        drop,
        "SELECT count(*) AS n, min(spent_santim) AS lo, max(spent_santim) AS hi FROM spend_counters "
        "WHERE user_id = :u",
        u=alice.user_id,
    )
    assert (counters.n, counters.lo, counters.hi) == (2, 1000 + LADDER[0], 1000 + LADDER[0])  # entry + bid
    reg = await _one(rig, drop, "SELECT bids_used, spent_santim FROM registrations WHERE drop_id = :d")
    assert (reg.bids_used, reg.spent_santim) == (1, LADDER[0])
    head = await _one(
        rig,
        drop,
        "SELECT last_seq, leader_user_id, deadline_at, last_bid_hash, version FROM drops WHERE id = :d",
    )
    assert (head.last_seq, head.leader_user_id) == (1, alice.user_id)
    assert iso_ms(head.deadline_at) == body["deadlineAt"] and bytes(head.last_bid_hash) == bytes(bid.hash)
    (attempt,) = await _attempts(rig, alice.user_id)
    assert (attempt.outcome, attempt.reason, attempt.bid_id, attempt.status_code) == (
        "ACCEPTED",
        None,
        bid_id,
        201,
    )
    assert attempt.response_json == body and attempt.client_meta == {"useFreeToken": False}
    assert attempt.received_at <= attempt.decided_at == bid.accepted_at
    (event,) = await _outbox(rig, f"drop.{drop}")
    assert event["type"] == "bid" and event["seq"] == 1 and event["leaderHandle"] == alice.handle
    async with snapshot(rig.engine) as conn:
        assert await check_all(conn) == []


async def test_deadline_reset_follows_the_phase(rig: ApiRig) -> None:
    """Phase 0 resets to 300 s; 21 min in (phase 1, 180 s) a bid never shortens a longer deadline."""
    drop = await live_drop(rig.engine, deadline_in=timedelta(seconds=10))
    a, b = await _bidders(rig, drop, 2)
    first = (await post_bid(rig.client, a, drop, 1)).json()
    reset = to_ms_iso(first["deadlineAt"]) - to_ms_iso(first["acceptedAt"])
    assert reset == 300_000  # warm-up: now + 5:00
    await _set_drop(
        rig, drop, "UPDATE drops SET started_at = started_at - interval '20 minutes' WHERE id = :d"
    )
    second = (await post_bid(rig.client, b, drop, 1)).json()
    # heating (3:00), but the deadline the first bid left (≈ 5:00 out) is later: kept, never shortened
    assert second["deadlineAt"] == first["deadlineAt"]
    events = await _outbox(rig, f"drop.{drop}")
    assert [(e["phaseIndex"], e["resetS"]) for e in events] == [(0, 300), (1, 180)]


async def test_deadline_not_capped_past_three_hours(rig: ApiRig) -> None:
    """B26a (ADR-020, O4): no safety stop. 10 s of live time before the old 3 h stop, the clock at 5 s: the
    final phase's full 30 s, past the old stop (before B26a it was cut to the stop)."""
    drop = await live_drop(rig.engine)
    await _set_drop(
        rig,
        drop,
        "UPDATE drops SET "
        "started_at = date_trunc('milliseconds', clock_timestamp()) - interval '179 min 50 s', "
        "deadline_at = date_trunc('milliseconds', clock_timestamp()) + interval '5 s' WHERE id = :d",
    )
    (a,) = await _bidders(rig, drop, 1)
    resp = await post_bid(rig.client, a, drop, 1)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    started = await _one(rig, drop, "SELECT started_at, deadline_at FROM drops WHERE id = :d")
    assert to_ms_iso(body["deadlineAt"]) - to_ms_iso(body["acceptedAt"]) == 30_000  # a full reset
    assert to_ms_iso(body["deadlineAt"]) > to_ms(started.started_at) + 10_800_000  # past the old stop
    assert to_ms_iso(body["deadlineAt"]) == to_ms(started.deadline_at)  # stored as sent


# ------------------------------------------------------------------ criteria 3 and 4
@pytest.mark.parametrize(("shown", "case"), [(1, "stale_lower"), (3, "ahead")])
async def test_expected_bid_number_mismatch_fee_changed_not_charged(
    rig: ApiRig, shown: int, case: str
) -> None:
    drop = await live_drop(rig.engine)
    a, b = await _bidders(rig, drop, 2)
    assert (await post_bid(rig.client, a, drop, 1)).status_code == 201
    assert (await post_bid(rig.client, b, drop, 1)).status_code == 201  # a is outbid: next bid is #2
    before = await snapshot_counts(rig.engine)
    key = uuid.uuid4()
    first = await post_bid(rig.client, a, drop, shown, key=key)
    body = _problem(first, "FEE_CHANGED")
    assert await snapshot_counts(rig.engine, without=("attempts",)) == {
        k: v for k, v in before.items() if k != "attempts"
    }
    *_, attempt = await _attempts(rig, a.user_id)
    assert (attempt.outcome, attempt.reason, attempt.bid_id, attempt.expected_bid_number) == (
        "REJECTED",
        "FEE_CHANGED",
        None,
        shown,
    )
    again = await post_bid(rig.client, a, drop, shown, key=key)  # the stored answer, not a fresh one
    assert again.status_code == 409 and again.json() == body
    assert (await post_bid(rig.client, a, drop, 2)).status_code == 201  # with the right number


async def test_leader_bidding_again_already_leading(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    a, b = await _bidders(rig, drop, 2)
    assert (await post_bid(rig.client, a, drop, 1)).status_code == 201
    before = await snapshot_counts(rig.engine, without=("attempts",))
    _problem(await post_bid(rig.client, a, drop, 2), "ALREADY_LEADING")
    assert await snapshot_counts(rig.engine, without=("attempts",)) == before
    assert (await post_bid(rig.client, b, drop, 1)).status_code == 201
    assert (await post_bid(rig.client, a, drop, 2)).status_code == 201


# ------------------------------------------------------------------ every reject code
@pytest.mark.parametrize("status", ["SCHEDULED", "PAUSED", "CLOSED", "AWARDED", "NO_WINNER", "CANCELLED"])
async def test_not_live(rig: ApiRig, status: str) -> None:
    if status == "SCHEDULED":  # a LIVE drop never goes back to SCHEDULED (B07 status guard): make one
        async with tx(rig.engine) as conn:
            drop, _ = await insert_drop(conn, await insert_product(conn), entry_fee_santim=0)
    else:
        drop = await live_drop(rig.engine)
    (a,) = await _bidders(rig, drop, 1)
    if status != "SCHEDULED":
        async with tx(rig.engine) as conn:
            await move_status(conn, drop, status)
    before = await snapshot_counts(rig.engine, without=("attempts",))
    _problem(await post_bid(rig.client, a, drop, 1), "NOT_LIVE")
    assert await snapshot_counts(rig.engine, without=("attempts",)) == before


async def test_closed_drop_rejected_without_the_lock(rig: ApiRig) -> None:
    """After one NOT_LIVE on a closed drop, this process answers without touching the drop row."""
    drop = await live_drop(rig.engine)
    a, b = await _bidders(rig, drop, 2)
    await _set_drop(rig, drop, "UPDATE drops SET status = 'CLOSED', closed_at = deadline_at WHERE id = :d")
    _problem(await post_bid(rig.client, a, drop, 1), "NOT_LIVE")
    async with rig.engine.connect() as holder:
        await holder.begin()
        await holder.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
        _problem(
            await post_bid(rig.client, b, drop, 1), "NOT_LIVE"
        )  # would wait 2 s, then 503, with the lock
        await holder.rollback()


async def test_too_late_late_by_ms(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine, deadline_in=timedelta(seconds=-2))
    (a,) = await _bidders(rig, drop, 1)
    before = await snapshot_counts(rig.engine, without=("attempts",))
    body = _problem(await post_bid(rig.client, a, drop, 1), "TOO_LATE")
    assert 2000 <= body["lateByMs"] < 10_000
    assert await snapshot_counts(rig.engine, without=("attempts",)) == before
    (attempt,) = await _attempts(rig, a.user_id)
    deadline = await _one(rig, drop, "SELECT deadline_at FROM drops WHERE id = :d")
    assert to_ms(attempt.decided_at) - to_ms(deadline.deadline_at) == body["lateByMs"]


async def test_not_registered_spectator(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    (spectator,) = await _bidders(rig, None, 1)
    before = await snapshot_counts(rig.engine, without=("attempts",))
    _problem(await post_bid(rig.client, spectator, drop, 1), "NOT_REGISTERED")
    assert await snapshot_counts(rig.engine, without=("attempts",)) == before


async def test_not_registered_refunded(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    (a,) = await _bidders(rig, drop, 1)
    await _set_drop(
        rig, drop, "UPDATE registrations SET status = 'REFUNDED' WHERE drop_id = :d"
    )  # unpaid row
    _problem(await post_bid(rig.client, a, drop, 1), "NOT_REGISTERED")


async def test_no_bids_left(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine, ladder=(200, 300, 500))
    a, b = await _bidders(rig, drop, 2)
    for n in (1, 2, 3):
        assert (await post_bid(rig.client, a, drop, n)).status_code == 201
        assert (await post_bid(rig.client, b, drop, n)).status_code == 201
    before = await snapshot_counts(rig.engine, without=("attempts",))
    _problem(await post_bid(rig.client, a, drop, 3), "NO_BIDS_LEFT")
    _problem(await post_bid(rig.client, a, drop, 1), "NO_BIDS_LEFT")
    assert await snapshot_counts(rig.engine, without=("attempts",)) == before


async def test_insufficient_funds_shortfall_not_charged(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    (a,) = await _bidders(rig, drop, 1, balance_santim=150)
    before = await snapshot_counts(rig.engine, without=("attempts",))
    body = _problem(await post_bid(rig.client, a, drop, 1), "INSUFFICIENT_FUNDS")
    assert body["shortfallSantim"] == LADDER[0] - 150
    assert await snapshot_counts(rig.engine, without=("attempts",)) == before


async def _spent_today(rig: ApiRig, user: uuid.UUID, amount: int, *, monthly: bool = False) -> None:
    from app.core.limits import addis_day_key, addis_month_key

    async with tx(rig.engine) as conn:
        now = await db_now_ms(conn)
        period = addis_month_key(now) if monthly else addis_day_key(now)
        await conn.execute(
            text("INSERT INTO spend_counters (user_id, period, spent_santim) VALUES (:u, :p, :s)"),
            {"u": user, "p": period, "s": amount},
        )


async def test_limit_reached_daily(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    (a,) = await _bidders(rig, drop, 1)
    await _spent_today(rig, a.user_id, DEFAULT_DAILY_LIMIT_SANTIM - LADDER[0] + 1)
    before = await snapshot_counts(rig.engine, without=("attempts",))
    _problem(await post_bid(rig.client, a, drop, 1), "LIMIT_REACHED_DAILY")
    assert await snapshot_counts(rig.engine, without=("attempts",)) == before


async def test_limit_reached_monthly(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    (a,) = await _bidders(rig, drop, 1)
    async with tx(rig.engine) as conn:
        await conn.execute(
            text("INSERT INTO user_limits (user_id, monthly_limit_santim) VALUES (:u, 1000)"),
            {"u": a.user_id},
        )
    await _spent_today(rig, a.user_id, 900, monthly=True)
    before = await snapshot_counts(rig.engine, without=("attempts",))
    _problem(await post_bid(rig.client, a, drop, 1), "LIMIT_REACHED_MONTHLY")
    assert await snapshot_counts(rig.engine, without=("attempts",)) == before


async def _restrict(rig: ApiRig, user: uuid.UUID, **cols: Any) -> None:
    async with tx(rig.engine) as conn:
        await conn.execute(
            text(
                "INSERT INTO user_limits (user_id, break_until, excluded_until) VALUES (:u, "
                "clock_timestamp() + :b, clock_timestamp() + :e)"
            ),
            {
                "u": user,
                "b": cols.get("break_for", timedelta(days=-1)),
                "e": cols.get("excluded_for", timedelta(days=-1)),
            },
        )


async def test_excluded_checked_before_on_break(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    (a,) = await _bidders(rig, drop, 1)
    await _restrict(rig, a.user_id, break_for=timedelta(days=7), excluded_for=timedelta(days=30))
    _problem(await post_bid(rig.client, a, drop, 1), "EXCLUDED")


async def test_on_break_has_break_until(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    (a,) = await _bidders(rig, drop, 1)
    await _restrict(rig, a.user_id, break_for=timedelta(days=7))
    body = _problem(await post_bid(rig.client, a, drop, 1), "ON_BREAK")
    me = await rig.client.get("/v1/me", headers={"Authorization": f"Bearer {a.token}"})
    assert body["breakUntil"] == me.json()["breakUntil"]


async def test_paid_bid_flag_off_409_precheck(rig: ApiRig, clean_db: DbUrls) -> None:
    drop = await live_drop(rig.engine)
    (a,) = await _bidders(rig, drop, 1)
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=False)
    clear_flag_cache()
    before = await snapshot_counts(rig.engine, without=("attempts",))
    _problem(await post_bid(rig.client, a, drop, 1), "FLAG_OFF")
    assert await snapshot_counts(rig.engine, without=("attempts",)) == before
    (attempt,) = await _attempts(rig, a.user_id)
    assert attempt.reason == "FLAG_OFF"


@pytest.mark.parametrize("use_free_token", [True, False, None])
async def test_paid_flag_off_refuses_every_bid(
    rig: ApiRig, clean_db: DbUrls, use_free_token: bool | None
) -> None:
    """B18a criterion 2: paid bidding OFF refuses every bid, whatever `useFreeToken` says, even for a user who
    holds a token row: FLAG_OFF, nothing written but the attempt (and never paid from a token)."""
    drop = await live_drop(rig.engine)
    (a,) = await _bidders(rig, drop, 1)
    await grant_tokens(rig.engine, a.user_id)
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=False)
    clear_flag_cache()
    before = await snapshot_counts(rig.engine, without=("attempts",))
    _problem(await post_bid(rig.client, a, drop, 1, use_free_token=use_free_token), "FLAG_OFF")
    assert await snapshot_counts(rig.engine, without=("attempts",)) == before
    (attempt,) = await _attempts(rig, a.user_id)
    assert attempt.reason == "FLAG_OFF"


async def test_flag_off_between_precheck_and_debit_db_refuses(rig: ApiRig, clean_db: DbUrls) -> None:
    """The 5 s cache says ON; the ADR-009 trigger refuses the BID_DEBIT → FLAG_OFF, nothing written."""
    drop = await live_drop(rig.engine)
    a, b = await _bidders(rig, drop, 2)
    assert (await post_bid(rig.client, a, drop, 1)).status_code == 201  # the cache now holds ON
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=False)
    before = await snapshot_counts(rig.engine, without=("attempts",))
    _problem(await post_bid(rig.client, b, drop, 1), "FLAG_OFF")
    assert await snapshot_counts(rig.engine, without=("attempts",)) == before
    *_, attempt = await _attempts(rig, b.user_id)
    assert attempt.reason == "FLAG_OFF"


async def test_unknown_or_draft_drop_404(rig: ApiRig) -> None:
    (a,) = await _bidders(rig, None, 1)
    resp = await post_bid(rig.client, a, uuid.uuid4(), 1)
    assert resp.status_code == 404 and resp.json()["code"] == "NOT_FOUND"
    async with tx(rig.engine) as conn:
        product = await insert_product(conn)
        draft, _ = await insert_drop(conn, product, status="DRAFT")
    assert (await post_bid(rig.client, a, draft, 1)).status_code == 404
    assert await _attempts(rig, a.user_id) == []  # never recorded (plan D2)


@pytest.mark.parametrize(
    "body",
    [  # B18a: `{"expectedBidNumber": 1}` alone is a valid body now (test_use_free_token_is_ignored[None])
        {"useFreeToken": False},
        {"expectedBidNumber": "1", "useFreeToken": False},
        {"expectedBidNumber": 1.0, "useFreeToken": False},
        {"expectedBidNumber": 1, "useFreeToken": 0},
        {"expectedBidNumber": 0, "useFreeToken": False},
        {"expectedBidNumber": 11, "useFreeToken": False},
        {"expectedBidNumber": 1, "useFreeToken": False, "feeSantim": 1},
        {"expected_bid_number": 1, "useFreeToken": False},
        {"expectedBidNumber": None, "useFreeToken": False},
    ],
)
async def test_body_not_exact_422(rig: ApiRig, body: dict[str, Any]) -> None:
    drop = await live_drop(rig.engine)
    (a,) = await _bidders(rig, drop, 1)
    resp = await rig.client.post(f"/v1/drops/{drop}/bids", json=body, headers=a.headers())
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION"
    assert await _attempts(rig, a.user_id) == []


async def test_bid_needs_an_idempotency_key(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    (a,) = await _bidders(rig, drop, 1)
    for headers in ({"Authorization": f"Bearer {a.token}"}, {**a.headers(), "Idempotency-Key": "nope"}):
        resp = await rig.client.post(
            f"/v1/drops/{drop}/bids", json={"expectedBidNumber": 1, "useFreeToken": False}, headers=headers
        )
        assert resp.status_code == 422


async def test_bid_before_consent_403(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    (a,) = await _bidders(rig, drop, 1)
    await _set_drop(rig, drop, "UPDATE users SET consent_version = NULL WHERE id = :u", u=a.user_id)
    resp = await post_bid(rig.client, a, drop, 1)
    assert resp.status_code == 403 and resp.json()["code"] == "CONSENT_REQUIRED"
    resp = await rig.client.post(
        f"/v1/drops/{drop}/bids", json={"expectedBidNumber": 1, "useFreeToken": False}
    )
    assert resp.status_code == 401


# ------------------------------------------------------------------ idempotency (plan D1)
async def test_same_key_replays_201_same_body(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    a, b = await _bidders(rig, drop, 2)
    key = uuid.uuid4()
    first = await post_bid(rig.client, a, drop, 1, key=key)
    assert (await post_bid(rig.client, b, drop, 1)).status_code == 201  # things move on
    again = await post_bid(rig.client, a, drop, 1, key=key)
    assert again.status_code == 201 and again.json() == first.json()
    assert again.headers["content-type"].startswith("application/json")
    assert (await _one(rig, drop, "SELECT count(*) AS n FROM bids WHERE user_id = :u", u=a.user_id)).n == 1
    assert (
        await _one(rig, drop, "SELECT count(*) AS n FROM bid_attempts WHERE user_id = :u", u=a.user_id)
    ).n == 1


async def test_same_key_replays_stored_409(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    (a,) = await _bidders(rig, drop, 1, balance_santim=100)
    key = uuid.uuid4()
    first = await post_bid(rig.client, a, drop, 1, key=key)
    _problem(first, "INSUFFICIENT_FUNDS")
    async with tx(rig.engine) as conn:  # a top-up arrives
        ref = uuid.uuid4()
        await credit(conn, a.user_id, Santim(10_000), LedgerType.TEST_CREDIT, RefType.TEST, ref, f"t:{ref}")
    again = await post_bid(rig.client, a, drop, 1, key=key)
    assert again.status_code == 409 and again.json() == first.json()  # the first decision is final
    assert (await post_bid(rig.client, a, drop, 1)).status_code == 201  # a new tap, a new key


async def test_same_key_different_body_422(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    (a,) = await _bidders(rig, drop, 1)
    key = uuid.uuid4()
    assert (await post_bid(rig.client, a, drop, 1, key=key)).status_code == 201
    resp = await post_bid(rig.client, a, drop, 2, key=key)
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION"


async def test_use_free_token_does_not_change_the_request(rig: ApiRig) -> None:
    """B18a: `useFreeToken` is ignored, so true, false and absent with one key are one request: a replay."""
    drop = await live_drop(rig.engine)
    (a,) = await _bidders(rig, drop, 1)
    key = uuid.uuid4()
    first = await post_bid(rig.client, a, drop, 1, key=key, use_free_token=None)
    assert first.status_code == 201, first.text
    for sent in (True, False):
        again = await post_bid(rig.client, a, drop, 1, key=key, use_free_token=sent)
        assert (again.status_code, again.json()) == (201, first.json())
    assert (await _one(rig, drop, "SELECT count(*) AS n FROM bids WHERE drop_id = :d")).n == 1


async def test_a_key_stored_before_0_13_2_with_true_still_replays(rig: ApiRig) -> None:
    """Rule 5 across the deploy (B18a reviews): before 0.13.2 an attempt with `useFreeToken: true` was hashed
    as sent. Its retry with the same key and body replays the stored answer, never a 422."""
    drop = await live_drop(rig.engine)
    (a,) = await _bidders(rig, drop, 1)
    key = str(uuid.uuid4())
    as_sent = request_hash("POST", f"/drops/{drop}/bids", {"expectedBidNumber": 1, "useFreeToken": True})
    old = BidCommand(
        user_id=a.user_id,
        drop_id=drop,
        key=key,
        expected_bid_number=1,
        use_free_token=True,
        request_hash=as_sent,  # what 0.13.1 stored
    )
    first = await place_bid(rig.engine, old, may_retry=None, ceiling=None)
    assert first.status_code == 201, first.body
    again = await post_bid(rig.client, a, drop, 1, key=key, use_free_token=True)
    assert (again.status_code, again.json()) == (201, first.body)
    assert (await post_bid(rig.client, a, drop, 1, key=key, use_free_token=False)).status_code == 422


async def test_same_key_other_drop_422(rig: ApiRig) -> None:
    drop, other = await live_drop(rig.engine), await live_drop(rig.engine)
    (a,) = await _bidders(rig, drop, 1)
    async with tx(rig.engine) as conn:
        await register(conn, other, a.user_id, 0, await db_now_ms(conn))
    key = uuid.uuid4()
    assert (await post_bid(rig.client, a, drop, 1, key=key)).status_code == 201
    resp = await post_bid(rig.client, a, other, 1, key=key)
    assert resp.status_code == 422
    assert (await _one(rig, other, "SELECT last_seq FROM drops WHERE id = :d")).last_seq == 0


async def test_rejection_recorded_with_reason_and_times(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    (a,) = await _bidders(rig, drop, 1)
    assert (await post_bid(rig.client, a, drop, 1)).status_code == 201
    resp = await post_bid(rig.client, a, drop, 2)
    body = _problem(resp, "ALREADY_LEADING")
    *_, attempt = await _attempts(rig, a.user_id)
    assert (attempt.outcome, attempt.reason, attempt.bid_id, attempt.status_code) == (
        "REJECTED",
        "ALREADY_LEADING",
        None,
        409,
    )
    assert attempt.response_json == body
    assert attempt.received_at <= attempt.decided_at


# ------------------------------------------------------------------ paid bids only (B18a)
@pytest.mark.parametrize("use_free_token", [True, False, None])
async def test_use_free_token_is_ignored(rig: ApiRig, use_free_token: bool | None) -> None:
    """B18a criterion 1: true, false or absent, a bid is a paid bid: one BID_DEBIT of the ladder fee,
    `paidWith: BALANCE`, the spend counters charged. A user holding unused token rows pays all the same, and
    the rows are untouched. The attempt records what the client sent (`client_meta`), nothing reads it."""
    drop = await live_drop(rig.engine, entry_fee_santim=1000)
    (a,) = await _bidders(rig, drop, 1, entry_fee_santim=1000)
    tokens = await grant_tokens(rig.engine, a.user_id, 2)
    wallet = await _wallet(rig, a.user_id)
    counters = await _one(
        rig, drop, "SELECT sum(spent_santim) AS s FROM spend_counters WHERE user_id = :u", u=a.user_id
    )
    resp = await post_bid(rig.client, a, drop, 1, use_free_token=use_free_token)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["paidWith"] == "BALANCE" and body["feeSantim"] == LADDER[0]
    assert body["balanceAfterSantim"] == wallet[0] - LADDER[0] == (await _wallet(rig, a.user_id))[0]
    after = await _one(
        rig, drop, "SELECT sum(spent_santim) AS s FROM spend_counters WHERE user_id = :u", u=a.user_id
    )
    assert after.s == counters.s + 2 * LADDER[0]  # today's and this month's counter
    bid = await _one(rig, drop, "SELECT * FROM bids WHERE drop_id = :d")
    assert bid.paid_with == "BALANCE" and bid.ledger_entry_id is not None and bid.free_token_id is None
    debit = await _one(
        rig, drop, "SELECT type, amount_santim FROM ledger_entries WHERE id = :l", l=bid.ledger_entry_id
    )
    assert (debit.type, debit.amount_santim) == ("BID_DEBIT", -LADDER[0])
    reg = await _one(rig, drop, "SELECT bids_used, spent_santim FROM registrations WHERE drop_id = :d")
    assert (reg.bids_used, reg.spent_santim) == (1, LADDER[0])
    untouched = await _one(
        rig,
        drop,
        "SELECT count(*) AS n FROM free_tokens WHERE id = ANY(:t) AND used_at IS NULL "
        "AND used_bid_id IS NULL",
        t=tokens,
    )
    assert untouched.n == 2
    (attempt,) = await _attempts(rig, a.user_id)
    assert attempt.client_meta == ({} if use_free_token is None else {"useFreeToken": use_free_token})
    async with snapshot(rig.engine) as conn:
        assert await check_all(conn) == []


async def test_flag_off_is_checked_before_the_status_cache(rig: ApiRig, clean_db: DbUrls) -> None:
    drop = await live_drop(rig.engine)
    (a,) = await _bidders(rig, drop, 1)
    await _set_drop(rig, drop, "UPDATE drops SET status = 'CLOSED', closed_at = deadline_at WHERE id = :d")
    _problem(await post_bid(rig.client, a, drop, 1), "NOT_LIVE")  # now cached as final
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=False)
    clear_flag_cache()
    _problem(await post_bid(rig.client, a, drop, 1), "FLAG_OFF")


# ------------------------------------------------------------------ hash chain, events
async def test_hash_chain_links_genesis_and_previous(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    a, b = await _bidders(rig, drop, 2)
    for bidder, n in ((a, 1), (b, 1), (a, 2)):
        assert (await post_bid(rig.client, bidder, drop, n)).status_code == 201
    async with rig.engine.connect() as conn:
        d = (await conn.execute(text("SELECT * FROM drops WHERE id = :d"), {"d": drop})).one()
        bids = list(
            await conn.execute(text("SELECT * FROM bids WHERE drop_id = :d ORDER BY seq"), {"d": drop})
        )
    from app.core.clock import Phase

    phases = tuple(Phase(int(p["from_s"]), int(p["reset_s"])) for p in d.phases)
    assert bytes(d.genesis_hash).hex() == h0(
        str(drop), iso_ms(d.start_at), tuple(d.fee_ladder_santim), phases
    )
    prev = bytes(d.genesis_hash).hex()
    for bid in bids:
        assert bytes(bid.prev_hash).hex() == prev
        expect = hn(prev, str(drop), bid.seq, bid.handle, bid.bid_number, iso_ms(bid.accepted_at))
        assert bytes(bid.hash).hex() == expect
        prev = expect
    assert bytes(d.last_bid_hash).hex() == prev


async def test_genesis_filled_on_first_bid_when_missing(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine, genesis=False)
    (a,) = await _bidders(rig, drop, 1)
    assert (await post_bid(rig.client, a, drop, 1)).status_code == 201
    d = await _one(rig, drop, "SELECT * FROM drops WHERE id = :d")
    bid = await _one(rig, drop, "SELECT prev_hash FROM bids WHERE drop_id = :d")
    from app.core.clock import Phase

    phases = tuple(Phase(int(p["from_s"]), int(p["reset_s"])) for p in d.phases)
    expect = h0(str(drop), iso_ms(d.start_at), tuple(d.fee_ladder_santim), phases)
    assert bytes(d.genesis_hash).hex() == expect == bytes(bid.prev_hash).hex()
    async with snapshot(rig.engine) as conn:
        assert await check_all(conn) == []


def _validator(ws_schema: dict[str, Any]) -> Draft202012Validator:
    return Draft202012Validator(ws_schema, format_checker=Draft202012Validator.FORMAT_CHECKER)


async def test_bid_event_payload_matches_ws_schema(rig: ApiRig, ws_schema: dict[str, Any]) -> None:
    drop = await live_drop(rig.engine)
    a, b = await _bidders(rig, drop, 2)
    await post_bid(rig.client, a, drop, 1)
    await post_bid(rig.client, b, drop, 1)
    validator = _validator(ws_schema)
    events = await _outbox(rig, f"drop.{drop}")
    assert [e["seq"] for e in events] == [1, 2]
    for event in events:
        message = {**event, "serverTime": "2026-12-01T17:00:12.345Z"}  # what B08 adds
        assert not list(validator.iter_errors(message)), message
        assert event["bidCount"] == event["seq"] == event["bid"]["seq"]
    assert events[1]["leaderHandle"] == b.handle and events[1]["bid"]["handle"] == b.handle


async def test_you_events_for_bidder_and_previous_leader(rig: ApiRig, ws_schema: dict[str, Any]) -> None:
    drop = await live_drop(rig.engine, entry_fee_santim=1000)
    a, b = await _bidders(rig, drop, 2, entry_fee_santim=1000, balance_santim=20_000)
    await post_bid(rig.client, a, drop, 1)
    await post_bid(rig.client, b, drop, 1)
    validator = _validator(ws_schema)
    a_events, b_events = await _outbox(rig, f"user.{a.user_id}"), await _outbox(rig, f"user.{b.user_id}")
    assert [(e["seq"], e["isLeader"]) for e in a_events] == [(1, True), (2, False)]  # bid, then outbid
    assert [(e["seq"], e["isLeader"]) for e in b_events] == [(2, True)]
    for event in (*a_events, *b_events):
        assert not list(validator.iter_errors({**event, "serverTime": "2026-12-01T17:00:12.345Z"})), event
    you = b_events[0]
    assert (you["bidsUsed"], you["spentSantim"], you["entryPaidSantim"]) == (1, 1000 + LADDER[0], 1000)
    outbid = a_events[1]  # B22g: `member_state`'s figures (the bidder's above are `bidder_you`'s)
    assert (outbid["bidsUsed"], outbid["spentSantim"], outbid["entryPaidSantim"]) == (
        1,
        1000 + LADDER[0],
        1000,
    )
    assert (you["nextBidNumber"], you["nextFeeSantim"]) == (2, LADDER[1])
    assert you["balanceSantim"] == 20_000 - 1000 - LADDER[0]
    assert (
        you["todaySpentSantim"] == 1000 + LADDER[0] and you["dailyLimitSantim"] == DEFAULT_DAILY_LIMIT_SANTIM
    )
    # private events never go to the public drop channel
    assert all(e["type"] == "bid" for e in await _outbox(rig, f"drop.{drop}"))


async def test_phone_mask_only_if_opted_in(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    (shy,) = await _bidders(rig, drop, 1, prefix="Shy")
    (open_,) = await _bidders(rig, drop, 1, prefix="Open", show_masked_phone=True)
    await post_bid(rig.client, shy, drop, 1)
    await post_bid(rig.client, open_, drop, 1)
    events = await _outbox(rig, f"drop.{drop}")
    assert events[0]["bid"]["phoneMask"] is None
    mask = events[1]["bid"]["phoneMask"]
    assert mask is not None and mask.startswith("+251 9•• ••• •") and len(mask) == len("+251 9•• ••• •42")
    async with rig.engine.connect() as conn:
        msisdn = (
            await conn.execute(text("SELECT msisdn FROM users WHERE id = :u"), {"u": open_.user_id})
        ).scalar_one()
    assert msisdn not in json.dumps(events) and msisdn[-2:] == mask[-2:]


async def test_fee_is_the_frozen_ladder_fee(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine, ladder=(100, 200, 300))
    a, b = await _bidders(rig, drop, 2)
    for n in (1, 2, 3):
        assert (await post_bid(rig.client, a, drop, n)).json()["feeSantim"] == (100, 200, 300)[n - 1]
        assert (await post_bid(rig.client, b, drop, n)).status_code == 201
    async with snapshot(rig.engine) as conn:
        assert await check_all(conn) == []

"""B07 criterion 4 and the cancel's money: a cancel refunds every entry fee and bid fee, and the invariants
hold (TDD §5.3, PRD §4.6; plan D4–D6, D14). B18a: every bid is paid (`useFreeToken` is ignored), and a cancel
gives no token back (paid bids only, O36).

Bidders are users made in the DB (with sessions and tokens); they join and bid through the real API, so every
debit is booked the way production books it. The cancel goes through the two-admin admin API.
"""

from __future__ import annotations

import json
import random
import time
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.limits import addis_day_key, addis_month_key
from app.modules.drops.interface import mark_cancelled
from app.modules.invariants.interface import check_all
from app.modules.lifecycle.interface import run_action
from app.shared.db import create_engine, db_now_ms, snapshot, tx
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import Bidder, grant_tokens, make_bidders, post_bid, snapshot_counts
from tests._db import ADMIN_A, ADMIN_B, DbUrls, set_test_flags
from tests._drops import insert_drop, insert_product
from tests._keys import KeySet

pytestmark = pytest.mark.slow

BUILD = Path(__file__).resolve().parents[2] / "build"
ENTRY = 1000
FUNDS = 50_000


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    engine = create_engine(clean_db.app, pool_size=20, max_overflow=0)
    api, lifespan = await start_api(
        engine,
        telebirr_keys,
        clean_db,
        redis_url,
        rate_limit_bid_interval_ms=1,
        rate_limit_bid_user_count=10_000,
        rate_limit_registrations_count=10_000,
    )
    try:
        yield api
    finally:
        await stop_api(api, lifespan)
        await engine.dispose()


async def _scheduled(engine: AsyncEngine, *, entry: int = ENTRY) -> uuid.UUID:
    async with tx(engine) as conn:
        drop, _ = await insert_drop(
            conn, await insert_product(conn), entry_fee_santim=entry, min_registrations=1
        )
    return drop


async def _join(rig: ApiRig, bidder: Bidder, drop: uuid.UUID) -> None:
    resp = await rig.client.post(f"/v1/drops/{drop}/registrations", headers=bidder.headers())
    assert resp.status_code == 201, resp.text


async def _start_now(rig: ApiRig, drop: uuid.UUID) -> None:
    """Joins are done: move the start to now and let the engine's start run (LIVE, genesis; no gate since
    B25a)."""
    async with tx(rig.engine) as conn:
        await conn.execute(
            text(
                "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) - interval '1 ms' "
                "WHERE id = :d"
            ),
            {"d": drop},
        )
    outcome = await run_action(rig.engine, "start", drop)
    assert outcome.detail == "STARTED", outcome


async def _scalar(engine: AsyncEngine, sql: str, **params: Any) -> Any:
    async with engine.connect() as conn:
        return (await conn.execute(text(sql), params)).scalar_one()


async def _balances(engine: AsyncEngine, users: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT user_id, balance_santim FROM wallets WHERE user_id = ANY(:u)"), {"u": users}
        )
        return {r.user_id: int(r.balance_santim) for r in rows}


async def _fees_collected(rig: ApiRig, drop: uuid.UUID) -> int:
    rows = (await rig.client.get("/v1/admin/drops", headers=rig.admin_headers("FINANCE"))).json()
    return int(next(r for r in rows if r["id"] == str(drop))["feesCollectedSantim"])


_DEBITS = (
    "SELECT coalesce(sum(-amount_santim), 0) FROM ledger_entries WHERE "
    "(type = 'ENTRY_FEE_DEBIT' AND ref_id = :d) OR "
    "(type = 'BID_DEBIT' AND ref_id IN (SELECT id FROM bids WHERE drop_id = :d))"
)
_REFUNDS = (
    "SELECT coalesce(sum(amount_santim), 0) FROM ledger_entries WHERE "
    "(type = 'ENTRY_FEE_REFUND' AND ref_id = :d) OR "
    "(type = 'DROP_CANCEL_REFUND' AND ref_id IN (SELECT id FROM bids WHERE drop_id = :d))"
)


async def _bid_round(
    rig: ApiRig, drop: uuid.UUID, bidders: list[Bidder], n: int, seed: int
) -> dict[str, int]:
    """`n` bids from random bidders (never the leader), about 20 % sending `useFreeToken: true` (ignored)."""
    rng = random.Random(seed)  # noqa: S311 - test data, not security
    used = dict.fromkeys((b.user_id for b in bidders), 0)
    leader: uuid.UUID | None = None
    counts = {"BALANCE": 0, "FREE_TOKEN": 0}
    while sum(counts.values()) < n:
        b = rng.choice([x for x in bidders if x.user_id != leader and used[x.user_id] < 10])
        resp = await post_bid(rig.client, b, drop, used[b.user_id] + 1, use_free_token=rng.random() < 0.2)
        assert resp.status_code == 201, resp.text
        used[b.user_id] += 1
        leader = b.user_id
        counts[resp.json()["paidWith"]] += 1
    return counts


# ------------------------------------------------------------------ criterion 4
async def test_cancel_live_drop_50_bidders_refunds_everything(rig: ApiRig) -> None:
    drop = await _scheduled(rig.engine)
    bidders = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 50, balance_santim=FUNDS)
    users = [b.user_id for b in bidders]
    for b in bidders[:15]:  # a few hold token rows from before B18a: never spent, never given back
        await grant_tokens(rig.engine, b.user_id, 2)
    for b in bidders:
        await _join(rig, b, drop)
    await _start_now(rig, drop)
    paid = await _bid_round(rig, drop, bidders, 150, seed=4)
    assert paid == {"BALANCE": 150, "FREE_TOKEN": 0}  # B18a: every bid is paid
    collected = await _fees_collected(rig, drop)
    debits = await _scalar(rig.engine, _DEBITS, d=drop)
    assert collected == debits > 50 * ENTRY  # entries + every bid fee
    tokens_before = await _scalar(
        rig.engine, "SELECT count(*) FROM free_tokens WHERE user_id = ANY(:u) AND used_at IS NULL", u=users
    )
    assert tokens_before == 30

    asked = await rig.command(drop, "cancel", reason="the supplier could not deliver", sub=ADMIN_A)
    assert asked.status_code == 202, asked.text
    key = uuid.uuid4()
    started = time.perf_counter()
    done = await rig.command(
        drop,
        "cancel",
        reason="confirmed, cancel it",
        approval_id=asked.json()["approvalId"],
        sub=ADMIN_B,
        key=key,
    )
    elapsed_ms = (time.perf_counter() - started) * 1000
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "CANCELLED" and done.json()["feesCollectedSantim"] == 0

    refunds = await _scalar(rig.engine, _REFUNDS, d=drop)
    assert refunds == debits == collected  # the criterion: refunds sum = fees collected
    unmirrored = await _scalar(
        rig.engine,
        "SELECT count(*) FROM ledger_entries r JOIN ledger_entries o ON o.id = r.reverses_entry_id "
        "WHERE r.type IN ('ENTRY_FEE_REFUND', 'DROP_CANCEL_REFUND') AND r.user_id = ANY(:u) "
        "AND (o.user_id <> r.user_id OR o.amount_santim <> -r.amount_santim)",
        u=users,
    )
    unrefunded = await _scalar(
        rig.engine,
        "SELECT count(*) FROM ledger_entries o LEFT JOIN ledger_entries r ON r.reverses_entry_id = o.id "
        "WHERE o.user_id = ANY(:u) AND o.type IN ('ENTRY_FEE_DEBIT', 'BID_DEBIT') AND r.id IS NULL",
        u=users,
    )
    assert (unmirrored, unrefunded) == (0, 0)  # every refund names its debit, every debit has its refund
    assert await _balances(rig.engine, users) == dict.fromkeys(users, FUNDS)  # back to before joining
    spent = await _scalar(
        rig.engine,
        "SELECT coalesce(sum(spent_santim), 0) FROM spend_counters WHERE user_id = ANY(:u)",
        u=users,
    )
    assert spent == 0  # plan D4: the limit room is back
    tokens_after = await _scalar(
        rig.engine, "SELECT count(*) FROM free_tokens WHERE user_id = ANY(:u) AND used_at IS NULL", u=users
    )
    restored = await _scalar(rig.engine, "SELECT count(*) FROM free_tokens WHERE restores_bid_id IS NOT NULL")
    assert (tokens_after, restored) == (tokens_before, 0)  # B18a: none used, none given back
    async with rig.engine.connect() as conn:
        regs = {
            (r.status, int(r.bids_used) > 0 or r.spent_santim == 0)
            for r in await conn.execute(
                text("SELECT status, bids_used, spent_santim FROM registrations WHERE drop_id = :d"),
                {"d": drop},
            )
        }
        events = [
            r.payload if isinstance(r.payload, dict) else json.loads(r.payload)
            for r in await conn.execute(
                text("SELECT payload FROM outbox WHERE topic = :t ORDER BY id"), {"t": f"drop.{drop}"}
            )
        ]
        audit = (
            await conn.execute(
                text(
                    "SELECT actor_id, data FROM audit_log WHERE entity_id = :d AND action = 'drop.cancelled'"
                ),
                {"d": drop},
            )
        ).one()
    assert regs == {("REFUNDED", True)}  # bids_used / spent_santim never go down (0003)
    assert events[-1] == {
        "type": "cancelled",
        "dropId": str(drop),
        "seq": 150,
        "reason": "the supplier could not deliver",
    }
    assert audit.actor_id == ADMIN_B and audit.data["requestedBy"] == str(ADMIN_A)
    assert audit.data["refunds"] == 50 + paid["BALANCE"] and audit.data["refundedSantim"] == refunds
    assert "tokensRestored" not in audit.data and audit.data["tokenBidsSkipped"] == 0  # B18a: no token back
    async with snapshot(rig.engine) as conn:
        assert await check_all(conn) == []

    # afterwards: no bid gets in, and the approver's retry replays without booking anything
    before = await snapshot_counts(rig.engine, without=("attempts",))
    late = await post_bid(rig.client, bidders[0], drop, 1)
    assert (late.status_code, late.json()["code"]) == (409, "NOT_LIVE")
    again = await rig.command(
        drop,
        "cancel",
        reason="confirmed, cancel it",
        approval_id=asked.json()["approvalId"],
        sub=ADMIN_B,
        key=key,
    )
    assert (again.status_code, again.json()) == (200, done.json())
    assert await snapshot_counts(rig.engine, without=("attempts",)) == before
    # the last bidder's own view: refunded, so not registered, and nobody leads a cancelled drop (0.5.0)
    async with rig.engine.connect() as conn:
        last = (
            await conn.execute(text("SELECT leader_user_id FROM drops WHERE id = :d"), {"d": drop})
        ).scalar_one()
    (last_bidder,) = [b for b in bidders if b.user_id == last]
    mine = (await rig.client.get(f"/v1/drops/{drop}/me", headers=last_bidder.headers())).json()
    assert (mine["isRegistered"], mine["isLeader"]) == (False, False)
    BUILD.mkdir(exist_ok=True)
    (BUILD / "cancel_50.json").write_text(
        json.dumps(
            {
                "bidders": 50,
                "bids": 150,
                "refunds": audit.data["refunds"],
                "approve_request_ms": round(elapsed_ms, 1),
            }
        ),
        encoding="utf-8",
    )


# ------------------------------------------------------------------ other cancels
async def test_cancel_scheduled_refunds_entry_fees(rig: ApiRig) -> None:
    drop = await _scheduled(rig.engine)
    bidders = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 3, balance_santim=FUNDS)
    for b in bidders:
        await _join(rig, b, drop)
    row = await rig.two_admins(drop, "cancel", reason="moved to another date")
    assert row["status"] == "CANCELLED"
    assert await _scalar(rig.engine, _REFUNDS, d=drop) == 3 * ENTRY
    assert await _balances(rig.engine, [b.user_id for b in bidders]) == dict.fromkeys(
        [b.user_id for b in bidders], FUNDS
    )
    resp = await rig.client.post(f"/v1/drops/{drop}/registrations", headers=bidders[0].headers())
    assert (resp.status_code, resp.json()["code"]) == (409, "JOIN_CLOSED")
    async with snapshot(rig.engine) as conn:
        assert await check_all(conn) == []


async def test_cancel_paused_drop(rig: ApiRig) -> None:
    drop = await _scheduled(rig.engine)
    bidders = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 2, balance_santim=FUNDS)
    for b in bidders:
        await _join(rig, b, drop)
    await _start_now(rig, drop)
    await _bid_round(rig, drop, bidders, 4, seed=1)
    await rig.two_admins(drop, "pause")
    row = await rig.two_admins(drop, "cancel", requester=ADMIN_B, approver=ADMIN_A)
    assert row["status"] == "CANCELLED"
    assert await _scalar(rig.engine, _REFUNDS, d=drop) == await _scalar(rig.engine, _DEBITS, d=drop)
    async with snapshot(rig.engine) as conn:
        assert await check_all(conn) == []


async def _history_token_bid(admin_url: str, drop: uuid.UUID, user: uuid.UUID, token: uuid.UUID) -> uuid.UUID:
    """A FREE_TOKEN bid as data from before B18a holds it: written as the superuser in replica mode, past
    0004's trigger (no flag lets one in any more), with its token marked used."""
    bid = uuid.uuid4()
    engine = create_async_engine(admin_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            await conn.execute(
                text(
                    "INSERT INTO bids (id, drop_id, seq, user_id, handle, bid_number, fee_santim, paid_with, "
                    "free_token_id, accepted_at, deadline_after, prev_hash, hash) SELECT :b, d.id, 1, :u, "
                    "'Hist_1', 1, 200, 'FREE_TOKEN', :t, d.started_at, d.deadline_at, :h, :h "
                    "FROM drops d WHERE d.id = :d"
                ),
                {"b": bid, "d": drop, "u": user, "t": token, "h": b"\x00" * 32},
            )
            await conn.execute(
                text(
                    "UPDATE free_tokens SET used_bid_id = :b, used_at = (SELECT accepted_at FROM bids "
                    "WHERE id = :b) WHERE id = :t"
                ),
                {"b": bid, "t": token},
            )
    finally:
        await engine.dispose()
    return bid


async def test_cancel_gives_no_token_back_for_a_token_bid_of_history(rig: ApiRig, clean_db: DbUrls) -> None:
    """B18a (D4 = A): a FREE_TOKEN bid from before 0.13.2 moved no money. The cancel refunds the entry fee,
    skips that bid and gives no token back, and the cancel invariant owes it none."""
    drop = await _scheduled(rig.engine)
    (a,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1, balance_santim=FUNDS)
    (token,) = await grant_tokens(rig.engine, a.user_id, 1)
    await _join(rig, a, drop)
    await _start_now(rig, drop)
    await _history_token_bid(clean_db.admin, drop, a.user_id, token)
    before = await _scalar(rig.engine, "SELECT count(*) FROM free_tokens")
    await rig.two_admins(drop, "cancel")
    assert await _balances(rig.engine, [a.user_id]) == {a.user_id: FUNDS}  # the entry fee came back
    assert await _scalar(rig.engine, "SELECT count(*) FROM free_tokens") == before  # no token given back
    async with snapshot(rig.engine) as conn:
        kinds = {v.kind for v in await check_all(conn)}
    assert not kinds & {"cancel_refund_missing", "restored_token_link", "free_token_link"}
    skipped = await _scalar(
        rig.engine,
        "SELECT data->>'tokenBidsSkipped' FROM audit_log WHERE entity_id = :d AND action = 'drop.cancelled'",
        d=drop,
    )
    assert skipped == "1"  # the audit row says why that bid has no refund
    report = await rig.client.get(f"/v1/admin/reports/drops/{drop}", headers=rig.admin_headers("FINANCE"))
    assert report.status_code == 200, report.text
    numbers = report.json()
    assert (numbers["bids"], numbers["balanceBids"], numbers["tokenBids"]) == (1, 0, 0)  # B18a: always 0
    assert numbers["tokenFaceValueSantim"] == 0


async def test_refund_gives_limit_room_back(rig: ApiRig) -> None:
    """Plan D4: a cancelled drop's fees stop counting toward today's limit."""
    drop, other = await _scheduled(rig.engine), await _scheduled(rig.engine)
    (a,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1, balance_santim=FUNDS)
    lowered = await rig.client.put("/v1/me/limits", json={"dailyLimitSantim": ENTRY}, headers=a.headers())
    assert lowered.status_code == 200, lowered.text
    await _join(rig, a, drop)  # today's spend = the daily limit
    refused = await rig.client.post(f"/v1/drops/{other}/registrations", headers=a.headers())
    assert (refused.status_code, refused.json()["code"]) == (409, "LIMIT_REACHED_DAILY")
    await rig.two_admins(drop, "cancel")
    me = (await rig.client.get("/v1/me", headers={"Authorization": f"Bearer {a.token}"})).json()
    assert me["limits"]["todaySpentSantim"] == 0
    await _join(rig, a, other)  # room again


async def test_refund_comes_off_the_day_the_fee_was_charged(rig: ApiRig, clean_db: DbUrls) -> None:
    """Money review: the room comes back on the Addis day and month of the charge (`registered_at`), not
    today's. A fee charged yesterday must not come off today's counter: that would be a daily-limit bypass."""
    drop = await _scheduled(rig.engine)
    (a,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1, balance_santim=FUNDS)
    await _join(rig, a, drop)
    # the join was "yesterday": its time and its counter rows move back a day (superuser, guards off), and
    # today the user spent 700 on something else
    superuser = create_async_engine(clean_db.admin)
    async with superuser.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        charged_at = (
            await conn.execute(
                text(
                    "UPDATE registrations SET registered_at = registered_at - interval '1 day' "
                    "WHERE drop_id = :d AND user_id = :u RETURNING registered_at"
                ),
                {"d": drop, "u": a.user_id},
            )
        ).scalar_one()
        today = charged_at + timedelta(days=1)
        for key_of in (addis_day_key, addis_month_key):
            if key_of(today) != key_of(charged_at):
                await conn.execute(
                    text("UPDATE spend_counters SET period = :p WHERE user_id = :u AND period = :c"),
                    {"p": key_of(charged_at), "u": a.user_id, "c": key_of(today)},
                )
            await conn.execute(
                text(
                    "INSERT INTO spend_counters (user_id, period, spent_santim) VALUES (:u, :c, 700) "
                    "ON CONFLICT (user_id, period) "
                    "DO UPDATE SET spent_santim = spend_counters.spent_santim + 700"
                ),
                {"u": a.user_id, "c": key_of(today)},
            )
    await superuser.dispose()
    before = await _counter_rows(rig.engine, a.user_id)
    await rig.two_admins(drop, "cancel")
    after = await _counter_rows(rig.engine, a.user_id)
    assert after[addis_day_key(charged_at)] == before[addis_day_key(charged_at)] - ENTRY == 0
    assert after[addis_day_key(today)] == before[addis_day_key(today)] == 700  # today's spend untouched
    assert after[addis_month_key(charged_at)] == before[addis_month_key(charged_at)] - ENTRY


async def _counter_rows(engine: AsyncEngine, user: uuid.UUID) -> dict[str, int]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT period, spent_santim FROM spend_counters WHERE user_id = :u"), {"u": user}
        )
        return {r.period: int(r.spent_santim) for r in rows}


async def test_cancel_with_paid_flags_off_still_refunds(rig: ApiRig, clean_db: DbUrls) -> None:
    """ADR-009: refunds are never gated; users always get their money back."""
    drop = await _scheduled(rig.engine)
    bidders = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 2, balance_santim=FUNDS)
    for b in bidders:
        await _join(rig, b, drop)
    await _start_now(rig, drop)
    await _bid_round(rig, drop, bidders, 3, seed=2)
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=False)
    await rig.two_admins(drop, "cancel")
    assert await _balances(rig.engine, [b.user_id for b in bidders]) == dict.fromkeys(
        [b.user_id for b in bidders], FUNDS
    )
    async with snapshot(rig.engine) as conn:
        assert await check_all(conn) == []


async def test_cancel_after_the_deadline_is_refused(rig: ApiRig) -> None:
    """Plan D10: the last bidder already won; the closer awards it."""
    drop = await _scheduled(rig.engine)
    bidders = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 2, balance_santim=FUNDS)
    for b in bidders:
        await _join(rig, b, drop)
    await _start_now(rig, drop)
    asked = await rig.command(drop, "cancel", sub=ADMIN_A)
    assert asked.status_code == 202
    async with tx(rig.engine) as conn:
        await conn.execute(
            text(
                "UPDATE drops SET deadline_at = date_trunc('milliseconds', clock_timestamp()) WHERE id = :d"
            ),
            {"d": drop},
        )
    refused = await rig.command(drop, "cancel", approval_id=asked.json()["approvalId"], sub=ADMIN_B)
    assert (refused.status_code, refused.json()["code"]) == (409, "INVALID_STATE")
    assert await _scalar(rig.engine, _REFUNDS, d=drop) == 0
    with pytest.raises(RuntimeError, match="CANCELLED"):  # the writer refuses it too, not only the route
        async with tx(rig.engine) as conn:
            await mark_cancelled(conn, drop, "a late cancel attempt", await db_now_ms(conn))

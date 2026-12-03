"""B09c (R13 = A): a bid never waits for its bidder's wallet while it holds the drop.

The bid locks the wallet with `NOWAIT`. On a miss it lets the drop go, pauses and tries again (twice), then
answers 503 + `Retry-After`, recording nothing. So a busy wallet, however it is kept busy, costs only its own
bidder. The drop is measured from outside by a probe that keeps taking the drop row `FOR UPDATE`, as a rival
bid or the engine would (plan §2.2: the longest probe wait must stay under 25 ms in every trial).

B13a (H1, B09l finding 2): the chain test also requires the misses, one `BUSY` try per trial on average; the
bid before B09c waited for the wallet and never had one. The perf tests write their numbers
(`build/wallet_wait.json`, `tests/_perf.py`).
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest
from sqlalchemy import text

from app.modules.bids import metrics
from app.modules.bids.service import BidCommand, place_bid
from app.modules.lifecycle import service as lifecycle
from app.modules.wallet.interface import WalletBusyError
from app.shared.db import db_now_ms, tx
from app.shared.idempotency import request_hash
from tests._bidders import live_drop, register
from tests._db import DbUrls
from tests._keys import KeySet
from tests._payments import PayRig, pay_rig
from tests._perf import report
from tests._wallet_wait import DROP_WAIT_GUARD_MS, TRIALS, drop_probe, wallet_chain

pytestmark = pytest.mark.slow


async def _bid(pay: PayRig, session: dict[str, Any], drop: uuid.UUID, key: uuid.UUID | None = None) -> Any:
    return await pay.api.client.post(
        f"/v1/drops/{drop}/bids",
        json={"expectedBidNumber": 1, "useFreeToken": False},
        headers=pay.api.write_headers(session, key),
    )


def _cmd(user: uuid.UUID, drop: uuid.UUID, key: str | None = None) -> BidCommand:
    body = {"expectedBidNumber": 1, "useFreeToken": False}
    return BidCommand(
        user_id=user,
        drop_id=drop,
        key=key or str(uuid.uuid4()),
        expected_bid_number=1,
        use_free_token=False,
        request_hash=request_hash("POST", f"/drops/{drop}/bids", body),
    )


async def _drop_with(pay: PayRig, *users: uuid.UUID) -> uuid.UUID:
    drop = uuid.UUID(str(await live_drop(pay.engine)))
    async with tx(pay.engine) as conn:
        now = await db_now_ms(conn)
        for user in users:
            await register(conn, drop, user, 0, now)
    return drop


async def _bidders(pay: PayRig, n: int) -> list[tuple[dict[str, Any], uuid.UUID]]:
    users = [await pay.user(i) for i in range(n)]
    for _, user in users:
        await pay.fund(user, 50_000)
    return users


async def _until_waiting(pay: PayRig, *tasks: asyncio.Task[Any]) -> None:
    """Until some backend waits for a lock (the queue has formed), or every task has finished."""
    waiting = (
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE datname = current_database() AND wait_event_type = 'Lock'"
    )
    async with asyncio.timeout(5):
        # another backend's wait is only visible by asking Postgres
        while not all(t.done() for t in tasks) and await pay.count(waiting) == 0:  # noqa: ASYNC110
            await asyncio.sleep(0.002)


@contextlib.contextmanager
def _timings() -> Any:
    seen: list[metrics.BidTimings] = []
    metrics.add_observer(seen.append)
    try:
        yield seen
    finally:
        metrics.remove_observer(seen.append)


# B13 (D1 = A): `make verify` holds the drop wait under a coarse bound that still tells B09c's design from the
# one before it (224–275 ms in 20 of 20 trials); `make perf` holds it under the tight one, unchanged.
COARSE_DROP_WAIT_MS = 150.0
MIN_BUSY_TRIES = TRIALS  # B13a H1: one miss per trial on average (B09l); the old bid has none


# ---------------------------------------------------------------- criterion 1
async def test_wallet_chain_never_holds_the_drop(pay: PayRig) -> None:
    await _chain_never_holds_the_drop(pay, COARSE_DROP_WAIT_MS)


@pytest.mark.perf
async def test_wallet_chain_never_holds_the_drop_tight(pay: PayRig) -> None:
    await _chain_never_holds_the_drop(pay, DROP_WAIT_GUARD_MS, report_as="bid_chain")


async def _chain_never_holds_the_drop(pay: PayRig, guard_ms: float, report_as: str | None = None) -> None:
    ((_, user),) = await _bidders(pay, 1)
    drops = [await _drop_with(pay, user) for _ in range(TRIALS)]
    longest: list[float] = []
    with _timings() as seen:
        async with wallet_chain(pay, user):
            for drop in drops:
                async with drop_probe(pay, drop) as waits:
                    with contextlib.suppress(Exception):  # 201, or busy: the drop is what is measured
                        await place_bid(pay.engine, _cmd(user, drop), may_retry=None, ceiling=None)
                longest.append(round(max(waits, default=0.0), 1))
    print("\nB09c criterion 1: longest drop wait per trial (ms)", sorted(longest))  # noqa: T201
    busy = [t.hold_ms for t in seen if t.outcome == "BUSY"]
    if report_as:
        figures = {
            "max_ms": max(longest),
            "p50_ms": sorted(longest)[len(longest) // 2],
            "busy_tries": len(busy),
            "busy_hold_max_ms": max((h for h in busy if h is not None), default=0.0),
        }
        report("wallet_wait", figures, key=report_as)
    assert max(longest) < guard_ms, longest
    assert all(h is not None and h < guard_ms for h in busy), busy
    assert len(busy) >= MIN_BUSY_TRIES, (len(busy), longest)  # the old bid waited: it never had a BUSY try


# ---------------------------------------------------------------- criterion 2
async def _due_now(pay: PayRig, drop: uuid.UUID) -> None:
    """The drop's deadline moved to now so it closes at once, with its last bid's `deadline_after` (exactly
    one bid is accepted here), so `deadline_not_last_bid` (B12c) still holds at the fixture's check."""
    await pay.as_superuser(
        "WITH d AS (UPDATE drops SET deadline_at = date_trunc('milliseconds', clock_timestamp()) "
        "WHERE id = :d RETURNING id, last_seq, deadline_at) "
        "UPDATE bids b SET deadline_after = d.deadline_at FROM d "
        "WHERE b.drop_id = d.id AND b.seq = d.last_seq",
        d=drop,
    )


@pytest.mark.perf  # B13: its precondition (< 150 ms) measured 97-109 ms under coverage: 1.4x, not 4x
async def test_colluding_busy_wallets_never_make_an_honest_bid_too_late(pay: PayRig) -> None:
    """Ten accounts keep their own wallets busy and bid just before an honest bid, 400 ms from the end."""
    users = await _bidders(pay, 11)
    (honest, honest_id), colluders = users[0], users[1:]
    drop = await _drop_with(pay, *(u for _, u in users))
    async with tx(pay.engine) as holder:
        for _, user in colluders:  # their wallets are busy for as long as the test likes
            await holder.execute(text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": user})
        await pay.as_superuser(
            "UPDATE drops SET deadline_at = date_trunc('milliseconds', clock_timestamp()) "
            "+ interval '400 milliseconds' WHERE id = :d",
            d=drop,
        )
        sent_at = time.monotonic()
        theirs = [asyncio.create_task(_bid(pay, session, drop)) for session, _ in colluders]
        await _until_waiting(pay, *theirs)
        queued_ms = (time.monotonic() - sent_at) * 1000
        assert queued_ms < 150, queued_ms  # the honest bid goes ≥ 250 ms before the deadline
        accepted = await _bid(pay, honest, drop)
        honest_ms = (time.monotonic() - sent_at) * 1000 - queued_ms
        refused = await asyncio.gather(*theirs)
    report("wallet_wait", {"queued_ms": queued_ms, "honest_bid_ms": honest_ms}, key="colluding")
    assert accepted.status_code == 201, accepted.text  # sent in time: never TOO_LATE
    assert {(r.status_code, r.json()["code"]) for r in refused} == {(503, "INTERNAL")}
    colluder_ids = [u for _, u in colluders]
    attempts = "SELECT count(*) FROM bid_attempts WHERE user_id = ANY(CAST(:u AS uuid[]))"
    assert await pay.count(attempts, u=colluder_ids) == 0
    await _due_now(pay, drop)
    await asyncio.sleep(0.05)
    await lifecycle.close_due(pay.engine, drop)
    closed = await pay.one("SELECT status, leader_user_id FROM drops WHERE id = :d", d=drop)
    assert closed.status != "LIVE"
    assert closed.leader_user_id == honest_id


# B13a M2: its budget (three tries, two pauses, two in-process HTTP bids) reached 545 ms under coverage
# (B09d). Only a deadline under the old design's 2 s lock wait tells the designs apart, and 4x of 545 ms is
# 2.2 s, so it can't keep 4x in `make verify`. `make verify` still fails the old design in
# `test_busy_wallet_is_503_records_nothing_and_the_key_works_after` and the chain test.
@pytest.mark.perf
async def test_final_second_bid_is_not_decided_by_anothers_wallet(pay: PayRig) -> None:
    ((busy, busy_id), (rival, rival_id)) = await _bidders(pay, 2)
    drop = await _drop_with(pay, busy_id, rival_id)
    async with tx(pay.engine) as conn:
        await conn.execute(text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": busy_id})
        await pay.as_superuser(
            "UPDATE drops SET deadline_at = date_trunc('milliseconds', clock_timestamp()) "
            "+ interval '700 milliseconds' WHERE id = :d",
            d=drop,
        )
        began = time.monotonic()
        theirs = asyncio.create_task(_bid(pay, busy, drop))
        await _until_waiting(pay, theirs)
        accepted = await _bid(pay, rival, drop)
        decided_ms = (time.monotonic() - began) * 1000
        assert (await theirs).status_code == 503
    report("wallet_wait", {"rival_decided_ms": decided_ms}, key="final_second")
    assert accepted.status_code == 201, accepted.text  # sent in time: never TOO_LATE
    await _due_now(pay, drop)
    await asyncio.sleep(0.05)
    await lifecycle.close_due(pay.engine, drop)
    closed = await pay.one("SELECT status, leader_user_id FROM drops WHERE id = :d", d=drop)
    assert closed.status != "LIVE"
    assert closed.leader_user_id == rival_id


# ---------------------------------------------------------------- criterion 3
async def test_busy_wallet_is_503_records_nothing_and_the_key_works_after(pay: PayRig) -> None:
    await _busy_wallet_is_503(pay, COARSE_DROP_WAIT_MS)


@pytest.mark.perf
async def test_busy_wallet_is_503_records_nothing_and_the_key_works_after_tight(pay: PayRig) -> None:
    await _busy_wallet_is_503(pay, DROP_WAIT_GUARD_MS, report_as="busy_503")


async def _busy_wallet_is_503(pay: PayRig, guard_ms: float, report_as: str | None = None) -> None:
    ((busy, busy_id), (rival, rival_id)) = await _bidders(pay, 2)
    drop = await _drop_with(pay, busy_id, rival_id)
    key = uuid.uuid4()
    before = await pay.ledger(busy_id)
    with _timings() as seen:
        async with tx(pay.engine) as conn:
            await conn.execute(text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": busy_id})
            async with drop_probe(pay, drop) as waits:
                theirs = asyncio.create_task(_bid(pay, busy, drop, key))
                await asyncio.sleep(0.01)  # between its attempts
                accepted = await _bid(pay, rival, drop)
                refused = await theirs
    print(f"\nB13a: the rival's longest drop wait {max(waits, default=0.0):.1f} ms")  # noqa: T201
    if report_as:
        report("wallet_wait", {"max_ms": max(waits, default=0.0)}, key=report_as)
    assert accepted.status_code == 201, accepted.text
    assert max(waits) < guard_ms, waits
    assert (refused.status_code, refused.json()["code"]) == (503, "INTERNAL")
    assert refused.headers["retry-after"] == "1"
    assert [t.outcome for t in seen].count("BUSY") == 3  # the first try and two retries
    assert await pay.count("SELECT count(*) FROM bid_attempts WHERE user_id = :u", u=busy_id) == 0
    assert await pay.ledger(busy_id) == before
    drop_row = await pay.one("SELECT last_seq, leader_user_id FROM drops WHERE id = :d", d=drop)
    assert (drop_row.last_seq, drop_row.leader_user_id) == (1, rival_id)  # only the rival's bid
    assert (await _bid(pay, busy, drop, key)).status_code == 201  # nothing stored: judged again


async def test_wallet_freed_during_a_pause_is_accepted(pay: PayRig) -> None:
    ((busy, busy_id),) = await _bidders(pay, 1)
    drop = await _drop_with(pay, busy_id)
    with _timings() as seen:
        async with tx(pay.engine) as conn:
            await conn.execute(text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": busy_id})
            theirs = asyncio.create_task(_bid(pay, busy, drop))
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(1):
                    while not any(t.outcome == "BUSY" for t in seen):  # noqa: ASYNC110 - the first miss
                        await asyncio.sleep(0.001)
        resp = await theirs  # the wallet came free while it paused
    assert resp.status_code == 201, resp.text
    assert 1 <= [t.outcome for t in seen].count("BUSY") <= 2
    # B09l finding 7: one timing per try, numbered in order, and the request's total includes the pauses
    assert [t.try_number for t in seen] == list(range(1, len(seen) + 1)), seen
    accepted = seen[-1]
    assert accepted.outcome == "ACCEPTED"
    assert accepted.request_ms > sum(t.tx_ms for t in seen), seen  # the pauses lie between the tries


# ---------------------------------------------------------------- B09l finding 3 (criterion 2)
BID_USER_LIMIT = 10  # the default RATE_LIMIT_BID_USER_COUNT (ADR-011)


@contextlib.asynccontextmanager
async def _limited_rig(urls: DbUrls, keys: KeySet, redis_url: str) -> AsyncIterator[PayRig]:
    """The default per-user bid count (10), over 60 s instead of 1 s: the window can't roll over while the
    test runs, so the count of drop takes is exact and no clock is involved."""
    async with pay_rig(
        urls, keys, redis_url, rate_limit_bid_user_count=BID_USER_LIMIT, rate_limit_bid_user_window_s=60
    ) as rig:
        yield rig
        assert await rig.violations() == []


@pytest.mark.parametrize("burst", [False, True], ids=["sequential", "same_key_burst"])
async def test_busy_tries_count_against_the_bid_limit(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str, burst: bool
) -> None:
    """Every try of a bid takes the drop, and every try costs one hit of the per-user bid limit. Before B09l
    only the request counted, so a busy wallet's 3 tries per request took the drop 30 times on 10 hits."""
    async with _limited_rig(clean_db, telebirr_keys, redis_url) as pay:
        ((session, user),) = await _bidders(pay, 1)
        drop = await _drop_with(pay, user)
        with _timings() as seen:
            async with tx(pay.engine) as holder:
                await holder.execute(text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": user})
                if burst:  # one key sent at once: each passes the 700 ms interval (the same-request pass)
                    key = uuid.uuid4()
                    answers = list(
                        await asyncio.gather(*(_bid(pay, session, drop, key) for _ in range(BID_USER_LIMIT)))
                    )
                else:
                    answers = [await _bid(pay, session, drop) for _ in range(BID_USER_LIMIT)]
        takes = [t for t in seen if t.lock_wait_ms is not None]  # the tries that took the drop
        print(f"\nB09l: {len(takes)} drop takes for {len(answers)} requests")  # noqa: T201
        assert {t.outcome for t in takes} == {"BUSY"}
        assert len(takes) == BID_USER_LIMIT, len(takes)  # one per hit, all 10 used: before B09l 30
        for resp in answers:
            assert (resp.status_code, resp.json()["code"]) in {(503, "INTERNAL"), (429, "RATE_LIMITED")}
            if resp.status_code == 503:
                assert resp.headers["retry-after"] == "1"
        assert await pay.count("SELECT count(*) FROM bid_attempts WHERE user_id = :u", u=user) == 0


def _retry_gate(answer: bool, asked: list[bool]) -> Callable[[], Awaitable[bool]]:
    async def may_retry() -> bool:
        asked.append(answer)
        return answer

    return may_retry


async def test_refused_retry_answers_busy_at_once(pay: PayRig) -> None:
    """`place_bid(may_retry=…)` is asked before each retry; False ends the bid with its busy 503 at once."""
    ((_, user),) = await _bidders(pay, 1)
    drop = await _drop_with(pay, user)
    refused_asked: list[bool] = []
    allowed_asked: list[bool] = []
    with _timings() as seen:
        async with tx(pay.engine) as holder:
            await holder.execute(text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": user})
            with pytest.raises(WalletBusyError):
                await place_bid(
                    pay.engine, _cmd(user, drop), may_retry=_retry_gate(False, refused_asked), ceiling=None
                )
            refused = list(seen)
            with pytest.raises(WalletBusyError):
                await place_bid(
                    pay.engine, _cmd(user, drop), may_retry=_retry_gate(True, allowed_asked), ceiling=None
                )
            allowed = seen[len(refused) :]
    assert refused_asked == [False]
    assert [(t.outcome, t.reason, t.try_number) for t in refused] == [("BUSY", "RETRY_LIMITED", 1)]
    assert allowed_asked == [True, True]  # before each of the two retries, not after the last try
    assert [(t.outcome, t.reason, t.try_number) for t in allowed] == [
        ("BUSY", None, 1),
        ("BUSY", None, 2),
        ("BUSY", None, 3),
    ]
    assert await pay.count("SELECT count(*) FROM bid_attempts WHERE user_id = :u", u=user) == 0

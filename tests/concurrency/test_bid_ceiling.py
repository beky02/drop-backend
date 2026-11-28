"""B21c: a bid is decided within the decision ceiling (`bid.decisionCeilingMs`), or answers 503 +
`Retry-After` with nothing stored; a same-key repeat while the first runs gets the first's decision, or is
decided afresh if the first timed out (criteria 1 and 2).

Waits are forced with a holder connection: on the drop row (the bid waits for it before its transaction holds
anything), and on the bidder's registration row (the bid holds the drop row and waits inside its
transaction). The HTTP rig's ceiling (1 s) is under the 2 s `lock_timeout`, so a `CEILING` timing proves that
the ceiling cut the wait, not the lock timeout. Every hold ends on the bid's answer, never on a timer. The
ceilings are server-side bounds the tests give (B13a D2 = A); where a test races one (a first try, or a repeat
seen waiting, against a 1 s ceiling: tens of ms under load), the margin is over 20×. The rig checks the books
at teardown.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from sqlalchemy import text

from app.modules.bids import metrics
from app.modules.bids.service import BidCommand, Ceiling, place_bid
from app.shared.db import db_now_ms, tx
from app.shared.errors import ProblemError
from app.shared.idempotency import StoredResponse, request_hash
from tests._bidders import live_drop, register
from tests._db import DbUrls
from tests._keys import KeySet
from tests._payments import PayRig, pay_rig

pytestmark = pytest.mark.slow

CEILING_MS = 1000  # the rig's: under the 2 s lock_timeout, so the ceiling fires first
LONG_MS = 30_000  # a ceiling no step of these tests comes near
FUNDS = 50_000


@pytest.fixture
async def pay(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[PayRig]:
    async with pay_rig(clean_db, telebirr_keys, redis_url, bid_decision_ceiling_ms=CEILING_MS) as rig:
        yield rig
        assert await rig.violations() == []  # criterion 1: the ledger invariants


@contextlib.contextmanager
def _timings() -> Iterator[list[metrics.BidTimings]]:
    seen: list[metrics.BidTimings] = []
    metrics.add_observer(seen.append)
    try:
        yield seen
    finally:
        metrics.remove_observer(seen.append)


async def _bidder(pay: PayRig) -> tuple[dict[str, Any], uuid.UUID, uuid.UUID]:
    session, user = await pay.user(0)
    await pay.fund(user, FUNDS)
    drop = uuid.UUID(str(await live_drop(pay.engine)))
    async with tx(pay.engine) as conn:
        await register(conn, drop, user, 0, await db_now_ms(conn))
    return session, user, drop


def _cmd(user: uuid.UUID, drop: uuid.UUID, key: str) -> BidCommand:
    body = {"expectedBidNumber": 1, "useFreeToken": False}
    return BidCommand(
        user_id=user,
        drop_id=drop,
        key=key,
        expected_bid_number=1,
        use_free_token=False,
        request_hash=request_hash("POST", f"/drops/{drop}/bids", body),
    )


async def _bid(pay: PayRig, session: dict[str, Any], drop: uuid.UUID, key: uuid.UUID) -> Any:
    return await pay.api.client.post(
        f"/v1/drops/{drop}/bids",
        json={"expectedBidNumber": 1, "useFreeToken": False},
        headers=pay.api.write_headers(session, key),
    )


async def _state(pay: PayRig, user: uuid.UUID, drop: uuid.UUID) -> dict[str, Any]:
    """Every row a bid writes or moves: its attempt, the bid, the ledger, the outbox and the projections."""
    mine = {
        "attempts": "SELECT count(*) FROM bid_attempts WHERE user_id = :u",
        "ledger": "SELECT count(*) FROM ledger_entries WHERE user_id = :u",
        "counters": "SELECT coalesce(sum(spent_santim), 0) FROM spend_counters WHERE user_id = :u",
    }
    state: dict[str, Any] = {name: await pay.count(sql, u=user) for name, sql in mine.items()}
    state["bids"] = await pay.count("SELECT count(*) FROM bids WHERE drop_id = :d", d=drop)
    state["outbox"] = await pay.count("SELECT count(*) FROM outbox")
    state["wallet"] = tuple(
        await pay.one("SELECT balance_santim, version FROM wallets WHERE user_id = :u", u=user)
    )
    state["member"] = tuple(
        await pay.one(
            "SELECT bids_used, spent_santim FROM registrations WHERE drop_id = :d AND user_id = :u",
            d=drop,
            u=user,
        )
    )
    state["drop"] = tuple(
        await pay.one("SELECT last_seq, leader_user_id, deadline_at FROM drops WHERE id = :d", d=drop)
    )
    return state


async def _until_waiting(pay: PayRig, n: int) -> None:
    """Until `n` backends wait for a lock (a poll paced by sleeps: 5 s at most)."""
    sql = (
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE datname = current_database() AND wait_event_type = 'Lock'"
    )
    for _ in range(500):
        if await pay.count(sql) >= n:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"expected {n} backends waiting for a lock, saw {await pay.count(sql)}")


def _not_in_time(resp: Any) -> None:
    assert resp.status_code == 503, resp.text
    assert resp.headers["content-type"].startswith("application/problem+json")
    assert resp.json()["code"] == "INTERNAL" and resp.headers["retry-after"] == "1"


# ---------------------------------------------------------------- criterion 1
async def test_bid_waiting_for_the_drop_row_past_the_ceiling_is_503(pay: PayRig) -> None:
    """The drop row is held before the bid's transaction begins: the wait ends at the ceiling, 503, and
    nothing of the bid is stored (the books are checked at teardown)."""
    session, user, drop = await _bidder(pay)
    before = await _state(pay, user, drop)
    with _timings() as seen:
        async with pay.engine.connect() as holder:
            await holder.begin()
            await holder.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
            resp = await _bid(pay, session, drop, uuid.uuid4())  # the holder lets go only after the answer
            await holder.rollback()
    _not_in_time(resp)
    assert [(t.outcome, t.reason, t.try_number) for t in seen] == [("BUSY", "CEILING", 1)]
    assert seen[0].lock_wait_ms is None  # it never got the drop row
    assert await _state(pay, user, drop) == before


async def test_bid_held_inside_its_transaction_past_the_ceiling_is_503(pay: PayRig) -> None:
    """The bid holds the drop row and waits inside its transaction (its registration row held): the wait ends
    at the ceiling, 503, nothing stored; the drop row is free again, and the same key is decided afresh."""
    session, user, drop = await _bidder(pay)
    before = await _state(pay, user, drop)
    key = uuid.uuid4()
    with _timings() as seen:
        async with pay.engine.connect() as holder:
            await holder.begin()
            await holder.execute(
                text("SELECT 1 FROM registrations WHERE drop_id = :d AND user_id = :u FOR UPDATE"),
                {"d": drop, "u": user},
            )
            resp = await _bid(pay, session, drop, key)
            await holder.rollback()
    _not_in_time(resp)
    assert [(t.outcome, t.reason) for t in seen] == [("BUSY", "CEILING")]
    assert seen[0].lock_wait_ms is not None  # it held the drop row while it waited
    assert await _state(pay, user, drop) == before
    again = await _bid(pay, session, drop, key)  # nothing was stored for the key: a fresh decision
    assert again.status_code == 201, again.text
    assert await pay.count("SELECT count(*) FROM bid_attempts WHERE user_id = :u", u=user) == 1


async def test_no_try_starts_after_the_ceiling(pay: PayRig) -> None:
    """Time spent before a transaction counts: a busy wallet's retry gate runs past the ceiling, so the next
    try opens no drop wait and the bid answers 503 with nothing stored."""
    _, user, drop = await _bidder(pay)
    before = await _state(pay, user, drop)
    asked: list[bool] = []

    async def slow_gate() -> bool:  # the per-user limit's check (B09l), slow enough to pass the ceiling
        asked.append(True)
        await asyncio.sleep(2 * CEILING_MS / 1000)  # well past the 1 s ceiling
        return True

    with _timings() as seen:
        async with tx(pay.engine) as holder:  # the bidder's wallet: the try misses it at once (NOWAIT)
            await holder.execute(text("SELECT 1 FROM wallets WHERE user_id = :u FOR UPDATE"), {"u": user})
            with pytest.raises(ProblemError) as raised:
                await place_bid(
                    pay.engine,
                    _cmd(user, drop, str(uuid.uuid4())),
                    may_retry=slow_gate,
                    ceiling=Ceiling.after_ms(CEILING_MS),
                )
    assert (raised.value.status, raised.value.retry_after) == (503, 1)
    assert asked == [True]
    assert [(t.outcome, t.reason, t.try_number) for t in seen] == [("BUSY", None, 1), ("BUSY", "CEILING", 2)]
    assert seen[1].lock_wait_ms is None  # the second try never asked for the drop row
    assert await _state(pay, user, drop) == before


# ---------------------------------------------------------------- criterion 2
async def _repeat_during_first(
    pay: PayRig, *, first_times_out: bool
) -> tuple[StoredResponse | ProblemError, StoredResponse]:
    """The drop row held; a bid, then a repeat of its key, both seen waiting. A first that must time out has
    the rig's ceiling (1 s) and is answered while the row is still held; every other ceiling is 30 s. The
    holder lets go once the first that times out has answered, else at once."""
    _, user, drop = await _bidder(pay)
    key = str(uuid.uuid4())

    async def bid(ms: int) -> StoredResponse:
        return await place_bid(
            pay.engine, _cmd(user, drop, key), may_retry=None, ceiling=Ceiling.after_ms(ms)
        )

    answer: StoredResponse | ProblemError
    async with pay.engine.connect() as holder:
        await holder.begin()
        await holder.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
        first = asyncio.create_task(bid(CEILING_MS if first_times_out else LONG_MS))
        await _until_waiting(pay, 1)
        repeat = asyncio.create_task(bid(LONG_MS))
        await _until_waiting(pay, 2)  # both passed the replay lookup: neither saw an answer
        if first_times_out:
            with pytest.raises(ProblemError) as raised:
                await first  # it times out while the row is still held
            answer = raised.value
        await holder.rollback()
    if not first_times_out:
        answer = await first
    second = await repeat
    bids = await pay.count("SELECT count(*) FROM bids WHERE drop_id = :d", d=drop)
    debits = await pay.count(
        "SELECT count(*) FROM ledger_entries WHERE user_id = :u AND type = 'BID_DEBIT'", u=user
    )
    attempts = await pay.count("SELECT count(*) FROM bid_attempts WHERE user_id = :u", u=user)
    assert (bids, debits, attempts) == (1, 1, 1)  # one bid, charged once, one decision for the key
    return answer, second


async def test_same_key_repeat_during_the_first_gets_its_decision(pay: PayRig) -> None:
    first, repeat = await _repeat_during_first(pay, first_times_out=False)
    assert isinstance(first, StoredResponse) and first.status_code == 201, first
    assert (repeat.status_code, repeat.body) == (201, first.body)  # the first's decision, not its own


async def test_same_key_repeat_after_the_first_timed_out_is_decided_afresh(pay: PayRig) -> None:
    with _timings() as seen:
        first, repeat = await _repeat_during_first(pay, first_times_out=True)
    assert isinstance(first, ProblemError) and (first.status, first.retry_after) == (503, 1)
    assert repeat.status_code == 201, repeat.body  # the first stored nothing: the repeat decided itself
    assert [(t.outcome, t.reason) for t in seen] == [("BUSY", "CEILING"), ("ACCEPTED", None)]

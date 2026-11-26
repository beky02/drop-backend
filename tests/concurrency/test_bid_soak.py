"""B06 criterion 1: 500 virtual users × random bids on one drop for 60 s → the invariants hold.

Through the real API in-process (auth, consent, rate limits, pre-checks, the locked transaction), real limits
(700 ms per user per drop). Each user loops: think 0.2–2 s, bid with its own idea of its next bid number
(≈10 % deliberately stale), refetch `GET /drops/{id}/me` after a FEE_CHANGED, stop after NO_BIDS_LEFT or
INSUFFICIENT_FUNDS. ≈20 % hold two token rows from before B18a and send `useFreeToken: true` on ≈30 % of their
bids (ignored: every bid is paid); ≈5 % are funded for one bid only. Paid entry (ETB 10). `DROP_SOAK_S`
(default 60) shortens it for local loops.

Afterwards: `invariants.check_all` is clean, and explicitly: seqs are exactly 1..n; nobody has more bids
than the ladder; every BALANCE bid has exactly one BID_DEBIT of its fee and every BID_DEBIT a bid; nobody
spent more than entry + ladder; `deadline_after` never decreases and the drop's deadline is the last one;
every 201 is one bid and one ACCEPTED attempt, every 409 one REJECTED attempt; one outbox `bid` event per bid;
no 5xx.

This is in-process: 500 asyncio clients share one event loop and a 30-connection pool, so the database sees at
most ~30 transactions at once. It proves the invariants under real interleaving, not production throughput
(B12 runs k6 against a deployed stack).
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import time
import uuid
from collections import Counter
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.fees import DEFAULT_LADDER_SANTIM, max_spend
from app.core.money import Santim
from app.modules.invariants.interface import check_all
from app.shared.db import create_engine, snapshot
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import Bidder, grant_tokens, live_drop, make_bidders, post_bid
from tests._db import DbUrls, set_test_flags
from tests._keys import KeySet

pytestmark = pytest.mark.slow

BUILD = Path(__file__).resolve().parents[2] / "build"
USERS = 500
SECONDS = float(os.environ.get("DROP_SOAK_S", "60"))
ENTRY = 1000
LADDER = DEFAULT_LADDER_SANTIM


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    engine = create_engine(clean_db.app, pool_size=30, max_overflow=0)
    api, lifespan = await start_api(engine, telebirr_keys, clean_db, redis_url)
    try:
        yield api
    finally:
        await stop_api(api, lifespan)
        await engine.dispose()


async def _user_loop(
    rig: ApiRig,
    bidder: Bidder,
    drop: uuid.UUID,
    *,
    has_tokens: bool,
    rng: random.Random,
    until: float,
    out: list[tuple[int, str, dict[str, Any]]],
) -> None:
    used = 0
    while time.monotonic() < until:
        await asyncio.sleep(rng.uniform(0.2, 2.0))
        if time.monotonic() >= until:
            return
        shown = min(used + 1, 10)  # after the 10th bid the UI still shows #10: the answer is NO_BIDS_LEFT
        if rng.random() < 0.1:
            shown = max(1, min(10, shown + rng.choice((-1, 1))))  # a stale fee on the button
        resp = await post_bid(
            rig.client, bidder, drop, shown, use_free_token=has_tokens and rng.random() < 0.3
        )
        body: dict[str, Any] = resp.json()
        code = "201" if resp.status_code == 201 else str(body.get("code"))
        out.append((resp.status_code, code, body))
        if resp.status_code == 201:
            used = int(body["bidNumber"])
        elif code == "FEE_CHANGED":
            me = await rig.client.get(
                f"/v1/drops/{drop}/me", headers={"Authorization": f"Bearer {bidder.token}"}
            )
            used = int(me.json()["bidsUsed"])
        elif code in ("NO_BIDS_LEFT", "INSUFFICIENT_FUNDS", "LIMIT_REACHED_DAILY"):
            return


async def test_500_users_random_bids_60s_invariants_hold(rig: ApiRig, readonly_engine: AsyncEngine) -> None:
    drop = await live_drop(rig.engine, entry_fee_santim=ENTRY)
    rng = random.Random(500)  # noqa: S311 - load shape, not security
    rich = await make_bidders(
        rig.engine,
        rig.jwt_keys,
        rig.settings,
        drop,
        USERS - 25,
        entry_fee_santim=ENTRY,
        balance_santim=50_000,
    )
    poor = await make_bidders(
        rig.engine,
        rig.jwt_keys,
        rig.settings,
        drop,
        25,
        entry_fee_santim=ENTRY,
        balance_santim=ENTRY + LADDER[0],  # the entry and one bid
        prefix="Poor",
    )
    bidders = rich + poor
    with_tokens = set(rng.sample(range(len(bidders)), k=len(bidders) // 5))
    for i in with_tokens:
        await grant_tokens(rig.engine, bidders[i].user_id, 2)

    out: list[tuple[int, str, dict[str, Any]]] = []
    until = time.monotonic() + SECONDS
    await asyncio.gather(
        *(
            _user_loop(
                rig,
                b,
                drop,
                has_tokens=i in with_tokens,
                rng=random.Random(rng.random()),  # noqa: S311
                until=until,
                out=out,
            )
            for i, b in enumerate(bidders)
        )
    )
    codes = Counter(code for _, code, _ in out)
    print("\nsoak outcomes:", dict(codes), "requests:", len(out))  # noqa: T201 - numbers for the report
    BUILD.mkdir(exist_ok=True)
    (BUILD / "bid_soak.json").write_text(
        json.dumps(
            {"seconds": SECONDS, "users": USERS, "requests": len(out), "outcomes": dict(codes)}, indent=1
        ),
        encoding="utf-8",
    )

    assert not [s for s, _, _ in out if s >= 500], codes  # no 5xx
    async with snapshot(readonly_engine) as conn:
        assert await check_all(conn) == []

        async def rows(sql: str) -> list[Any]:
            return list(await conn.execute(text(sql), {"d": drop, "topic": f"drop.{drop}"}))

        bids = await rows(
            "SELECT id, seq, user_id, fee_santim, paid_with, deadline_after FROM bids "
            "WHERE drop_id = :d ORDER BY seq"
        )
        # seq contiguous
        assert [b.seq for b in bids] == list(range(1, len(bids) + 1))
        # nobody over the ladder
        per_user = Counter(b.user_id for b in bids)
        assert max(per_user.values(), default=0) <= len(LADDER)
        # each BALANCE bid has exactly one BID_DEBIT of its fee; each BID_DEBIT has a bid
        debits = await rows(
            "SELECT l.ref_id, l.amount_santim, l.user_id FROM ledger_entries l "
            "JOIN bids b ON b.id = l.ref_id WHERE l.type = 'BID_DEBIT' AND b.drop_id = :d"
        )
        by_bid = Counter(d.ref_id for d in debits)
        for b in bids:
            expected = 1 if b.paid_with == "BALANCE" else 0
            assert by_bid[b.id] == expected, (b.id, b.paid_with, by_bid[b.id])
        fee_of = {b.id: b.fee_santim for b in bids}
        assert all(-d.amount_santim == fee_of[d.ref_id] for d in debits)
        orphans = await rows(
            "SELECT l.id FROM ledger_entries l LEFT JOIN bids b ON b.id = l.ref_id "
            "WHERE l.type = 'BID_DEBIT' AND b.id IS NULL"
        )
        assert orphans == []
        # spend ≤ entry + ladder total, per user (ledger, not projections)
        spent = await rows(
            "SELECT l.user_id, -sum(l.amount_santim) AS s FROM ledger_entries l "
            "LEFT JOIN bids b ON b.id = l.ref_id AND l.type = 'BID_DEBIT' "
            "WHERE (l.type = 'BID_DEBIT' AND b.drop_id = :d) "
            "OR (l.type = 'ENTRY_FEE_DEBIT' AND l.ref_id = :d) GROUP BY l.user_id"
        )
        cap = max_spend(Santim(ENTRY), LADDER)
        assert all(r.s <= cap for r in spent), max(r.s for r in spent)
        # the deadline never decreases, and the drop's is the last
        deadlines = [b.deadline_after for b in bids]
        assert deadlines == sorted(deadlines)
        head = (await rows("SELECT deadline_at, last_seq FROM drops WHERE id = :d"))[0]
        assert head.last_seq == len(bids) and (not bids or head.deadline_at == deadlines[-1])
        # every 201 ↔ one bid ↔ one ACCEPTED attempt; every 409 ↔ one REJECTED attempt
        accepted_ids = {uuid.UUID(body["bidId"]) for status, _, body in out if status == 201}
        assert len(accepted_ids) == codes["201"] == len(bids) and accepted_ids == {b.id for b in bids}
        attempts = Counter(
            r.outcome for r in await rows("SELECT outcome FROM bid_attempts WHERE drop_id = :d")
        )
        assert attempts["ACCEPTED"] == len(bids)
        assert attempts["REJECTED"] == sum(1 for status, _, _ in out if status == 409)
        # one outbox `bid` event per bid, seq 1..n
        events = await rows(
            "SELECT (payload->>'seq')::int AS seq FROM outbox WHERE topic = :topic "
            "AND payload->>'type' = 'bid' ORDER BY id"
        )
        # in seq order: each event is written under the drop lock
        assert [e.seq for e in events] == list(range(1, len(bids) + 1))
    assert len(bids) > 500, codes  # the load really happened

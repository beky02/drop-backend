"""B11 test helpers: drops that really ran (bids through `POST /bids`, closed by B07's `close_due`, cancelled
by two admins), their published terms, and the two standalone verifiers run the way a stranger would: a
subprocess with `python -I` from an empty directory, so nothing of the repo can be imported."""

from __future__ import annotations

import asyncio
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import text

from app.core.hashchain import hn
from app.modules.lifecycle.interface import close_due, run_action
from app.shared.db import create_engine, tx
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import Bidder, grant_tokens, live_drop, make_bidders, post_bid
from tests._db import DbUrls, set_test_flags
from tests._drops import insert_drop, insert_product
from tests._keys import KeySet

ROOT = Path(__file__).resolve().parent.parent
VERIFY_CHAIN = ROOT / "tools" / "verify_hash_chain.py"
VERIFY_ROOT = ROOT / "tools" / "verify_daily_root.py"
RESETS = ((0, 3),)  # 3 s resets: a drop closes 3 s after its last bid
LONG = ((0, 600),)  # a drop that won't close during the test


@asynccontextmanager
async def log_rig(clean_db: DbUrls, keys: KeySet, redis_url: str, **overrides: Any) -> AsyncIterator[ApiRig]:
    """The API with paid bidding and free tokens ON and no bid rate limits in the way."""
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True, FREE_TOKENS_ENABLED=True)
    engine = create_engine(clean_db.app, pool_size=10, max_overflow=0)
    settings: dict[str, Any] = {
        "rate_limit_bid_interval_ms": 1,
        "rate_limit_bid_user_count": 1000,
        **overrides,
    }
    api, lifespan = await start_api(engine, keys, clean_db, redis_url, **settings)
    try:
        yield api
    finally:
        await stop_api(api, lifespan)
        await engine.dispose()


@dataclass
class RanDrop:
    drop_id: uuid.UUID
    bidders: list[Bidder]
    bids: int
    token_bids: int


async def bid_round_robin(rig: ApiRig, drop: uuid.UUID, bidders: list[Bidder], n: int) -> int:
    """`n` bids, bidders taking turns (never the leader twice); the first bidder pays with free tokens.
    Returns how many were token bids."""
    used = dict.fromkeys((b.user_id for b in bidders), 0)
    tokens = 0
    for i in range(n):
        bidder = bidders[i % len(bidders)]
        resp = await post_bid(
            rig.client, bidder, drop, used[bidder.user_id] + 1, use_free_token=i % len(bidders) == 0
        )
        assert resp.status_code == 201, resp.text
        used[bidder.user_id] += 1
        tokens += resp.json()["paidWith"] == "FREE_TOKEN"
    return tokens


async def close(rig: ApiRig, drop: uuid.UUID, *, within_s: float = 20) -> str:
    """B07's closer until the drop is over (its deadline is at most `RESETS` away)."""
    for _ in range(int(within_s / 0.2)):
        outcome = await close_due(rig.engine, drop)
        if outcome.closed:
            return outcome.status
        await asyncio.sleep(0.2)
    raise AssertionError("the drop didn't close")  # pragma: no cover


async def ran_drop(
    rig: ApiRig,
    *,
    bidders: int = 3,
    bids: int = 8,
    entry_fee_santim: int = 0,
    show_masked_phone: bool = False,
    finish: bool = True,
    prefix: str = "Log",
) -> RanDrop:
    """A LIVE drop with `bids` real bids (some with free tokens), closed when `finish`."""
    drop = await live_drop(
        rig.engine,
        phases=RESETS if finish else LONG,
        deadline_in=timedelta(seconds=3 if finish else 600),
        entry_fee_santim=entry_fee_santim,
    )
    people = await make_bidders(
        rig.engine,
        rig.jwt_keys,
        rig.settings,
        drop,
        bidders,
        entry_fee_santim=entry_fee_santim,
        prefix=prefix,
        show_masked_phone=show_masked_phone,
    )
    await grant_tokens(rig.engine, people[0].user_id, 3)
    tokens = await bid_round_robin(rig, drop, people, bids)
    if finish:
        assert await close(rig, drop) == "AWARDED"
    return RanDrop(drop, people, bids, tokens)


async def no_winner_drop(rig: ApiRig) -> uuid.UUID:
    drop = await live_drop(rig.engine, phases=((0, 1),), deadline_in=timedelta(milliseconds=300))
    assert await close(rig, drop) == "NO_WINNER"
    return drop


async def cancelled_live_drop(rig: ApiRig, *, bids: int = 5, entry_fee_santim: int = 0) -> RanDrop:
    ran = await ran_drop(rig, bids=bids, entry_fee_santim=entry_fee_santim, finish=False, prefix="Cxl")
    done = await rig.two_admins(ran.drop_id, "cancel", reason="the supplier could not deliver")
    assert done["status"] == "CANCELLED"
    return ran


async def postponed_drop(rig: ApiRig, *, entry_fee_santim: int = 1000) -> tuple[uuid.UUID, Bidder]:
    """A drop the funding gate postpones (one registrant, two needed): its entry fee is refunded."""
    async with tx(rig.engine) as conn:
        drop, _ = await insert_drop(
            conn,
            await insert_product(conn),
            start_in=timedelta(minutes=29),
            entry_fee_santim=entry_fee_santim,
            min_registrations=2,
        )
    (who,) = await make_bidders(
        rig.engine, rig.jwt_keys, rig.settings, drop, 1, entry_fee_santim=entry_fee_santim
    )
    outcome = await run_action(rig.engine, "gate", drop)
    assert outcome.detail == "POSTPONED", outcome
    return drop, who


async def terms_args(rig: ApiRig, drop: uuid.UUID) -> list[str]:
    """`--drop --start --ladder --phases` from the public `GET /drops/{dropId}`, as a stranger builds them."""
    detail = (await rig.client.get(f"/v1/drops/{drop}")).json()
    phases = ",".join(f"[{p['fromS']},{p['resetS']}]" for p in detail["phases"])
    return [
        "--drop",
        detail["id"],
        "--start",
        detail["startAt"],
        "--ladder",
        ",".join(str(f) for f in detail["ladderSantim"]),
        "--phases",
        f"[{phases}]",
    ]


def run_tool(tool: Path, workdir: Path, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """The tool as a subprocess, isolated (`-I`: no user site, no PYTHON* variables, no script dir on the
    path) and run from `workdir`, which holds only the files the test wrote."""
    return subprocess.run(
        [sys.executable, "-I", str(tool), *args],
        cwd=workdir,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def verify_log(workdir: Path, csv_text: str, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
    (workdir / "log.csv").write_text(csv_text, encoding="utf-8", newline="")
    return run_tool(VERIFY_CHAIN, workdir, ["log.csv", *args])


async def head_hash(rig: ApiRig, drop: uuid.UUID) -> str | None:
    async with rig.engine.connect() as conn:
        row = (
            await conn.execute(
                text("SELECT coalesce(last_bid_hash, genesis_hash) AS h FROM drops WHERE id = :d"),
                {"d": drop},
            )
        ).one()
    return None if row.h is None else bytes(row.h).hex()


def rehash_from(rows: list[list[str]], drop_id: str, start: int) -> list[list[str]]:
    """Recompute every hash from data row `start` on (a forger carrying an edit forward)."""
    out = [list(r) for r in rows]
    for i in range(start, len(out)):
        seq, handle, bid_number, at, _, _ = out[i]
        prev = out[i - 1][5]
        out[i][4] = prev
        out[i][5] = hn(prev, drop_id, int(seq), handle, int(bid_number), at)
    return out

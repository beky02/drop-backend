"""Dev/test only: `make seed-drop [MINUTES=5]` adds a fresh SCHEDULED drop and a LIVE one (B27b).

`make seed` is idempotent and times its drops from when it first ran, so an old seed leaves nothing upcoming
or live. Each call here adds, on the seed phone, in one transaction:
- a SCHEDULED drop starting `MINUTES` (≥ 1) after the database clock, ETB 10 entry, two seed users registered
  and paid (B27b D2 had them pass the engine's funding gate; B25a removed the gate, so the drop starts at its
  time whatever its registrations);
- a LIVE drop started 60 s before the database clock, free entry, two seed bids at +20 s and +40 s (D3: the
  deadline is 4:40 ahead). The bids are written once, here; nothing bids later (rule 10: no bots).

It runs `seed()` first (idempotent), so a fresh database needs only this command, and refuses unless both
`DROP_ENV` and the `deployment` row are dev or test (seed's guard). Money moves as in `make seed`: through
`modules/wallet` (TEST_CREDIT, ENTRY_FEE_DEBIT, BID_DEBIT, with the spend limits). Each call picks the next
pair of seed users and tops each spender up by exactly what this call spends, so balances stay level and the
daily limit is shared by three pairs. Not idempotent: every call adds two drops.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.fees import next_fee
from app.core.money import Santim
from app.modules.audit.interface import write as audit_write
from app.modules.wallet.interface import LedgerType, RefType, credit
from app.shared.config import get_settings
from app.shared.db import create_engine, db_now_ms, tx
from app.shared.errors import ProblemError
from app.shared.ids import uuid7
from tools.dev_flags import set_flags
from tools.seed import ALLOWED_ENVS, ENTRY_FEE, FREE, LADDER, N_USERS, _bids, _drop, _register, seed

DEFAULT_MINUTES: Final = 5
LIVE_AGO: Final = timedelta(seconds=60)
BID_GAP: Final = timedelta(seconds=20)
PRODUCT: Final = "Seed phone"
ACTION: Final = "seed.fresh_drops"  # one audit row per call; their count picks the next pair of seed users
PAIRS: Final = N_USERS // 2


@dataclass(frozen=True)
class FreshDrop:
    id: uuid.UUID
    code: str
    status: str
    start_at: datetime
    deadline_at: datetime | None


@dataclass(frozen=True)
class SeedDropSummary:
    now: datetime  # the database time the drops are timed from
    seeded: bool  # `seed()` created the base data in this call
    scheduled: FreshDrop
    live: FreshDrop


def minutes_arg(value: str) -> int:
    """`MINUTES`: a whole number ≥ 1 (argparse type)."""
    try:
        minutes = int(value, 10)
    except ValueError:
        raise argparse.ArgumentTypeError(f"MINUTES must be a whole number, got {value!r}") from None
    if minutes < 1:
        raise argparse.ArgumentTypeError(f"MINUTES must be at least 1, got {minutes}")
    return minutes


def call_cost() -> Santim:
    """What one call spends per seed user in it: the entry fee and one first bid (each user bids once)."""
    first = next_fee(0, LADDER)
    if first is None:  # pragma: no cover - a ladder always has a first fee
        raise RuntimeError("empty fee ladder")
    return Santim(int(ENTRY_FEE) + int(first))


HINTS: Final = {
    "LIMIT_REACHED_DAILY": "a seed user's daily spend limit is used up; try tomorrow, or a fresh database",
    "LIMIT_REACHED_MONTHLY": "a seed user's monthly spend limit is used up; next month, or a fresh database",
    "BALANCE_CAP": "a seed user's balance is at the cap; spend some of it, or use a fresh database",
}


def stop_hint(code: str) -> str:
    """What a stopped call prints after its error code: nothing was written, the paid flag stays ON."""
    hint = HINTS.get(code, "see the error code")
    return f"no drops were written; PAID_BIDDING_ENABLED is ON ({hint})"


def summary_lines(summary: SeedDropSummary) -> list[str]:
    """What the tool prints: codes, ids and times, nothing personal (rule 11)."""
    out = [f"database time {summary.now.isoformat()}"]
    for drop in (summary.scheduled, summary.live):
        deadline = drop.deadline_at.isoformat() if drop.deadline_at else "-"
        out.append(
            f"{drop.status:<9} {drop.code}  id {drop.id}  "
            f"start {drop.start_at.isoformat()}  deadline {deadline}"
        )
    return out


async def _guard(conn: AsyncConnection) -> None:
    db_env = (await conn.execute(text("SELECT env FROM deployment"))).scalar_one_or_none()
    if db_env not in ALLOWED_ENVS:
        raise RuntimeError(f"seed-drop refuses to run on a database recorded as env={db_env!r}")


async def _pair(conn: AsyncConnection) -> list[tuple[uuid.UUID, str]]:
    calls = (
        await conn.execute(text("SELECT count(*) FROM audit_log WHERE action = :a"), {"a": ACTION})
    ).scalar_one()
    first = int(calls) % PAIRS * 2 + 1
    handles = [f"Seed_{n:02d}" for n in (first, first + 1)]
    rows = await conn.execute(
        text("SELECT id, handle FROM users WHERE handle = ANY(:h) ORDER BY handle"), {"h": handles}
    )
    pair = [(row.id, row.handle) for row in rows]
    if len(pair) != 2:  # pragma: no cover - seed() made them in this transaction or before
        raise RuntimeError(f"seed users {handles} not found")
    return pair


async def _fresh(conn: AsyncConnection, drop_id: uuid.UUID) -> FreshDrop:
    row = (
        await conn.execute(
            text("SELECT id, code, status, start_at, deadline_at FROM drops WHERE id = :d"), {"d": drop_id}
        )
    ).one()
    return FreshDrop(row.id, row.code, row.status, row.start_at, row.deadline_at)


async def seed_drop(engine: AsyncEngine, *, env: str, minutes: int = DEFAULT_MINUTES) -> SeedDropSummary:
    if env not in ALLOWED_ENVS:
        raise RuntimeError(f"seed-drop refuses to run with DROP_ENV={env!r} (allowed: dev, test)")
    if not isinstance(minutes, int) or isinstance(minutes, bool) or minutes < 1:
        raise ValueError(f"minutes must be a whole number ≥ 1, got {minutes!r}")
    async with tx(engine) as conn:
        await _guard(conn)  # before seed(), so a refused database gets nothing
    base = await seed(engine, env=env)
    async with tx(engine) as conn:
        await _guard(conn)
        phone = (
            await conn.execute(
                text("SELECT id FROM products WHERE name = :n ORDER BY id LIMIT 1"), {"n": PRODUCT}
            )
        ).scalar_one()
        pair = await _pair(conn)
        now = await db_now_ms(conn)
        cost = call_cost()
        # wallets before the drop rows (not drop → wallet): safe, the drops are this transaction's own
        for user_id, _ in pair:  # top up by what this call spends: balances stay level
            await credit(
                conn, user_id, cost, LedgerType.TEST_CREDIT, RefType.TEST, uuid7(), f"seed-drop:{uuid7()}"
            )

        scheduled, _ = await _drop(
            conn, phone, "SCHEDULED", now + timedelta(minutes=minutes), entry_fee=ENTRY_FEE
        )
        for user_id, _ in pair:
            await _register(conn, scheduled, user_id, ENTRY_FEE, now)

        live, live_start = await _drop(conn, phone, "LIVE", now - LIVE_AGO, started=True)
        for user_id, _ in pair:
            await _register(conn, live, user_id, FREE, now)
        await _bids(conn, live, live_start, pair, BID_GAP)

        await audit_write(
            conn,
            actor_type="SYSTEM",
            actor_id=None,
            action=ACTION,
            entity="drop",
            entity_id=live,
            data={"scheduled": str(scheduled), "live": str(live), "minutes": minutes},
        )
        return SeedDropSummary(now, base.created, await _fresh(conn, scheduled), await _fresh(conn, live))


async def _main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--minutes", type=minutes_arg, default=DEFAULT_MINUTES, help="SCHEDULED start, from now"
    )
    args = parser.parse_args()
    settings = get_settings()
    if settings.drop_env not in ALLOWED_ENVS:  # before any connection, as seed and dev_flags refuse
        print(
            f"seed-drop refuses to run with DROP_ENV={settings.drop_env!r} (allowed: dev, test)",
            file=sys.stderr,
        )
        return 1
    migrator = create_engine(settings.database_migrator_url, pool_size=1, max_overflow=0)
    try:
        # ADR-009, as make seed: only what seeding needs (wallets are funded with TEST_CREDIT)
        await set_flags(migrator, {"PAID_BIDDING_ENABLED": True}, env=settings.drop_env)
    finally:
        await migrator.dispose()
    engine = create_engine(settings.database_url, pool_size=1, max_overflow=0)
    try:
        summary = await seed_drop(engine, env=settings.drop_env, minutes=args.minutes)
    except ProblemError as exc:  # a seed user's spend limit or balance cap: the whole call rolled back
        print(f"seed-drop stopped: {exc.code}; {stop_hint(str(exc.code))}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()
    print("PAID_BIDDING_ENABLED is ON for dev (make flags-off to switch it off)")
    if summary.seeded:
        print("seeded the base data first (make seed)")
    print("\n".join(summary_lines(summary)))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))

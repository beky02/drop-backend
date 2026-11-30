"""B22e evidence (plan §6, criterion 6c): `EXPLAIN (ANALYZE, BUFFERS)` of My drops' two first pages and of
Me's stats read, before and after migration 0021.

- A throwaway Testcontainers Postgres (the test suite's image and roles), never the dev database.
- Seeded as the superuser with the triggers off, then `VACUUM ANALYZE` (the steady state autovacuum keeps).
- Two sizes:
  - **launch** (the spec's assumption): 10,000 users × 100 drops, every user in every drop = 1,000,000
    registrations;
  - **history**: 10,000 users × 1,000 drops, each user in about 1 drop in 10 = about 1,000,000 registrations.
    The My drops cost grows with the number of drops, not with the rows.
- An award per won drop; the sample user (`User_1`) wins the two latest of the drops they joined.
- The statements are the routes' own (`my_drops._PAGE`, `me_stats._STATS`), with the parameters the routes
  pass.
- Not a gate: run it by hand, and its output goes into the report. It is evidence as of B22e (it reads the
  private statements `my_drops._PAGE`, `me_stats._STATS` and `tests._db._roles_sql`, which no test runs it
  against): check those names before running it again. It isn't `tools/heavy.py`-guarded: the plans' buffer
  counts are the measure (not timings), and a run takes under a minute and about 400 MB in the container.

    uv run python docs/tasks/B22e/explain_launch_size.py > build/b22e_explain.md
"""

# A report printed to stdout (T201), the test suite's throwaway container credentials (S106), seed SQL with
# fixed sizes spliced in (S608): never imported by app code.
# ruff: noqa: T201, S106, S608

from __future__ import annotations

import asyncio
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DROP_ENV", "test")
if sys.platform == "darwin":  # as tests/conftest.py
    os.environ.setdefault("TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE", "/var/run/docker.sock")

from app.core.reports import addis_month_bounds_at  # noqa: E402
from app.modules.users import me_stats, my_drops  # noqa: E402
from app.shared.db import db_now_ms  # noqa: E402
from tests._db import POSTGRES_IMAGE, _roles_sql, alembic_config, role_url  # noqa: E402

BEFORE, AFTER = "0020_drop_time_floor", "0021_me_stats"
RUNS = 3  # the last plan is shown (a warm cache, as an app open finds it); every run's time is listed
SCENARIOS: tuple[tuple[str, int, int, int], ...] = (  # (name, users, drops, a user joins 1 drop in …)
    ("launch", 10_000, 100, 1),
    ("history", 10_000, 1_000, 10),
)


def _seed(users: int, drops: int, one_in: int) -> tuple[str, ...]:
    return (
        "SET session_replication_role = replica",  # set-up only: the write guards and foreign keys stay out
        f"INSERT INTO users (id, msisdn, handle, kyc_level) SELECT gen_random_uuid(), "
        f"'+2519' || lpad(g::text, 8, '0'), 'User_' || g, 2 FROM generate_series(1, {users}) g",
        f"INSERT INTO products (id, name, specs, condition, cost_santim, reference_evidence, stock, images) "
        f"SELECT gen_random_uuid(), 'Product ' || lpad(g::text, 5, '0'), '{{}}', 'NEW', 3300000, '{{}}', 1, "
        f"ARRAY['https://cdn.drop.example/p' || g || '.webp'] FROM generate_series(1, {drops}) g",
        # n = 1–5 SCHEDULED (1–5 days ahead); the last 5 CANCELLED; the rest ended over the last 90 days
        # (AWARDED, FULFILLED, FORFEITED, NO_WINNER in turn). No LIVE one: 0021 refuses while a drop runs.
        f"""
        INSERT INTO drops (id, product_id, status, registration_opens_at, start_at, fee_ladder_santim, phases,
          max_duration_s, min_registrations, started_at, deadline_at, closed_at, code)
        SELECT gen_random_uuid(), p.id, s.status, s.start_at - interval '1 day', s.start_at,
          '{{200,300,400}}', '[]', 3600, 0, CASE WHEN s.status = 'SCHEDULED' THEN NULL ELSE s.start_at END,
          CASE WHEN s.status = 'SCHEDULED' THEN NULL ELSE s.start_at + interval '30 minutes' END,
          CASE WHEN s.status IN ('SCHEDULED', 'CANCELLED') THEN NULL
            ELSE s.start_at + interval '30 minutes' END,
          'DR-' || lpad(p.n::text, 5, '0')
        FROM (SELECT id, row_number() OVER (ORDER BY name) AS n FROM products) p
        JOIN LATERAL (SELECT
          CASE WHEN p.n <= 5 THEN 'SCHEDULED' WHEN p.n > {drops - 5} THEN 'CANCELLED'
               ELSE (ARRAY['AWARDED', 'FULFILLED', 'FORFEITED', 'NO_WINNER'])[1 + (p.n % 4)] END AS status,
          date_trunc('milliseconds', clock_timestamp()) + CASE WHEN p.n <= 5 THEN p.n * interval '1 day'
            ELSE ({drops - 4} - p.n) * interval '90 days' / {drops} * -1 END AS start_at) s ON true
        """,
        # drop by drop (as joins arrive); a cancelled drop's entries REFUNDED
        f"""
        INSERT INTO registrations (drop_id, user_id, registered_at, status)
        SELECT d.id, u.id, d.start_at - interval '1 hour',
          CASE WHEN d.status = 'CANCELLED' THEN 'REFUNDED' ELSE 'ACTIVE' END
        FROM drops d CROSS JOIN users u
        WHERE {one_in} = 1 OR abs(hashtext(d.code || u.handle)) % {one_in} = 0
        ORDER BY d.start_at, u.id
        """,
        # one award per won drop, its winner one of the drop's players
        """
        INSERT INTO awards (drop_id, winner_user_id, winning_bid_id, closed_at, claim_deadline,
          fulfilment_status)
        SELECT d.id,
          (SELECT r.user_id FROM registrations r WHERE r.drop_id = d.id ORDER BY r.user_id LIMIT 1),
          gen_random_uuid(), d.closed_at, d.closed_at + interval '14 days',
          CASE d.status WHEN 'FULFILLED' THEN 'FULFILLED' WHEN 'FORFEITED' THEN 'FORFEITED'
            ELSE 'UNCLAIMED' END
        FROM drops d WHERE d.status IN ('AWARDED', 'FULFILLED', 'FORFEITED')
        """,
        # the sample user wins the two latest of the drops they joined
        """
        UPDATE awards SET winner_user_id = (SELECT id FROM users WHERE handle = 'User_1')
        WHERE drop_id IN (SELECT a.drop_id FROM awards a JOIN registrations r ON r.drop_id = a.drop_id
          AND r.user_id = (SELECT id FROM users WHERE handle = 'User_1') ORDER BY a.closed_at DESC LIMIT 2)
        """,
        "VACUUM ANALYZE",
    )


async def _exec(url: str, statements: tuple[str, ...] | list[str]) -> None:
    engine = create_async_engine(url, isolation_level="AUTOCOMMIT")  # VACUUM can't run in a transaction
    try:
        async with engine.connect() as conn:
            for stmt in statements:
                await conn.execute(text(stmt))
    finally:
        await engine.dispose()


async def _plans(engine: AsyncEngine, user: uuid.UUID, label: str) -> None:
    async with engine.connect() as conn:
        now = await db_now_ms(conn)
        start, end = addis_month_bounds_at(now)
        page = {"u": user, "limit": my_drops.PAGE_SIZE + 1}
        cases: list[tuple[str, Any, dict[str, Any]]] = [
            ("My drops, active tab, first page", my_drops._PAGE[("active", False)], page),
            ("My drops, finished tab, first page", my_drops._PAGE[("finished", False)], page),
            ("Me's stats", me_stats._STATS, {"u": user, "start": start, "end": end}),
        ]
        print(f"\n### {label}\n")
        for title, stmt, params in cases:
            times, plan = [], []
            for _ in range(RUNS):
                rows = (await conn.execute(text("EXPLAIN (ANALYZE, BUFFERS) " + stmt.text), params)).all()
                plan = [str(r[0]) for r in rows]
                times.append(next(line for line in plan if line.startswith("Execution Time")).split(": ")[1])
            print(f"#### {title}\n\nExecution times of {RUNS} runs: {', '.join(times)}\n\n```")
            print("\n".join(plan))
            print("```\n")
        counts = (await conn.execute(me_stats._STATS, {"u": user, "start": start, "end": end})).one()
        print(
            f"The sample user's counts: dropsJoined {counts[0]}, wins {counts[1]}, monthWins {counts[2]}.\n"
        )


async def _scenario(pg: Any, name: str, users: int, drops: int, one_in: int) -> None:
    admin = pg.get_connection_url()
    database = f"explain_{name}"
    await _exec(admin, [f"CREATE DATABASE {database} OWNER drop_migrator"])
    db_admin = admin.rsplit("/", 1)[0] + f"/{database}"
    cfg = alembic_config(role_url(admin, "drop_migrator", database))
    await asyncio.to_thread(command.upgrade, cfg, BEFORE)
    began = time.monotonic()
    await _exec(db_admin, _seed(users, drops, one_in))
    print(f"\n## {name}: {users:,} users × {drops:,} drops, each user in 1 drop in {one_in}\n")
    print(f"Seeded and vacuumed in {time.monotonic() - began:.1f} s.")
    engine = create_async_engine(db_admin)
    try:
        async with engine.connect() as conn:
            user = (await conn.execute(text("SELECT id FROM users WHERE handle = 'User_1'"))).scalar_one()
            sizes = (
                await conn.execute(
                    text(
                        "SELECT (SELECT count(*) FROM registrations), (SELECT count(*) FROM awards), "
                        "pg_size_pretty(pg_relation_size('registrations')), "
                        "pg_size_pretty(pg_indexes_size('registrations'))"
                    )
                )
            ).one()
        rows = f"`registrations`: {sizes[0]:,} rows, heap {sizes[2]}, indexes {sizes[3]}"
        print(f"{rows}; `awards`: {sizes[1]} rows.")
        await _plans(engine, user, f"{name}: before 0021 (head 0020)")
        began = time.monotonic()
        await asyncio.to_thread(command.upgrade, cfg, AFTER)
        print(
            f"`alembic upgrade {AFTER}` (the CONCURRENTLY build included): {time.monotonic() - began:.1f} s."
        )
        await _exec(db_admin, ["VACUUM ANALYZE registrations"])
        async with engine.connect() as conn:
            size = (
                await conn.execute(
                    text("SELECT pg_size_pretty(pg_relation_size('registrations_user_drop_idx'))")
                )
            ).scalar_one()
        print(f"`registrations_user_drop_idx`: {size}.")
        await _plans(engine, user, f"{name}: after 0021")
    finally:
        await engine.dispose()


async def main() -> None:
    from testcontainers.postgres import PostgresContainer

    with PostgresContainer(
        POSTGRES_IMAGE, username="drop", password="drop", dbname="drop", driver="asyncpg"
    ) as pg:
        await _exec(pg.get_connection_url(), _roles_sql())
        print(f"# B22e: EXPLAIN (ANALYZE, BUFFERS) before and after 0021 ({POSTGRES_IMAGE})")
        for scenario in SCENARIOS:
            await _scenario(pg, *scenario)


if __name__ == "__main__":
    asyncio.run(main())

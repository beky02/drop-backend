"""A fake `clock_timestamp()` for database tests (moved out of `test_b15_clock_step.py` for B38, unchanged).

The step is a schema placed before `pg_catalog` in the test engine's `search_path`. Postgres resolves the
function when it prepares a statement, by the session's `search_path`, so every statement the app prepares on
that engine reads the fake. Other engines, and every other test, see the real clock.

`FakeClock.freeze(at)` makes the clock read exactly `at` until `freeze(None)`; `skew(ms)` makes it run `ms`
behind the real one; `fall()` makes every read 1 ms earlier than the one before. Freezing keeps the numbers
exact however slow the machine is (B13a).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.shared.db import create_engine
from tests._payments import PayRig

SCHEMA = "b15clock"
_SETUP = (
    f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE",
    f"CREATE SCHEMA {SCHEMA}",
    f"CREATE TABLE {SCHEMA}.fake (at timestamptz, skew_ms integer NOT NULL, falling boolean NOT NULL)",
    f"INSERT INTO {SCHEMA}.fake VALUES (NULL, 0, false)",
    f"CREATE SEQUENCE {SCHEMA}.tick",
    f"CREATE FUNCTION {SCHEMA}.clock_timestamp() RETURNS timestamptz LANGUAGE sql VOLATILE "
    "SET search_path = pg_catalog, pg_temp AS $$ "
    f"SELECT CASE WHEN f.falling THEN f.at - nextval('{SCHEMA}.tick') * interval '1 millisecond' "
    "ELSE coalesce(f.at, pg_catalog.clock_timestamp() - make_interval(secs => f.skew_ms / 1000.0)) END "
    f"FROM {SCHEMA}.fake f $$",
    f"GRANT USAGE ON SCHEMA {SCHEMA} TO drop_app",
    f"GRANT SELECT ON {SCHEMA}.fake TO drop_app",
    f"GRANT USAGE ON SEQUENCE {SCHEMA}.tick TO drop_app",
    f"GRANT EXECUTE ON FUNCTION {SCHEMA}.clock_timestamp() TO drop_app",
)


@dataclass
class FakeClock:
    admin: AsyncEngine
    engine: AsyncEngine  # the app role, the fake clock first on its search_path

    async def _set(self, at: datetime | None, skew_ms: int) -> None:
        async with self.admin.connect() as conn:
            await conn.execute(
                text(f"UPDATE {SCHEMA}.fake SET at = :at, skew_ms = :s, falling = false"),
                {"at": at, "s": skew_ms},
            )

    async def fall(self) -> None:
        async with self.admin.connect() as conn:
            await conn.execute(
                text(
                    f"UPDATE {SCHEMA}.fake SET at = pg_catalog.clock_timestamp(), skew_ms = 0, falling = true"
                )
            )

    async def freeze(self, at: datetime | None) -> None:
        await self._set(at, 0)

    async def skew(self, ms: int) -> None:
        await self._set(None, ms)


@asynccontextmanager
async def fake_clock(pay: PayRig) -> AsyncIterator[FakeClock]:
    admin = create_async_engine(pay.urls.admin, isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        for sql in _SETUP:
            await conn.execute(text(sql))
    engine = create_engine(
        pay.urls.app,
        pool_size=5,
        max_overflow=0,
        server_settings={"search_path": f"{SCHEMA}, pg_catalog, public"},
    )
    try:
        yield FakeClock(admin, engine)
    finally:
        await engine.dispose()
        async with admin.connect() as conn:
            await conn.execute(text(f"DROP SCHEMA {SCHEMA} CASCADE"))
        await admin.dispose()

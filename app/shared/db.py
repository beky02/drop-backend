"""Database access: one async engine per process, `tx()` for write transactions, `db_now()` for time.

Rules (CLAUDE.md 2, 3):
- Every auction/money decision runs inside `async with tx() as conn:` (READ COMMITTED; every row a decision
  depends on is locked with `SELECT … FOR UPDATE`, lock order drop → registration → wallet →
  spend_counters → audit).
- Time for those decisions comes from `await db_now(conn)` (`clock_timestamp()`), never `datetime.now()`.
- No network calls inside a transaction. Services take `conn` and never commit; the `tx()` owner does.
- `snapshot()` is a REPEATABLE READ, READ ONLY transaction for cross-table checks (invariants, reports):
  every query in it sees the same committed state.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from starlette.requests import HTTPConnection

from app.shared.config import get_settings

LOCK_TIMEOUT = "2s"  # a stuck lock surfaces as an error instead of a pile-up of waiting requests
LOCK_TIMEOUT_MS: Final = 2000
# B07 (B05 concurrency review L3): the engine's start / postpone / close and the admin pause / resume /
# cancel wait longer than a join (2 s). Since B09c a join waits at most 50 ms for its wallet while it holds
# `FOR SHARE`, so a busy wallet can't time them out.
LIFECYCLE_LOCK_TIMEOUT_MS: Final = 5000

# ADR-009: raised by the `require_feature_flag()` trigger (migration 0002) when a paid insert meets an OFF
# flag. Callers map it to `FLAG_OFF`; `app.shared.errors` maps any that slip through. The kill switch relies
# on READ COMMITTED (`tx()`): each statement sees the latest committed flag. A REPEATABLE READ money
# transaction would see the flag as of its first statement, so never move money inside `snapshot()`.
FLAG_OFF_SQLSTATE: Final = "DRF01"
LOCK_TIMEOUT_SQLSTATE: Final = "55P03"  # lock_not_available: `lock_timeout` expired → 503 + Retry-After

_engine: AsyncEngine | None = None


def create_engine(
    url: str,
    *,
    pool_size: int = 10,
    max_overflow: int = 10,
    server_settings: Mapping[str, str] | None = None,
) -> AsyncEngine:
    """`server_settings`: GUCs sent when each connection starts (asyncpg), e.g. the engine's lock session."""
    return create_async_engine(
        url,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_pre_ping=True,
        isolation_level="READ COMMITTED",
        hide_parameters=True,  # rule 11: bound values (MSISDNs, names) never appear in error messages or logs
        connect_args={"server_settings": dict(server_settings)} if server_settings else {},
    )


def get_engine() -> AsyncEngine:
    """The process-wide engine for the app role (`DATABASE_URL`), created on first use."""
    global _engine
    if _engine is None:
        _engine = create_engine(get_settings().database_url)
    return _engine


async def dispose_engine() -> None:
    global _engine
    if _engine is not None:
        await _engine.dispose()
        _engine = None


@asynccontextmanager
async def tx(
    engine: AsyncEngine | None = None, *, lock_timeout_ms: int = LOCK_TIMEOUT_MS
) -> AsyncIterator[AsyncConnection]:
    """A READ COMMITTED transaction: commits on normal exit, rolls back on any exception. `lock_timeout_ms`
    bounds every lock wait in it (2 s by default; `LIFECYCLE_LOCK_TIMEOUT_MS` for drop lifecycle changes)."""
    if type(lock_timeout_ms) is not int or not 1 <= lock_timeout_ms <= 60_000:
        raise ValueError("lock_timeout_ms must be an int between 1 and 60000")
    async with (engine or get_engine()).begin() as conn:
        await conn.execute(text(f"SET LOCAL lock_timeout = '{lock_timeout_ms}ms'"))
        yield conn


@asynccontextmanager
async def snapshot(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    """A REPEATABLE READ, READ ONLY transaction: one consistent view across all queries."""
    async with engine.connect() as conn:
        conn = await conn.execution_options(isolation_level="REPEATABLE READ")
        async with conn.begin():
            await conn.execute(text("SET TRANSACTION READ ONLY"))
            yield conn


def engine_of(conn: HTTPConnection) -> AsyncEngine:
    """The app role engine the API process built at startup (`app.state.engine`; tests inject their own)."""
    engine = getattr(conn.app.state, "engine", None)
    if not isinstance(engine, AsyncEngine):
        raise RuntimeError("app.state.engine is not set (create_app lifespan not run?)")
    return engine


def _driver_attr(exc: BaseException, name: str) -> str | None:
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        value = getattr(current, name, None)
        if isinstance(value, str):
            return value
        current = getattr(current, "orig", None) or current.__cause__
    return None


def sqlstate_of(exc: BaseException) -> str | None:
    """The PostgreSQL SQLSTATE behind a SQLAlchemy/asyncpg error, if any (walks `.orig` and `__cause__`)."""
    return _driver_attr(exc, "sqlstate")


def constraint_of(exc: BaseException) -> str | None:
    """The constraint name of an integrity error (safe to log: a schema name, never row data)."""
    return _driver_attr(exc, "constraint_name")


class DeploymentEnvMismatchError(RuntimeError):
    """The database's `deployment.env` (TEST_CREDIT guard) disagrees with this process's DROP_ENV."""


async def assert_deployment_env(conn: AsyncConnection, expected: str) -> None:
    """Refuse to run against a DB recorded for another environment (e.g. prod restored from staging)."""
    env = (await conn.execute(text("SELECT env FROM deployment"))).scalar_one_or_none()
    if env != expected:
        raise DeploymentEnvMismatchError(f"database deployment.env={env!r} but DROP_ENV={expected!r}")


async def db_now_ms(conn: AsyncConnection) -> datetime:
    """`db_now` floored to the millisecond: use it for every clock column (they are CHECKed ms-aligned)."""
    value = (await conn.execute(text("SELECT date_trunc('milliseconds', clock_timestamp())"))).scalar_one()
    if not isinstance(value, datetime) or value.tzinfo is None:  # pragma: no cover - asyncpg contract
        raise TypeError("clock_timestamp() did not return an aware datetime")
    return value


async def db_now(conn: AsyncConnection) -> datetime:
    """The database clock (`clock_timestamp()`, advances within a transaction). Aware UTC datetime."""
    value = (await conn.execute(text("SELECT clock_timestamp()"))).scalar_one()
    if not isinstance(value, datetime) or value.tzinfo is None:  # pragma: no cover - asyncpg contract
        raise TypeError("clock_timestamp() did not return an aware datetime")
    return value

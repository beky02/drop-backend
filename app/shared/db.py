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

import ssl
from collections.abc import AsyncIterator, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

import asyncpg
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from starlette.requests import HTTPConnection

from app.shared.config import get_settings

LOCK_TIMEOUT = "2s"  # a stuck lock surfaces as an error instead of a pile-up of waiting requests
LOCK_TIMEOUT_MS: Final = 2000
# B07 (B05 concurrency review L3): the engine's start / postpone / close and the admin pause / resume /
# cancel wait longer than a join (2 s). Since B09c a join before the start time waits at most 50 ms for its
# wallet while it holds `FOR SHARE`, and since B20a a join from the start time on, holding `FOR UPDATE`, never
# waits for it (NOWAIT, then a retry), so a busy wallet can't time them out.
LIFECYCLE_LOCK_TIMEOUT_MS: Final = 5000

# ADR-009: raised by the `require_feature_flag()` trigger (migration 0002) when a paid insert meets an OFF
# flag. Callers map it to `FLAG_OFF`; `app.shared.errors` maps any that slip through. The kill switch relies
# on READ COMMITTED (`tx()`): each statement sees the latest committed flag. A REPEATABLE READ money
# transaction would see the flag as of its first statement, so never move money inside `snapshot()`.
FLAG_OFF_SQLSTATE: Final = "DRF01"
LOCK_TIMEOUT_SQLSTATE: Final = "55P03"  # lock_not_available: `lock_timeout` expired → 503 + Retry-After

# B12 D5 (contract 0.12.2): the server is shutting down or starting up, full, or a standby (writes refused),
# or the connection failed. The statement that got one of these did nothing.
UNAVAILABLE_SQLSTATES: Final = frozenset(
    {
        "57P01",  # admin_shutdown: the backend was terminated (a failover, a restart)
        "57P02",  # crash_shutdown
        "57P03",  # cannot_connect_now: the server is starting up or shutting down
        "25006",  # read_only_sql_transaction: connected to a standby (a replica, or a demoted primary)
        "53300",  # too_many_connections
        "08000",  # connection_exception
        "08001",  # sqlclient_unable_to_establish_sqlconnection
        "08003",  # connection_does_not_exist
        "08004",  # sqlserver_rejected_establishment_of_sqlconnection
        "08006",  # connection_failure
    }
)
# of those, the ones that end the connection itself (a COMMIT that meets one may have committed)
_CONNECTION_ENDED: Final = frozenset({"57P01", "57P02", "08000", "08003", "08006"})
# the server's answers to a connect that mean "not now", not "you're wrong" (a bad password is the latter)
_CONNECT_REFUSED: Final = frozenset({"57P01", "57P02", "57P03", "53300", "08000", "08001", "08004", "08006"})


class DatabaseUnreachableError(ConnectionError):
    """Connecting to the database failed: refused, reset, unreachable, a DNS or TLS failure, the connect
    timeout, or a server starting up, shutting down or full. Only `create_engine`'s connect raises it, so a
    503 is never given for anyone else's network error (B12 reviews: classify by where, not by type)."""


class CommitOutcomeUnknownError(Exception):
    """The connection was lost while COMMIT was in flight, so the transaction may or may not have committed.
    The API answers 500, never 503 (contract 0.12.2): a retry with the same Idempotency-Key gets the stored
    answer if it did commit. `tx()` raises it from the driver's error."""


# B12 D5: whether a `tx()` committed during this request. The API opens a scope per request (`commit_scope`),
# so a 503 can keep its promise that the request changed nothing. The scope holds a mutable flag: a child task
# copies the context, so a commit there is still seen by the request (B12 review).
@dataclass
class _Scope:
    """One request's commit flags: a mutable holder, so a `tx()` in a task the request started reports
    here."""

    committed: bool = False  # a `tx()` of this request has committed
    busy_after_commit: bool = False  # its route documents a 503 after a commit (`allow_busy_after_commit`)


_SCOPE: ContextVar[_Scope | None] = ContextVar("drop_db_scope", default=None)


def mark_committed() -> None:
    """`tx()` calls it once its COMMIT has returned (tests use it to stand in for one). Outside a scope (the
    engine, the worker) it does nothing."""
    scope = _SCOPE.get()
    if scope is not None:
        scope.committed = True


def committed_here() -> bool:
    """Whether a `tx()` committed in the current scope: in the API, during this request."""
    scope = _SCOPE.get()
    return scope is not None and scope.committed


def allow_busy_after_commit() -> None:
    """For a route whose contract says its 503 may come after part of it was saved (`POST /wallet/topups`: the
    order may be recorded; the payment webhook: the message may have been stored and applied): there a 503
    stays a 503 after a commit. Called at the top of the route, or (B16's code request) right before the one
    503 the contract documents, once its compensation has committed."""
    scope = _SCOPE.get()
    if scope is not None:
        scope.busy_after_commit = True


def busy_allowed() -> bool:
    """Whether this request may still answer 503 + `Retry-After`, which promises that nothing was changed
    (contract 0.12.2): nothing of it committed yet, or its route documents the exception. Else a 500, which
    says the change may or may not have been saved."""
    scope = _SCOPE.get()
    return scope is None or not scope.committed or scope.busy_after_commit


@contextmanager
def commit_scope() -> Iterator[None]:
    """One request's `committed_here()`: False at the start, and the caller's own scope back afterwards (an
    in-process client runs every request in the caller's context)."""
    token = _SCOPE.set(_Scope())
    try:
        yield
    finally:
        _SCOPE.reset(token)


def unavailable(exc: BaseException) -> bool:
    """Whether `exc` says the database couldn't be reached or couldn't take the work (B12 D5): a refused, lost
    or timed-out connection, a full pool, a server shutting down or starting up, too many connections, or a
    standby. The statement that raised it did nothing. A COMMIT lost on the way is
    `CommitOutcomeUnknownError`, never "unavailable": it may have committed."""
    if isinstance(exc, (PoolTimeoutError, DatabaseUnreachableError)):
        return True
    if isinstance(exc, DBAPIError):
        return exc.connection_invalidated or sqlstate_of(exc) in UNAVAILABLE_SQLSTATES
    return False  # a bare network error is someone else's (an adapter's): never this promise


def _connection_ended(exc: BaseException) -> bool:
    """At COMMIT: whether the connection went away under it. Any OSError counts: the COMMIT may have left."""
    if isinstance(exc, DBAPIError):
        return exc.connection_invalidated or sqlstate_of(exc) in _CONNECTION_ENDED
    return isinstance(exc, OSError)


async def _connect_or_unreachable(*args: Any, **kwargs: Any) -> Any:
    """asyncpg's connect as SQLAlchemy's asyncpg dialect calls it (`async_creator_fn`): with the URL as the
    dialect parses it (several hosts, the query) and the adapter's own options (`prepared_statement_*`) taken
    out. A failure to reach the server comes out as `DatabaseUnreachableError` (B12 D5: a 503). A certificate
    the client refuses is configuration, not an outage: it stays an error (a 500, which reaches Sentry)."""
    try:
        return await asyncpg.connect(*args, **kwargs)
    except ssl.SSLCertVerificationError:
        raise
    except (OSError, TimeoutError) as exc:  # refused, reset, unreachable, DNS, TLS EOF, "Multiple exceptions"
        raise DatabaseUnreachableError(type(exc).__name__) from exc
    except asyncpg.PostgresError as exc:
        if getattr(exc, "sqlstate", None) in _CONNECT_REFUSED:
            raise DatabaseUnreachableError(type(exc).__name__) from exc
        raise


def connect_args(
    server_settings: Mapping[str, str] | None, timeout_s: float, command_timeout_s: float | None = None
) -> dict[str, Any]:
    """What `create_engine` adds to the URL's own arguments: the marking connect, its timeout (asyncpg's
    `timeout`), the session's settings, and asyncpg's `command_timeout` when given (B30: the client's bound on
    every statement and protocol wait: a ROLLBACK, a cancel's acknowledgement, a close)."""
    args: dict[str, Any] = {"async_creator_fn": _connect_or_unreachable, "timeout": timeout_s}
    if server_settings:
        args["server_settings"] = dict(server_settings)
    if command_timeout_s is not None:
        args["command_timeout"] = command_timeout_s
    return args


_engine: AsyncEngine | None = None


def create_engine(
    url: str,
    *,
    pool_size: int = 10,
    max_overflow: int = 10,
    pool_timeout: float = 30.0,
    connect_timeout: float = 10.0,
    server_settings: Mapping[str, str] | None = None,
    command_timeout: float | None = None,
) -> AsyncEngine:
    """`server_settings`: GUCs sent when each connection starts (asyncpg), e.g. the engine's lock session.
    `pool_timeout`: how long a checkout waits for a free connection; `connect_timeout`: how long opening one
    may take (B12: the API uses `DB_POOL_TIMEOUT_S` and `DB_CONNECT_TIMEOUT_S`, so a dead database is a
    prompt 503). `command_timeout`: asyncpg's client-side bound on each statement, ping, ROLLBACK and close
    (None: none; the gateway sets it, B30: a connection the server never answers otherwise hangs them).
    Connect failures come out as `DatabaseUnreachableError`."""
    return create_async_engine(
        url,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=pool_timeout,
        pool_pre_ping=True,
        isolation_level="READ COMMITTED",
        hide_parameters=True,  # rule 11: bound values (MSISDNs, names) never appear in error messages or logs
        connect_args=connect_args(server_settings, connect_timeout, command_timeout),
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
    bounds every lock wait in it (2 s by default; `LIFECYCLE_LOCK_TIMEOUT_MS` for drop lifecycle changes).

    B12 D5: a connection lost during the COMMIT itself raises `CommitOutcomeUnknownError` (it may have
    committed). An error from the body comes out as it is, also when the rollback then fails because the
    connection is gone (the server ended that transaction with it): a rejection stays a rejection. A COMMIT
    that returned marks `committed_here()`."""
    if type(lock_timeout_ms) is not int or not 1 <= lock_timeout_ms <= 60_000:
        raise ValueError("lock_timeout_ms must be an int between 1 and 60000")
    async with (engine or get_engine()).connect() as conn:
        trans = await conn.begin()
        try:
            await conn.execute(text(f"SET LOCAL lock_timeout = '{lock_timeout_ms}ms'"))
            yield conn
        except BaseException:
            try:
                await trans.rollback()
            except (DBAPIError, OSError) as lost:
                if not _connection_ended(lost):
                    raise
            raise  # the body's error
        try:
            await trans.commit()
        except (DBAPIError, OSError) as exc:
            if _connection_ended(exc):
                raise CommitOutcomeUnknownError("the connection was lost during COMMIT") from exc
            raise
    mark_committed()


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

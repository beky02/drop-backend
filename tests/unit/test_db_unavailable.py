"""B12 D5: a request that can't reach the database answers 503 + `Retry-After`, never 500 (contract 0.12.2).

The rule behind every 503 stays true: nothing was changed. So a database error counts as "unavailable" only
when no `tx()` committed earlier in the same request (`db.committed_here()`), and a connection lost during the
COMMIT itself is `CommitOutcomeUnknownError`: its outcome is unknown, so it stays a 500.
"""

from __future__ import annotations

import asyncio
import errno
import re
import socket
import ssl
from collections.abc import Callable
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import pytest
import sqlalchemy.exc as sa_exc
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from app.shared import db
from app.shared.config import Settings
from app.shared.errors import ErrorCode, ProblemError, install_problem_handlers, safe_error_fields

PHONE = "+251912345678"


class _DriverError(Exception):
    """Stands in for asyncpg's error: SQLAlchemy keeps it as `.orig`, and `sqlstate_of` reads `.sqlstate`."""

    def __init__(self, sqlstate: str | None) -> None:
        super().__init__(f"driver text with {PHONE}")
        self.sqlstate = sqlstate


def _dbapi(sqlstate: str | None = None, *, invalidated: bool = False) -> sa_exc.DBAPIError:
    return sa_exc.DBAPIError("SELECT 1", {}, _DriverError(sqlstate), connection_invalidated=invalidated)


# factories: each test gets its own exception
UNAVAILABLE: dict[str, Callable[[], BaseException]] = {
    "pool_timeout": lambda: sa_exc.TimeoutError(f"QueuePool limit of size 1 overflow 0 reached {PHONE}"),
    "connect_refused": lambda: db.DatabaseUnreachableError("ConnectionRefusedError"),
    "connect_timeout": lambda: db.DatabaseUnreachableError("TimeoutError"),
    "invalidated": lambda: _dbapi(invalidated=True),
    "admin_shutdown_57P01": lambda: _dbapi("57P01"),
    "crash_shutdown_57P02": lambda: _dbapi("57P02"),
    "cannot_connect_now_57P03": lambda: _dbapi("57P03"),
    "read_only_standby_25006": lambda: _dbapi("25006"),
    "too_many_connections_53300": lambda: _dbapi("53300"),
    "connection_exception_08000": lambda: _dbapi("08000"),
    "client_cannot_connect_08001": lambda: _dbapi("08001"),
    "connection_does_not_exist_08003": lambda: _dbapi("08003"),
    "server_rejected_08004": lambda: _dbapi("08004"),
    "connection_failure_08006": lambda: _dbapi("08006"),
}

NOT_UNAVAILABLE: dict[str, Callable[[], BaseException]] = {
    # B12 reviews: a bare network error isn't the database's (it may come after an adapter's side effect)
    "refused_elsewhere": lambda: ConnectionRefusedError(61, f"Connect call failed {PHONE}"),
    "reset_elsewhere": lambda: ConnectionResetError(54, "Connection reset by peer"),
    "dns_elsewhere": lambda: socket.gaierror(8, "nodename nor servname provided"),
    "timeout_elsewhere": lambda: TimeoutError(),
    "permission": lambda: PermissionError(13, "Permission denied"),
    "missing_file": lambda: FileNotFoundError(2, "No such file"),
    "unique_violation": lambda: _dbapi("23505"),
    "no_sqlstate": lambda: _dbapi(None),
    "commit_outcome_unknown": lambda: db.CommitOutcomeUnknownError(),
}


def _app(raise_this: Callable[[], BaseException]) -> FastAPI:
    app = FastAPI()
    install_problem_handlers(app)

    @app.get("/fail")
    async def fail() -> None:
        raise raise_this()

    @app.get("/fail-after-commit")
    async def fail_after_commit() -> None:
        db.mark_committed()  # what `tx()` does after a COMMIT returns
        raise raise_this()

    @app.get("/commit")
    async def commit() -> dict[str, bool]:
        db.mark_committed()
        return {"committed": db.committed_here()}

    @app.get("/flag")
    async def flag() -> dict[str, bool]:
        return {"committed": db.committed_here()}

    return app


def _problem_validator(contract: dict[str, Any]) -> Draft202012Validator:
    return Draft202012Validator(
        {"$ref": "#/components/schemas/Problem", "components": contract["components"]}
    )


@pytest.mark.parametrize("name", sorted(UNAVAILABLE))
def test_unavailable_is_classified(name: str) -> None:
    assert db.unavailable(UNAVAILABLE[name]())


@pytest.mark.parametrize("name", sorted(NOT_UNAVAILABLE))
def test_other_errors_are_not_unavailable(name: str) -> None:
    assert not db.unavailable(NOT_UNAVAILABLE[name]())


@pytest.mark.parametrize("name", sorted(UNAVAILABLE))
def test_unavailable_answers_503_retry_after(name: str, contract: dict[str, Any]) -> None:
    with TestClient(_app(UNAVAILABLE[name]), raise_server_exceptions=False) as client:
        r = client.get("/fail")
    assert r.status_code == 503
    assert r.headers["retry-after"] == "1"
    assert r.headers["content-type"] == "application/problem+json"
    body = r.json()
    _problem_validator(contract).validate(body)
    assert body["code"] == "INTERNAL"
    assert "251912345678" not in r.text and "driver text" not in r.text


@pytest.mark.parametrize("name", sorted(NOT_UNAVAILABLE))
def test_other_errors_answer_500(name: str) -> None:
    assert isinstance(
        NOT_UNAVAILABLE[name](), BaseException
    )  # the error itself exists, not an AttributeError
    with TestClient(_app(NOT_UNAVAILABLE[name]), raise_server_exceptions=False) as client:
        r = client.get("/fail")
    assert r.status_code == 500
    assert "retry-after" not in r.headers
    assert r.json()["code"] == "INTERNAL"
    assert "251912345678" not in r.text


@pytest.mark.parametrize("name", sorted(UNAVAILABLE))
def test_after_a_commit_in_the_request_it_is_500(name: str) -> None:
    """A 503 promises that nothing was changed: once a transaction of this request committed, it can't."""
    with TestClient(_app(UNAVAILABLE[name]), raise_server_exceptions=False) as client:
        before = client.get("/fail")
        after = client.get("/fail-after-commit")
    assert before.status_code == 503
    assert after.status_code == 500
    assert "retry-after" not in after.headers


def test_a_commit_does_not_leak_into_the_next_request() -> None:
    """In-process clients (httpx's ASGI transport) run every request in the caller's context: the flag is
    reset per request, not left to a new task's copy."""
    with TestClient(_app(UNAVAILABLE["connect_refused"]), raise_server_exceptions=False) as client:
        assert client.get("/commit").json() == {"committed": True}
        assert client.get("/flag").json() == {"committed": False}
        assert client.get("/fail").status_code == 503


def test_lock_timeout_and_flag_off_unchanged() -> None:
    with TestClient(_app(lambda: _dbapi("55P03")), raise_server_exceptions=False) as client:
        r = client.get("/fail")
    assert (r.status_code, r.headers.get("retry-after")) == (503, "1")
    with TestClient(_app(lambda: _dbapi("DRF01")), raise_server_exceptions=False) as client:
        r = client.get("/fail")
    assert (r.status_code, r.json()["code"]) == (409, "FLAG_OFF")


def test_pool_timeout_setting() -> None:
    assert Settings(_env_file=None).db_pool_timeout_s == 2.0
    for bad in (0, -1, 31):
        with pytest.raises(ValueError, match="db_pool_timeout_s"):
            Settings(_env_file=None, db_pool_timeout_s=bad)


def test_the_api_engine_bounds_its_pool_wait() -> None:
    from app.entrypoints.api import api_engine

    settings = Settings(_env_file=None, db_pool_timeout_s=1.5)
    engine = api_engine(settings)
    try:
        assert engine.pool.timeout() == 1.5  # type: ignore[attr-defined]  # QueuePool
    finally:
        engine.sync_engine.dispose()


# ------------------------------------------------------------------ B12 review fixes
def _scoped_app() -> FastAPI:
    app = FastAPI()
    install_problem_handlers(app)

    @app.get("/commit")
    async def commit() -> dict[str, bool]:
        db.mark_committed()
        return {"committed": db.committed_here()}

    @app.get("/flag")
    async def flag() -> dict[str, bool]:
        return {"committed": db.committed_here()}

    @app.get("/child-commit-then-unreachable")
    async def child() -> None:
        async def commits() -> None:
            db.mark_committed()

        await asyncio.create_task(commits())  # a child task copies the context: its commit still counts
        raise db.DatabaseUnreachableError("ConnectionRefusedError")

    @app.get("/lock-timeout-after-commit")
    async def lock_timeout() -> None:
        db.mark_committed()
        raise _dbapi("55P03")

    @app.get("/busy-problem-after-commit")
    async def busy_problem() -> None:  # a cap or a wallet held elsewhere, after a commit
        db.mark_committed()
        raise ProblemError(ErrorCode.INTERNAL, 503, retry_after=1)

    @app.get("/documented/{what}")
    async def documented(what: str) -> None:  # a route like POST /wallet/topups or the payment webhook
        db.allow_busy_after_commit()
        db.mark_committed()
        if what == "lock-timeout":
            raise _dbapi("55P03")
        if what == "unreachable":
            raise db.DatabaseUnreachableError("ConnectionRefusedError")
        raise ProblemError(ErrorCode.INTERNAL, 503, retry_after=1)

    return app


async def test_the_flag_is_per_request_in_one_task() -> None:
    """httpx's ASGI transport runs every request in the caller's task and context: the scope, not a fresh
    task, keeps one request's commit from the next (B12 review L7)."""
    transport = httpx.ASGITransport(app=_scoped_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        assert (await client.get("/commit")).json() == {"committed": True}
        assert (await client.get("/flag")).json() == {"committed": False}
        assert db.committed_here() is False  # nothing leaked into the caller either


def test_a_commit_in_a_child_task_counts() -> None:
    with TestClient(_scoped_app(), raise_server_exceptions=False) as client:
        r = client.get("/child-commit-then-unreachable")
    assert r.status_code == 500  # not 503: something committed


def test_a_lock_timeout_after_a_commit_is_500() -> None:
    """B12 reviews: every 503 the database causes keeps the promise, the lock timeout's too."""
    with TestClient(_scoped_app(), raise_server_exceptions=False) as client:
        r = client.get("/lock-timeout-after-commit")
    assert r.status_code == 500
    assert "retry-after" not in r.headers


def test_an_explicit_503_after_a_commit_is_500() -> None:
    """B12 money review F7: a 503 raised as a problem (a cap, a wallet held elsewhere) keeps the promise
    too."""
    with TestClient(_scoped_app(), raise_server_exceptions=False) as client:
        r = client.get("/busy-problem-after-commit")
    assert r.status_code == 500
    assert "retry-after" not in r.headers


@pytest.mark.parametrize("what", ["lock-timeout", "unreachable", "problem"])
def test_a_route_that_documents_a_503_after_a_commit_keeps_it(what: str) -> None:
    """Top-ups and the payment webhook: their contract says a 503 may follow a recorded order or a stored
    message, so there every 503 stays a 503 (`db.allow_busy_after_commit()`)."""
    with TestClient(_scoped_app(), raise_server_exceptions=False) as client:
        r = client.get(f"/documented/{what}")
    assert r.status_code == 503
    assert r.headers["retry-after"] == "1"


def test_the_documenting_routes_opt_in() -> None:
    """The routes whose contract documents a 503 after a commit, and only those, call the opt-in (B16: the
    code request, once its SMS couldn't be handed over)."""
    root = Path(__file__).resolve().parents[2] / "app"
    call = re.compile(r"^\s*(db\.)?allow_busy_after_commit\(\)", re.M)
    calls = {
        str(path.relative_to(root)): len(call.findall(path.read_text(encoding="utf-8")))
        for path in root.rglob("*.py")
    }
    assert {path: n for path, n in calls.items() if n} == {
        "modules/topups/router.py": 2,
        "modules/auth/otp.py": 1,
    }


def test_outside_a_scope_nothing_is_marked() -> None:
    db.mark_committed()  # the engine and the worker: no request, no flag
    assert db.committed_here() is False


@pytest.mark.parametrize(
    "error",
    [
        ConnectionRefusedError(61, "Connect call failed"),
        OSError("Multiple exceptions: [Errno 61] ..., [Errno 61] ..."),  # localhost on IPv6 and IPv4
        OSError(errno.EHOSTUNREACH, "No route to host"),
        OSError(errno.ENETUNREACH, "Network is unreachable"),
        OSError(errno.EADDRNOTAVAIL, "Can't assign requested address"),
        ssl.SSLEOFError(8, "EOF occurred in violation of protocol"),
        socket.gaierror(8, "nodename nor servname provided"),
        TimeoutError(),
    ],
)
async def test_the_connector_marks_what_reaching_the_database_failed_on(
    monkeypatch: pytest.MonkeyPatch, error: BaseException
) -> None:
    async def fails(*_: Any, **__: Any) -> None:
        raise error

    monkeypatch.setattr(asyncpg, "connect", fails)
    with pytest.raises(db.DatabaseUnreachableError) as caught:
        await db._connect_or_unreachable(host="localhost", port=1)
    assert caught.value.__cause__ is error
    assert db.unavailable(caught.value)


@pytest.mark.parametrize(
    ("name", "unreachable"),
    [("CannotConnectNowError", True), ("TooManyConnectionsError", True), ("InvalidPasswordError", False)],
)
async def test_the_connector_tells_not_now_from_you_are_wrong(
    monkeypatch: pytest.MonkeyPatch, name: str, unreachable: bool
) -> None:
    """57P03 and 53300 are "not now" (503); a bad password is a mistake to fix, not to retry (500)."""
    error = getattr(asyncpg.exceptions, name)("the server said no")

    async def fails(*_: Any, **__: Any) -> None:
        raise error

    monkeypatch.setattr(asyncpg, "connect", fails)
    with pytest.raises(BaseException) as caught:
        await db._connect_or_unreachable(host="localhost", port=1)
    assert isinstance(caught.value, db.DatabaseUnreachableError) is unreachable
    assert db.unavailable(caught.value) is unreachable


async def test_a_certificate_the_client_refuses_is_not_an_outage(monkeypatch: pytest.MonkeyPatch) -> None:
    """B12 re-reviews: a CA bundle that doesn't fit after a rotation would otherwise be a 503 retried forever
    with no alert. It stays an error: a 500, which reaches Sentry."""
    error = ssl.SSLCertVerificationError(1, "certificate verify failed")

    async def fails(*_: Any, **__: Any) -> None:
        raise error

    monkeypatch.setattr(asyncpg, "connect", fails)
    with pytest.raises(ssl.SSLCertVerificationError):
        await db._connect_or_unreachable(host="db.internal", ssl="verify-full")
    assert not db.unavailable(error)


class _SeenError(Exception):
    """Raised by the stand-in connect once it has seen its arguments."""


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "postgresql+asyncpg://drop_app:s%40cret@db.internal:6543/drop?ssl=require",
            {"host": "db.internal", "port": 6543, "user": "drop_app", "password": "s@cret", "ssl": "require"},
        ),
        (  # several hosts: asyncpg tries each (the old connector passed them on as one host name)
            "postgresql+asyncpg://drop_app:pw@/drop?host=pg-a:5432&host=pg-b:5433",
            {"host": ["pg-a", "pg-b"], "port": [5432, 5433], "user": "drop_app", "password": "pw"},
        ),
        (  # an option of SQLAlchemy's adapter, not asyncpg's: taken out before asyncpg sees it
            "postgresql+asyncpg://drop_app:pw@db.internal/drop?prepared_statement_cache_size=0",
            {"host": "db.internal", "user": "drop_app", "password": "pw"},
        ),
    ],
)
async def test_the_engine_connects_with_the_dialects_reading_of_the_url(
    monkeypatch: pytest.MonkeyPatch, url: str, expected: dict[str, Any]
) -> None:
    """B12 re-reviews: the URL is SQLAlchemy's to parse (`async_creator_fn`), so a URL that works with the
    dialect works here; the engine only adds the connect timeout and the session's settings."""
    seen: dict[str, Any] = {}

    async def connect(*args: Any, **kwargs: Any) -> None:
        seen.update(kwargs, args=args)
        raise _SeenError

    monkeypatch.setattr(asyncpg, "connect", connect)
    engine = db.create_engine(url, server_settings={"application_name": "x"}, connect_timeout=1.5)
    try:
        with pytest.raises(_SeenError):
            async with engine.connect():
                pass
    finally:
        await engine.dispose()
    assert seen == {
        **expected,
        "database": "drop",
        "server_settings": {"application_name": "x"},
        "timeout": 1.5,
        "args": (),
    }


def test_the_log_names_what_an_unreachable_database_wrapped() -> None:
    """B12 security re-review L8: a type name (safe to log, rule 11), so a refused connection and a DNS
    failure read differently in `db_unavailable`."""
    try:
        try:
            raise socket.gaierror(8, "nodename nor servname provided")
        except OSError as exc:
            raise db.DatabaseUnreachableError("gaierror") from exc
    except db.DatabaseUnreachableError as wrapped:
        fields = safe_error_fields(wrapped)
    assert (fields["exc_type"], fields["cause"]) == ("DatabaseUnreachableError", "gaierror")
    assert safe_error_fields(ValueError())["cause"] is None


def test_the_connect_timeout_setting() -> None:
    assert Settings(_env_file=None).db_connect_timeout_s == 2.0
    with pytest.raises(ValueError, match="db_connect_timeout_s"):
        Settings(_env_file=None, db_connect_timeout_s=0)

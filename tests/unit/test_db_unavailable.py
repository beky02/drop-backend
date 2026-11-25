"""B12 D5: a request that can't reach the database answers 503 + `Retry-After`, never 500 (contract 0.12.2).

The rule behind every 503 stays true: nothing was changed. So a database error counts as "unavailable" only
when no `tx()` committed earlier in the same request (`db.committed_here()`), and a connection lost during the
COMMIT itself is `CommitOutcomeUnknownError`: its outcome is unknown, so it stays a 500.
"""

from __future__ import annotations

import socket
from collections.abc import Callable
from typing import Any

import pytest
import sqlalchemy.exc as sa_exc
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from app.shared import db
from app.shared.config import Settings
from app.shared.errors import install_problem_handlers

PHONE = "+251912345678"


class _DriverError(Exception):
    """Stands in for asyncpg's error: SQLAlchemy keeps it as `.orig`, and `sqlstate_of` reads `.sqlstate`."""

    def __init__(self, sqlstate: str | None) -> None:
        super().__init__(f"driver text with {PHONE}")
        self.sqlstate = sqlstate


def _dbapi(sqlstate: str | None = None, *, invalidated: bool = False) -> sa_exc.DBAPIError:
    return sa_exc.DBAPIError("SELECT 1", {}, _DriverError(sqlstate), connection_invalidated=invalidated)


# factories, so this module imports before the code it tests exists (tests first, strict xfail)
UNAVAILABLE: dict[str, Callable[[], BaseException]] = {
    "pool_timeout": lambda: sa_exc.TimeoutError(f"QueuePool limit of size 1 overflow 0 reached {PHONE}"),
    "refused": lambda: ConnectionRefusedError(61, f"Connect call failed {PHONE}"),
    "reset": lambda: ConnectionResetError(54, "Connection reset by peer"),
    "dns": lambda: socket.gaierror(8, "nodename nor servname provided"),
    "connect_timeout": lambda: TimeoutError(),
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
    "permission": lambda: PermissionError(13, "Permission denied"),
    "missing_file": lambda: FileNotFoundError(2, "No such file"),
    "unique_violation": lambda: _dbapi("23505"),
    "no_sqlstate": lambda: _dbapi(None),
    "commit_outcome_unknown": lambda: db.CommitOutcomeUnknownError(),
}
TODO = pytest.mark.xfail(strict=True, reason="B12 D5: not built yet")
# the cases that already answer 500 today: regression guards, they pass before and after D5
ALREADY_500 = ("permission", "missing_file", "unique_violation", "no_sqlstate")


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


@TODO
@pytest.mark.parametrize("name", sorted(UNAVAILABLE))
def test_unavailable_is_classified(name: str) -> None:
    assert db.unavailable(UNAVAILABLE[name]())


@TODO
@pytest.mark.parametrize("name", sorted(NOT_UNAVAILABLE))
def test_other_errors_are_not_unavailable(name: str) -> None:
    assert not db.unavailable(NOT_UNAVAILABLE[name]())


@TODO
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


@pytest.mark.parametrize(
    "name", [n if n in ALREADY_500 else pytest.param(n, marks=TODO) for n in sorted(NOT_UNAVAILABLE)]
)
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


@TODO
@pytest.mark.parametrize("name", sorted(UNAVAILABLE))
def test_after_a_commit_in_the_request_it_is_500(name: str) -> None:
    """A 503 promises that nothing was changed: once a transaction of this request committed, it can't."""
    with TestClient(_app(UNAVAILABLE[name]), raise_server_exceptions=False) as client:
        before = client.get("/fail")
        after = client.get("/fail-after-commit")
    assert before.status_code == 503
    assert after.status_code == 500
    assert "retry-after" not in after.headers


@TODO
def test_a_commit_does_not_leak_into_the_next_request() -> None:
    """In-process clients (httpx's ASGI transport) run every request in the caller's context: the flag is
    reset per request, not left to a new task's copy."""
    with TestClient(_app(UNAVAILABLE["refused"]), raise_server_exceptions=False) as client:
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


@TODO
def test_pool_timeout_setting() -> None:
    assert Settings(_env_file=None).db_pool_timeout_s == 2.0
    for bad in (0, -1, 31):
        with pytest.raises(ValueError, match="db_pool_timeout_s"):
            Settings(_env_file=None, db_pool_timeout_s=bad)


@TODO
def test_the_api_engine_bounds_its_pool_wait() -> None:
    from app.entrypoints.api import api_engine

    settings = Settings(_env_file=None, db_pool_timeout_s=1.5)
    engine = api_engine(settings)
    try:
        assert engine.pool.timeout() == 1.5  # type: ignore[attr-defined]  # QueuePool
    finally:
        engine.sync_engine.dispose()

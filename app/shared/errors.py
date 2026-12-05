"""`ProblemError` and handlers that render `application/problem+json`.

Shape: `contracts/openapi.yaml#/components/schemas/Problem`. `ErrorCode` mirrors the contract enum
exactly (tests/contract/test_contract_valid.py::test_error_codes_match_contract fails on drift).
"""

from __future__ import annotations

import traceback
from enum import StrEnum
from pathlib import Path
from typing import Any

import sentry_sdk
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.shared.db import (
    FLAG_OFF_SQLSTATE,
    LOCK_TIMEOUT_SQLSTATE,
    CommitOutcomeUnknownError,
    DatabaseUnreachableError,
    busy_allowed,
    commit_scope,
    constraint_of,
    sqlstate_of,
    unavailable,
)
from app.shared.logging import get_logger

PROBLEM_MEDIA_TYPE = "application/problem+json"
PROBLEM_BASE_URL = "https://drop.et/problems/"

log = get_logger(__name__)


class ErrorCode(StrEnum):
    UNAUTHENTICATED = "UNAUTHENTICATED"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    VALIDATION = "VALIDATION"
    RATE_LIMITED = "RATE_LIMITED"
    FLAG_OFF = "FLAG_OFF"
    NOT_LIVE = "NOT_LIVE"
    TOO_LATE = "TOO_LATE"
    NOT_REGISTERED = "NOT_REGISTERED"
    ALREADY_LEADING = "ALREADY_LEADING"
    NO_BIDS_LEFT = "NO_BIDS_LEFT"
    INSUFFICIENT_FUNDS = "INSUFFICIENT_FUNDS"
    LIMIT_REACHED_DAILY = "LIMIT_REACHED_DAILY"
    LIMIT_REACHED_MONTHLY = "LIMIT_REACHED_MONTHLY"
    ON_BREAK = "ON_BREAK"
    EXCLUDED = "EXCLUDED"
    FEE_CHANGED = "FEE_CHANGED"
    JOIN_CLOSED = "JOIN_CLOSED"
    ALREADY_JOINED = "ALREADY_JOINED"
    CANNOT_LEAVE_PAID = "CANNOT_LEAVE_PAID"
    BALANCE_CAP = "BALANCE_CAP"
    TOPUP_CLOSED_FINAL_PHASE = "TOPUP_CLOSED_FINAL_PHASE"
    LADDER_INVALID = "LADDER_INVALID"
    NEEDS_APPROVAL = "NEEDS_APPROVAL"
    CONSENT_REQUIRED = "CONSENT_REQUIRED"
    AGE_RESTRICTED = "AGE_RESTRICTED"
    INVALID_STATE = "INVALID_STATE"
    INTERNAL = "INTERNAL"
    CHANNEL_UNAVAILABLE = "CHANNEL_UNAVAILABLE"  # B16 (0.13.3)
    OTP_LOCKED = "OTP_LOCKED"
    INVALID_CODE = "INVALID_CODE"
    CODE_EXPIRED = "CODE_EXPIRED"
    SIGNUP_TOKEN_INVALID = "SIGNUP_TOKEN_INVALID"  # noqa: S105  # nosec B105 - an error code (B16c, 0.13.4)
    HANDLE_TAKEN = "HANDLE_TAKEN"
    HANDLE_INVALID = "HANDLE_INVALID"
    HANDLE_CHANGE_TOO_SOON = "HANDLE_CHANGE_TOO_SOON"  # B16e (0.13.8)
    HANDLE_LOCKED_LIVE = "HANDLE_LOCKED_LIVE"
    ENTRY_FEE_ACK_REQUIRED = "ENTRY_FEE_ACK_REQUIRED"  # B20b (0.13.18): the one-time tick
    NAME_REQUIRED = "NAME_REQUIRED"  # B23d (0.13.16): the claim's typed recipient name
    NAME_LOCKED = "NAME_LOCKED"
    ALREADY_VOTED = "ALREADY_VOTED"  # B34b (0.13.44): 409, one vote per player per poll
    POLL_CLOSED = "POLL_CLOSED"  # B34b: 410, closed by staff or past its `endsAt` by the database clock


def problem_type(code: ErrorCode) -> str:
    return PROBLEM_BASE_URL + code.value.lower().replace("_", "-")


def problem_title(code: ErrorCode) -> str:
    return code.value.replace("_", " ").capitalize()


class ProblemError(Exception):
    """Raise anywhere in a request to return a problem+json response.

    `extra` holds the contract's extension members in camelCase, e.g.
    `ProblemError("TOO_LATE", 409, lateByMs=400)` or
    `ProblemError("INSUFFICIENT_FUNDS", 409, shortfallSantim=150)` (409 per the contract, B03 plan K2).
    """

    def __init__(
        self,
        code: ErrorCode | str,
        status: int,
        detail: str | None = None,
        *,
        retry_after: int | None = None,
        close: bool = False,
        **extra: Any,
    ) -> None:
        self.code = ErrorCode(code)  # ValueError for codes not in the contract
        if not 400 <= status <= 599:
            raise ValueError(f"problem status must be 4xx/5xx, got {status}")
        reserved = {"type", "title", "status", "code", "detail"} & extra.keys()
        if reserved:
            raise ValueError(f"reserved problem members passed as extra: {sorted(reserved)}")
        self.status = status
        self.detail = detail
        self.extra = extra
        self.retry_after = retry_after  # seconds; sent as `Retry-After` (contract: 503 convention)
        self.close = close  # `Connection: close`: the request's body wasn't read to its end (B09d, S2-14)
        super().__init__(f"{self.code} ({status})")

    def body(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "type": problem_type(self.code),
            "title": problem_title(self.code),
            "status": self.status,
            "code": self.code.value,
        }
        if self.detail is not None:
            out["detail"] = self.detail
        out.update(self.extra)
        return out


def problem_response(err: ProblemError, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(err.body(), status_code=err.status, media_type=PROBLEM_MEDIA_TYPE, headers=headers)


_HTTP_STATUS_TO_CODE: dict[int, ErrorCode] = {
    401: ErrorCode.UNAUTHENTICATED,
    403: ErrorCode.FORBIDDEN,
    404: ErrorCode.NOT_FOUND,
    405: ErrorCode.NOT_FOUND,  # no such method on this path
    429: ErrorCode.RATE_LIMITED,
}


async def _handle_problem(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, ProblemError):  # registered only for ProblemError
        raise exc
    if exc.status == 503 and not busy_allowed():  # B12 (money review F7): the rule of `_busy` below
        return _internal(exc)
    headers: dict[str, str] = {}
    if exc.retry_after is not None:
        headers["Retry-After"] = str(exc.retry_after)
    if exc.close:
        headers["Connection"] = "close"
    return problem_response(exc, headers=headers or None)


async def _handle_validation(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):  # registered only for RequestValidationError
        raise exc
    # Never echo `input` back: it may contain PII or tokens.
    errors = [
        {"loc": list(e.get("loc", ())), "msg": str(e.get("msg", "")), "type": str(e.get("type", ""))}
        for e in exc.errors()
    ]
    err = ProblemError(ErrorCode.VALIDATION, 422, "Request validation failed", errors=errors)
    return problem_response(err)


async def _handle_http(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):  # registered only for StarletteHTTPException
        raise exc
    status = exc.status_code if 400 <= exc.status_code <= 599 else 500
    code = _HTTP_STATUS_TO_CODE.get(status, ErrorCode.INTERNAL if status >= 500 else ErrorCode.VALIDATION)
    detail = exc.detail if isinstance(exc.detail, str) else None
    return problem_response(ProblemError(code, status, detail), headers=getattr(exc, "headers", None))


def safe_error_fields(exc: BaseException) -> dict[str, Any]:
    """What may be logged about an unexpected error (rule 11): its type, the type of the error it wraps
    (`cause`: e.g. what a `DatabaseUnreachableError` couldn't get past, a refused connection or a DNS
    failure), SQLSTATE, constraint and where it happened. Never a message: driver errors carry row data
    ("Failing row contains (…)", "Key (…)=(…)") and validation errors carry inputs, which the phone-number
    redaction can't recognise as PII."""
    frames = traceback.extract_tb(exc.__traceback__)[-12:]
    cause = exc.__cause__
    return {
        "exc_type": type(exc).__name__,
        "cause": None if cause is None else type(cause).__name__,
        "sqlstate": sqlstate_of(exc),
        "constraint": constraint_of(exc),
        "frames": [f"{Path(f.filename).name}:{f.lineno} {f.name}" for f in frames],
    }


def _internal(exc: BaseException) -> JSONResponse:
    log.error("unhandled_exception", **safe_error_fields(exc))
    sentry_sdk.capture_exception(exc)  # a no-op without a DSN; messages are dropped by scrub_sentry_event
    return problem_response(ProblemError(ErrorCode.INTERNAL, 500))


def _busy() -> JSONResponse:
    return problem_response(
        ProblemError(ErrorCode.INTERNAL, 503, "busy, retry shortly"), headers={"Retry-After": "1"}
    )


def _shed(exc: BaseException, event: str) -> JSONResponse:
    """503 + `Retry-After` promises that nothing was changed (contract 0.12.2), so once a transaction of this
    request has committed it's a 500, unless its route documents a 503 after a commit
    (`db.allow_busy_after_commit()`: top-ups, the payment webhook). Every 503 goes through this rule."""
    if not busy_allowed():
        return _internal(exc)
    log.warning(event, **safe_error_fields(exc))
    return _busy()


def _unavailable(exc: BaseException) -> JSONResponse:
    """B12 D5: the database couldn't be reached or couldn't take the work."""
    return _shed(exc, "db_unavailable")


async def _handle_db(request: Request, exc: Exception) -> JSONResponse:
    """DB errors no caller mapped: ADR-009 flag refusal → 409 `FLAG_OFF`; a `lock_timeout` → 503 with
    `Retry-After` (safe to retry with the same Idempotency-Key: the transaction rolled back); a database that
    can't be reached → 503 too (B12 D5); else 500."""
    state = sqlstate_of(exc) if isinstance(exc, DBAPIError) else None
    if state == FLAG_OFF_SQLSTATE:
        return problem_response(ProblemError(ErrorCode.FLAG_OFF, 409))
    if state == LOCK_TIMEOUT_SQLSTATE:
        return _shed(exc, "db_busy")
    if unavailable(exc):
        return _unavailable(exc)
    return _internal(exc)


async def _handle_pool_timeout(_: Request, exc: Exception) -> JSONResponse:
    """Every connection of the pool busy for `DB_POOL_TIMEOUT_S` (B12 D5): shed the request."""
    return _unavailable(exc)


async def _handle_unreachable(_: Request, exc: Exception) -> JSONResponse:
    """The engine's connect couldn't reach the database (`DatabaseUnreachableError`, B12 D5). Any other
    network error is someone else's and stays a 500 (the `Exception` handler)."""
    return _unavailable(exc)


async def _handle_commit_unknown(_: Request, exc: Exception) -> JSONResponse:
    """B12 D5: a COMMIT whose connection was lost may have committed, so never a 503."""
    log.warning("db_commit_outcome_unknown", **safe_error_fields(exc))
    return _internal(exc)


async def _handle_unexpected(_: Request, exc: Exception) -> JSONResponse:
    return _internal(exc)


class UnhandledErrorMiddleware:
    """Turns any exception that escaped the handlers into a 500 problem response **without re-raising**.

    Starlette's `ServerErrorMiddleware` re-raises after answering, and uvicorn then logs the exception and its
    message through stdlib logging, outside our redaction. Here only `safe_error_fields` are logged.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        with commit_scope():  # B12 D5: `committed_here()` is this request's
            try:
                await self.app(scope, receive, tracking_send)
            except Exception as exc:
                response = _internal(exc)
                if not started:
                    await response(scope, receive, send)


def install_problem_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ProblemError, _handle_problem)
    app.add_exception_handler(RequestValidationError, _handle_validation)
    app.add_exception_handler(StarletteHTTPException, _handle_http)
    app.add_exception_handler(DBAPIError, _handle_db)
    app.add_exception_handler(PoolTimeoutError, _handle_pool_timeout)  # B12 D5
    app.add_exception_handler(DatabaseUnreachableError, _handle_unreachable)  # B12 D5
    app.add_exception_handler(CommitOutcomeUnknownError, _handle_commit_unknown)  # B12 D5
    app.add_exception_handler(Exception, _handle_unexpected)
    app.add_middleware(UnhandledErrorMiddleware)

"""`ProblemError` and handlers that render `application/problem+json`.

Shape: `contracts/openapi.yaml#/components/schemas/Problem`. `ErrorCode` mirrors the contract enum
exactly (tests/contract/test_contract_valid.py::test_error_codes_match_contract fails on drift).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.shared.db import FLAG_OFF_SQLSTATE, sqlstate_of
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
    INSUFFICIENT_REFUNDABLE = "INSUFFICIENT_REFUNDABLE"
    LADDER_INVALID = "LADDER_INVALID"
    NEEDS_APPROVAL = "NEEDS_APPROVAL"
    CONSENT_REQUIRED = "CONSENT_REQUIRED"
    AGE_RESTRICTED = "AGE_RESTRICTED"
    INTERNAL = "INTERNAL"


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
    return problem_response(exc)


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


async def _handle_db(request: Request, exc: Exception) -> JSONResponse:
    """ADR-009 safety net: a flag-trigger refusal that no caller mapped is still `FLAG_OFF`, never a 500."""
    if isinstance(exc, DBAPIError) and sqlstate_of(exc) == FLAG_OFF_SQLSTATE:
        return problem_response(ProblemError(ErrorCode.FLAG_OFF, 409))
    return await _handle_unexpected(request, exc)


async def _handle_unexpected(_: Request, exc: Exception) -> JSONResponse:
    log.error("unhandled_exception", exc_type=type(exc).__name__, exc_info=exc)
    return problem_response(ProblemError(ErrorCode.INTERNAL, 500))


def install_problem_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ProblemError, _handle_problem)
    app.add_exception_handler(RequestValidationError, _handle_validation)
    app.add_exception_handler(StarletteHTTPException, _handle_http)
    app.add_exception_handler(DBAPIError, _handle_db)
    app.add_exception_handler(Exception, _handle_unexpected)

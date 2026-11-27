"""`GET /drops/{dropId}/bids`, `GET /drops/{dropId}/result`, `GET /public/drops/{dropId}/log.csv`,
`GET /public/hash/daily/{date}` (B11, TDD §7.4, §8.1), `GET /winners` (B23a).

Public reads in one REPEATABLE READ, READ ONLY snapshot each. The result takes an optional session (like
`GET /drops`): with one it adds the caller's `mine` and `refundedSantim`; a header that doesn't verify is 401.
The log routes ignore any Authorization header. The bid log reads oldest first (`afterSeq`) or newest first
(`order=desc`, `beforeSeq`: B19b); mixing them is 422 before any connection is taken. `Cache-Control:
no-store` comes from the app's middleware (the contract's rule; caching the immutable ones is B12's). The two
log reads share a per-process cap (`PUBLIC_LOG_MAX_IN_FLIGHT`, over it 503): they never hold the pool
connections bids need, and a CSV is built after its connection is released, in a thread (security review S1).
`GET /winners` (public, the Winners tab) has a cap of its own, of the same size, so a rush on the tab never
503s the log (B23a security review MINOR 2), and a statement time limit.
"""

from __future__ import annotations

import asyncio
import re
from datetime import date
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Path, Query, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.exc import DBAPIError

from app.modules.auth.interface import OptionalUserDep
from app.modules.public_log import service
from app.shared.config import settings_of
from app.shared.db import engine_of, snapshot, sqlstate_of
from app.shared.errors import ErrorCode, ProblemError
from app.shared.json_body import JsonRoute
from app.shared.ratelimit import InFlightCap
from app.shared.schemas import DropIdPath

router = APIRouter(route_class=JsonRoute)

SEQ_MAX: Final = service.SEQ_MAX  # bigint
_DATE: Final = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _cap(request: Request) -> InFlightCap:
    cap = getattr(request.app.state, "public_log_in_flight", None)
    if not isinstance(cap, InFlightCap):
        raise RuntimeError("app.state.public_log_in_flight is not set")
    return cap


def _mixed(name: str, msg: str) -> ProblemError:
    return ProblemError(
        ErrorCode.VALIDATION,
        422,
        msg,
        errors=[{"loc": ["query", name], "msg": msg, "type": "page_order"}],
    )


def _newest_first(order: str, after_seq: int | None, before_seq: int | None) -> bool:
    """B19b (plan D2): `afterSeq` pages oldest first, `beforeSeq` newest first; any mix is 422, even an
    `afterSeq=0` sent with `order=desc` (a sent parameter is told from an absent one by its None default)."""
    newest = order == "desc"
    if newest and after_seq is not None:
        raise _mixed("afterSeq", "afterSeq is for order=asc; page order=desc with beforeSeq")
    if not newest and before_seq is not None:
        raise _mixed("beforeSeq", "beforeSeq needs order=desc")
    return newest


@router.get("/drops/{dropId}/bids", tags=["bids", "public"])
async def list_bids(
    request: Request,
    drop_id: DropIdPath,
    after_seq: Annotated[int | None, Query(alias="afterSeq", ge=0, le=SEQ_MAX)] = None,
    limit: Annotated[int, Query(ge=1, le=service.PAGE_MAX)] = 100,
    order: Annotated[Literal["asc", "desc"], Query()] = "asc",
    before_seq: Annotated[int | None, Query(alias="beforeSeq", ge=1, le=SEQ_MAX)] = None,
) -> JSONResponse:
    newest = _newest_first(order, after_seq, before_seq)
    async with _cap(request).slot(), snapshot(engine_of(request)) as conn:
        items = await service.bids_page(
            conn, drop_id, after_seq or 0, limit, newest_first=newest, before_seq=before_seq
        )
    return JSONResponse({"items": items})


@router.get("/drops/{dropId}/result", tags=["drops"])
async def get_result(request: Request, drop_id: DropIdPath, user: OptionalUserDep) -> JSONResponse:
    async with snapshot(engine_of(request)) as conn:
        body = await service.result(conn, drop_id, None if user is None else user.user_id)
    return JSONResponse(body)


@router.get("/public/drops/{dropId}/log.csv", tags=["public"])
async def log_csv(request: Request, drop_id: DropIdPath) -> Response:
    async with _cap(request).slot():
        async with snapshot(engine_of(request)) as conn:
            genesis, rows = await service.log_rows(conn, drop_id)
        body = await asyncio.to_thread(service.format_log_csv, genesis, rows)
    return Response(body, media_type="text/csv; charset=utf-8")


def _winners_cap(request: Request) -> InFlightCap:
    """`GET /winners`' own per-process cap, `PUBLIC_LOG_MAX_IN_FLIGHT` in size (no setting of its own), made
    on the first read: the app's startup (`app/entrypoints/api.py`, a perf path) doesn't change. No await
    between the check and the set, so two first reads can't make two caps."""
    cap = getattr(request.app.state, "winners_in_flight", None)
    if cap is None:
        cap = InFlightCap(settings_of(request).public_log_max_in_flight)
        request.app.state.winners_in_flight = cap
    if not isinstance(cap, InFlightCap):
        raise RuntimeError("app.state.winners_in_flight is not an InFlightCap")
    return cap


@router.get("/winners", tags=["winners"])
async def list_winners(
    request: Request,
    cursor: Annotated[str | None, Query(max_length=service.CURSOR_MAX_LEN)] = None,
    q: Annotated[str | None, Query(min_length=1, max_length=service.Q_MAX_LEN)] = None,
) -> JSONResponse:
    """B23a: public (no auth dependency, so any Authorization header is ignored). The cursor and `q` are read
    before a connection is taken. Over its cap, or past its statement time limit (security review MINOR 2:
    an unindexed sort, a `q` that matches nothing), 503 + `Retry-After: 1`: nothing was changed."""
    after = None if cursor is None else service.decode_winners_cursor(cursor)
    search = None if q is None else service.winners_search(q)
    try:
        async with _winners_cap(request).slot(), snapshot(engine_of(request)) as conn:
            body = await service.winners(conn, after=after, search=search)
    except DBAPIError as exc:
        if sqlstate_of(exc) != service.QUERY_CANCELED:
            raise
        raise ProblemError(ErrorCode.INTERNAL, 503, "busy, retry shortly", retry_after=1) from None
    return JSONResponse(body)


def _day(raw: str) -> date:
    """`YYYY-MM-DD` only (pydantic's `date` would also take a Unix timestamp)."""
    try:
        if not _DATE.fullmatch(raw):
            raise ValueError("not YYYY-MM-DD")
        return date.fromisoformat(raw)
    except ValueError:
        raise ProblemError(
            ErrorCode.VALIDATION,
            422,
            "date must be YYYY-MM-DD",
            errors=[{"loc": ["path", "date"], "msg": "must be a YYYY-MM-DD date", "type": "date_format"}],
        ) from None


@router.get("/public/hash/daily/{date}", tags=["public"])
async def daily_root(
    request: Request, day: Annotated[str, Path(alias="date", max_length=10)]
) -> JSONResponse:
    parsed = _day(day)
    async with snapshot(engine_of(request)) as conn:
        body = await service.daily_root_view(conn, parsed)
    return JSONResponse(body)

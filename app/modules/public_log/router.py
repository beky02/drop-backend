"""`GET /drops/{dropId}/bids`, `GET /drops/{dropId}/result`, `GET /public/drops/{dropId}/log.csv`,
`GET /public/hash/daily/{date}` (B11, TDD §7.4, §8.1), `GET /winners` (B23a).

Public reads in one REPEATABLE READ, READ ONLY snapshot each. The result takes an optional session (like
`GET /drops`): with one it adds the caller's `mine` and `refundedSantim`; a header that doesn't verify is 401.
B21b (ADR-019 §4): while a drop is LIVE or PAUSED its bid log is its players' (401 / 403), and `log.csv` is
409 until the drop ends; otherwise both ignore any Authorization header. The bid log's header is verified
before the snapshot (its session read on its own connection, given back first) and its answer kept: the drop's
status in the snapshot decides whether it counts. The bid log reads oldest first (`afterSeq`) or newest first
(`order=desc`, `beforeSeq`: B19b); mixing them is 422 before any connection is taken. `Cache-Control:
no-store` comes from the app's middleware (the contract's rule). Only an ended drop's page could ever be made
cacheable, decided from the snapshot's status, never a LIVE or PAUSED one: a player's page keyed on its URL
would reach outsiders (B21b security review NIT 2). B31 (contract 0.13.35): the result and `/winners` are
shared reads (`app/shared/shared_reads.py`: an anonymous 200 is `s-maxage` and this process keeps it N
seconds), except a body that shows a winner's mask or photo, which these routes answer `no-store` themselves
(plan D4: an opt-out hides it at once; the middleware keeps a route's own `Cache-Control`, the cache never
stores it). The two
log reads share a per-process cap (`PUBLIC_LOG_MAX_IN_FLIGHT`, over it 503): they never hold the pool
connections bids need, and a CSV is built after its connection is released, in a thread (security review S1).
`GET /winners` (public, the Winners tab) has a cap of its own, of the same size, so a rush on the tab never
503s the log (B23a security review MINOR 2), and a statement time limit.
`GET /share/{code}` (B23e) is the share page the share host's ingress serves as `/d/<code>`: HTML, never JSON
(`share_page`). Only a link-preview crawler's answer reads the database, under a cap of its own.
"""

from __future__ import annotations

import asyncio
import re
from datetime import date
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.exc import DBAPIError

from app.core.drop_codes import parse as parse_code
from app.modules.auth.interface import OptionalUserDep, bearer_scheme, current_user
from app.modules.drops.interface import ProductCategory
from app.modules.public_log import service, share_page
from app.shared.config import settings_of
from app.shared.db import engine_of, snapshot, sqlstate_of
from app.shared.errors import ErrorCode, ProblemError
from app.shared.json_body import JsonRoute
from app.shared.ratelimit import InFlightCap
from app.shared.schemas import DropIdPath

router = APIRouter(route_class=JsonRoute)

SEQ_MAX: Final = service.SEQ_MAX  # bigint
PRIVATE: Final = {"Cache-Control": "no-store"}  # B31 D4: kept by the API's response headers, never cached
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


async def _reader(request: Request, credentials: HTTPAuthorizationCredentials | None) -> service.Reader:
    """Who reads the bid log (B21b): None without an Authorization header, else the user its session names,
    or the problem it raised (401, 403 for an account that isn't active), kept: `service.check_reader` raises
    it only while the drop runs, so a bad header still reads a SCHEDULED or ended drop's log. Any header is
    checked, as `optional_user` does (`Basic …` and an empty `Bearer` are 401 while it counts)."""
    if "authorization" not in request.headers:
        return None
    try:
        return (await current_user(request, credentials)).user_id
    except ProblemError as problem:
        return problem


@router.get("/drops/{dropId}/bids", tags=["bids", "public"])
async def list_bids(
    request: Request,
    drop_id: DropIdPath,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    after_seq: Annotated[int | None, Query(alias="afterSeq", ge=0, le=SEQ_MAX)] = None,
    limit: Annotated[int, Query(ge=1, le=service.PAGE_MAX)] = 100,
    order: Annotated[Literal["asc", "desc"], Query()] = "asc",
    before_seq: Annotated[int | None, Query(alias="beforeSeq", ge=1, le=SEQ_MAX)] = None,
) -> JSONResponse:
    newest = _newest_first(order, after_seq, before_seq)
    async with _cap(request).slot():
        reader = await _reader(request, credentials)
        async with snapshot(engine_of(request)) as conn:
            items = await service.bids_page(
                conn,
                drop_id,
                after_seq or 0,
                limit,
                reader=reader,
                newest_first=newest,
                before_seq=before_seq,
            )
    return JSONResponse({"items": items})


def _public_json(body: dict[str, Any]) -> JSONResponse:
    """A shared read's body (B31): `no-store` when it shows a winner's mask or photo (plan D4)."""
    return JSONResponse(body, headers=None if service.shareable(body) else PRIVATE)


@router.get("/drops/{dropId}/result", tags=["drops"])
async def get_result(request: Request, drop_id: DropIdPath, user: OptionalUserDep) -> JSONResponse:
    async with snapshot(engine_of(request)) as conn:
        body = await service.result(conn, drop_id, None if user is None else user.user_id)
    return _public_json(body)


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


def _winners_overview(request: Request) -> service.OverviewCopy:
    """B37 (plan D1): this process's copy of the first page's stats and chips, made on the first read as the
    cap is (`api.py` unchanged; no await between the check and the set)."""
    copy = getattr(request.app.state, "winners_overview", None)
    if copy is None:
        copy = service.OverviewCopy()
        request.app.state.winners_overview = copy
    if not isinstance(copy, service.OverviewCopy):
        raise RuntimeError("app.state.winners_overview is not an OverviewCopy")
    return copy


@router.get("/winners", tags=["winners"])
async def list_winners(
    request: Request,
    cursor: Annotated[str | None, Query(max_length=service.CURSOR_MAX_LEN)] = None,
    q: Annotated[str | None, Query(min_length=1, max_length=service.Q_MAX_LEN)] = None,
    category: Annotated[ProductCategory | None, Query()] = None,
    kind: Annotated[Literal["kit"] | None, Query()] = None,
) -> JSONResponse:
    """B23a: public (no auth dependency, so any Authorization header is ignored). The chip, the cursor and `q`
    are read before a connection is taken (B37: both chips, or a cursor of another chip, 422). Over its cap,
    or past its statement time limit (security review MINOR 2: an unindexed sort, a `q` that matches nothing),
    503 + `Retry-After: 1`: nothing was changed."""
    chip = service.winners_chip(category, kind)
    after = None if cursor is None else service.decode_winners_cursor(cursor, chip)
    search = None if q is None else service.winners_search(q)
    try:
        async with _winners_cap(request).slot(), snapshot(engine_of(request)) as conn:
            body = await service.winners(
                conn, after=after, search=search, chip=chip, overview=_winners_overview(request)
            )
    except DBAPIError as exc:
        if sqlstate_of(exc) != service.QUERY_CANCELED:
            raise
        raise ProblemError(ErrorCode.INTERNAL, 503, "busy, retry shortly", retry_after=1) from None
    return _public_json(body)


# B23e security review MINOR 2: a crawler read is one lookup on the unique `drops.code`, so 2 slots are
# plenty, and the public reads' caps (the log's, the winners', this) leave at least half of the pool to bids.
SHARE_MAX_IN_FLIGHT: Final = 2


def _share_cap(request: Request) -> InFlightCap:
    """B23e (plan D7): the share page's crawler reads, a per-process cap of their own (`SHARE_MAX_IN_FLIGHT`),
    made on the first read as `/winners`' is (`api.py` doesn't change)."""
    cap = getattr(request.app.state, "share_in_flight", None)
    if cap is None:
        cap = InFlightCap(SHARE_MAX_IN_FLIGHT)
        request.app.state.share_in_flight = cap
    if not isinstance(cap, InFlightCap):
        raise RuntimeError("app.state.share_in_flight is not an InFlightCap")
    return cap


def _html(body: str, status: int, **headers: str) -> Response:
    return Response(body, status, headers={**share_page.HEADERS, **headers}, media_type=share_page.MEDIA_TYPE)


@router.get("/share/{code}", tags=["share"], response_class=Response)
@router.head("/share/{code}", tags=["share"], response_class=Response)  # its own operation id (NIT 1)
async def share(request: Request, code: Annotated[str, Path()]) -> Response:
    """B23e: the share page. A link-preview crawler gets the preview (200, the drop read in a snapshot);
    anyone else is sent to the app (302) without a database read; a path that isn't a code is 404 without one
    too. No session, cookie or other header but `User-Agent` is read (O25). `no-store` here, as every answer
    the app doesn't list (`api.py`): the share host's ingress makes its 200 and 302 cacheable (plan D2)."""
    settings = settings_of(request)
    canonical = parse_code(code)
    if canonical is None:
        return _html(share_page.not_found_page(share_page.home_url(settings.web_host)), 404)
    target = share_page.app_url(settings.web_host, canonical)
    if not share_page.is_preview_agent(request.headers.get("user-agent", "")):
        return _html(share_page.redirect_page(target), 302, Location=target)
    async with _share_cap(request).slot(), snapshot(engine_of(request)) as conn:
        drop = await service.shared_drop(conn, canonical)
    if drop is None:
        return _html(share_page.not_found_page(share_page.home_url(settings.web_host)), 404)
    share_url = settings.share_url_template.replace("{code}", drop.code)
    return _html(share_page.preview_page(drop, share_url=share_url, app_url=target), 200)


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

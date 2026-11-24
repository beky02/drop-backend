"""`GET /drops/{dropId}/bids`, `GET /drops/{dropId}/result`, `GET /public/drops/{dropId}/log.csv`,
`GET /public/hash/daily/{date}` (B11, TDD §7.4, §8.1).

Public reads in one REPEATABLE READ, READ ONLY snapshot each. The result takes an optional session (like
`GET /drops`): with one it adds the caller's `mine` and `refundedSantim`; a header that doesn't verify is 401.
The log routes ignore any Authorization header. `Cache-Control: no-store` comes from the app's middleware (the
contract's rule; caching the immutable ones is B12's).
"""

from __future__ import annotations

import re
from datetime import date
from typing import Annotated, Final

from fastapi import APIRouter, Path, Query, Request
from fastapi.responses import JSONResponse, Response

from app.modules.auth.interface import OptionalUserDep
from app.modules.public_log import service
from app.shared.db import engine_of, snapshot
from app.shared.errors import ErrorCode, ProblemError
from app.shared.json_body import JsonRoute
from app.shared.schemas import DropIdPath

router = APIRouter(route_class=JsonRoute)

SEQ_MAX: Final = 2**63 - 1  # bigint
_DATE: Final = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


@router.get("/drops/{dropId}/bids", tags=["bids", "public"])
async def list_bids(
    request: Request,
    drop_id: DropIdPath,
    after_seq: Annotated[int, Query(alias="afterSeq", ge=0, le=SEQ_MAX)] = 0,
    limit: Annotated[int, Query(ge=1, le=service.PAGE_MAX)] = 100,
) -> JSONResponse:
    async with snapshot(engine_of(request)) as conn:
        items = await service.bids_page(conn, drop_id, after_seq, limit)
    return JSONResponse({"items": items})


@router.get("/drops/{dropId}/result", tags=["drops"])
async def get_result(request: Request, drop_id: DropIdPath, user: OptionalUserDep) -> JSONResponse:
    async with snapshot(engine_of(request)) as conn:
        body = await service.result(conn, drop_id, None if user is None else user.user_id)
    return JSONResponse(body)


@router.get("/public/drops/{dropId}/log.csv", tags=["public"])
async def log_csv(request: Request, drop_id: DropIdPath) -> Response:
    async with snapshot(engine_of(request)) as conn:
        body = await service.log_csv(conn, drop_id)
    return Response(body, media_type="text/csv; charset=utf-8")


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

"""`GET /drops`, `GET /drops/by-code/{code}` (B19a), `GET /drops/{dropId}` (public, optional bearer) and
`GET /drops/{dropId}/share`.

Reads run in one REPEATABLE READ, READ ONLY snapshot, so a page's drops and their counts agree. With a valid
token the items carry `isRegistered`; a token that is sent but doesn't verify is 401 (plan D9).

`/drops/by-code/{code}` is declared before every `/drops/{dropId}/…` route, here and in the modules included
after this one (`app/entrypoints/api.py` `MODULE_ROUTERS`): Starlette takes the first path that matches, and
`share` is itself a code (DR-SHARE), so `/drops/by-code/share` must never reach `/drops/{dropId}/share`.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncConnection

from app.modules.auth.interface import CurrentUser, CurrentUserDep, OptionalUserDep
from app.modules.drops import service
from app.modules.drops.schemas import DropDetailOut, DropPageOut, ShareOut, detail_out, summary_out, to_json
from app.modules.drops.service import DropView
from app.modules.registrations.interface import counts, detail_counts, registered_among
from app.modules.users.interface import handles_of, locale_of
from app.shared.config import settings_of
from app.shared.db import db_now_ms, engine_of, snapshot
from app.shared.json_body import JsonRoute
from app.shared.schemas import DropIdPath

router = APIRouter(tags=["drops"], route_class=JsonRoute)


@router.get("/drops", response_model=DropPageOut)
async def list_drops(
    request: Request,
    user: OptionalUserDep,
    status: Annotated[Literal["live", "upcoming", "results"], Query()],
    kind: Annotated[service.KindFilter | None, Query()] = None,
    cursor: Annotated[str | None, Query(max_length=service.CURSOR_MAX_LEN)] = None,
) -> JSONResponse:
    """B33: `kind` (`product` | `kit`) narrows the page; its cursor carries it (`service.decode_cursor`)."""
    async with snapshot(engine_of(request)) as conn:
        views, next_cursor = await service.list_public(conn, status, cursor, kind)
        ids = [v.id for v in views]
        registered = await counts(conn, ids)
        mine = None if user is None else await registered_among(conn, user.user_id, ids)
        winners = await handles_of(conn, (v.winner_user_id for v in views))
        now = await db_now_ms(conn)  # B20a: `joinOpen` on the database clock
    items = [
        to_json(summary_out(v, registered[v.id], winners, None if mine is None else v.id in mine, now=now))
        for v in views
    ]
    return JSONResponse({"items": items, "nextCursor": next_cursor})


async def _detail(conn: AsyncConnection, view: DropView, user: CurrentUser | None) -> JSONResponse:
    now = await db_now_ms(conn)  # B20a: `joinOpen` on the database clock; B36: read first, the hour's edge
    # B36: `registeredCount` and `joinedLastHour` from one statement in this snapshot, so they agree
    registered, recent = await detail_counts(conn, view.id, now)
    mine = None if user is None else view.id in await registered_among(conn, user.user_id, [view.id])
    winners = await handles_of(conn, [view.winner_user_id])
    return JSONResponse(
        to_json(detail_out(view, registered, winners, mine, now=now, joined_last_hour=recent))
    )


@router.get("/drops/by-code/{code}", response_model=DropDetailOut)
async def get_drop_by_code(
    request: Request, code: Annotated[str, Path()], user: OptionalUserDep
) -> JSONResponse:
    """B19a: as `GET /drops/{dropId}`. Every string that isn't a published drop's code is 404 (no length check
    on the parameter: the contract answers a non-code 404, never 422), a non-code before the database is
    touched (security review N1: no pool connection for junk)."""
    canonical = service.public_code(code)
    async with snapshot(engine_of(request)) as conn:
        return await _detail(conn, await service.get_public_by_code(conn, canonical, content=True), user)


@router.get("/drops/{dropId}", response_model=DropDetailOut)
async def get_drop(request: Request, drop_id: DropIdPath, user: OptionalUserDep) -> JSONResponse:
    async with snapshot(engine_of(request)) as conn:
        return await _detail(conn, await service.get_public(conn, drop_id, content=True), user)


@router.get("/drops/{dropId}/share", response_model=ShareOut)
async def share_drop(request: Request, drop_id: DropIdPath, user: CurrentUserDep) -> ShareOut:
    async with snapshot(engine_of(request)) as conn:
        view = await service.get_public(conn, drop_id)
        locale = await locale_of(conn, user.user_id)
    url, text = service.share(view, locale, settings_of(request).share_url_template)
    return ShareOut(url=url, text=text)

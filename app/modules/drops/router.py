"""`GET /drops`, `GET /drops/{dropId}` (public, optional bearer) and `GET /drops/{dropId}/share`.

Reads run in one REPEATABLE READ, READ ONLY snapshot, so a page's drops and their counts agree. With a valid
token the items carry `isRegistered`; a token that is sent but doesn't verify is 401 (plan D9).
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

from app.modules.auth.interface import CurrentUserDep, OptionalUserDep
from app.modules.drops import service
from app.modules.drops.schemas import DropDetailOut, DropPageOut, ShareOut, detail_out, summary_out, to_json
from app.modules.registrations.interface import counts, registered_among
from app.modules.users.interface import handles_of, locale_of
from app.shared.config import settings_of
from app.shared.db import engine_of, snapshot
from app.shared.json_body import JsonRoute
from app.shared.schemas import DropIdPath

router = APIRouter(tags=["drops"], route_class=JsonRoute)


@router.get("/drops", response_model=DropPageOut)
async def list_drops(
    request: Request,
    user: OptionalUserDep,
    status: Annotated[Literal["live", "upcoming", "results"], Query()],
    cursor: Annotated[str | None, Query(max_length=service.CURSOR_MAX_LEN)] = None,
) -> JSONResponse:
    async with snapshot(engine_of(request)) as conn:
        views, next_cursor = await service.list_public(conn, status, cursor)
        ids = [v.id for v in views]
        registered = await counts(conn, ids)
        mine = None if user is None else await registered_among(conn, user.user_id, ids)
        winners = await handles_of(conn, (v.winner_user_id for v in views))
    items = [
        to_json(summary_out(v, registered[v.id], winners, None if mine is None else v.id in mine))
        for v in views
    ]
    return JSONResponse({"items": items, "nextCursor": next_cursor})


@router.get("/drops/{dropId}", response_model=DropDetailOut)
async def get_drop(request: Request, drop_id: DropIdPath, user: OptionalUserDep) -> JSONResponse:
    async with snapshot(engine_of(request)) as conn:
        view = await service.get_public(conn, drop_id)
        registered = (await counts(conn, [view.id]))[view.id]
        mine = None if user is None else view.id in await registered_among(conn, user.user_id, [view.id])
        winners = await handles_of(conn, [view.winner_user_id])
    return JSONResponse(to_json(detail_out(view, registered, winners, mine)))


@router.get("/drops/{dropId}/share", response_model=ShareOut)
async def share_drop(request: Request, drop_id: DropIdPath, user: CurrentUserDep) -> ShareOut:
    async with snapshot(engine_of(request)) as conn:
        view = await service.get_public(conn, drop_id)
        locale = await locale_of(conn, user.user_id)
    url, text = service.share(view, locale, settings_of(request).share_url_template)
    return ShareOut(url=url, text=text)

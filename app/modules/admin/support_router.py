"""`GET /v1/admin/support/cases` (B11, plan D11): the support team's list of cases, newest first.

Roles SUPPORT and OPS only: the rows carry users' own messages (every other role → 403). Reached only through
the admin ingress (ADR-010). One REPEATABLE READ, READ ONLY snapshot. The user is named by id and handle,
never by phone number.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse

from app.modules.auth.interface import AdminPrincipal, AdminRole, require_admin_roles
from app.modules.support.interface import CURSOR_MAX_LEN, admin_page
from app.shared.db import engine_of, snapshot
from app.shared.json_body import JsonRoute

router = APIRouter(prefix="/admin", tags=["admin"], route_class=JsonRoute)

SupportDesk = Annotated[AdminPrincipal, Depends(require_admin_roles(AdminRole.SUPPORT, AdminRole.OPS))]


@router.get("/support/cases")
async def list_cases(
    request: Request,
    admin: SupportDesk,
    cursor: Annotated[str | None, Query(max_length=CURSOR_MAX_LEN)] = None,
) -> JSONResponse:
    async with snapshot(engine_of(request)) as conn:
        body = await admin_page(conn, cursor)
    return JSONResponse(body)

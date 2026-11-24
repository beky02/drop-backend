"""`GET /v1/admin/reports/drops/{dropId}`, `GET /v1/admin/reports/drops?month=`,
`GET /v1/admin/reports/compliance?month=` (B11, PRD §8 "Reports"; plan D6).

Roles: the per-drop report and the month's drop rows ADMIN, OPS, FINANCE, COMPLIANCE; the compliance pack
ADMIN, FINANCE, COMPLIANCE. SUPPORT none. Reached only through the admin ingress (ADR-010). Each report is one
REPEATABLE READ, READ ONLY snapshot.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, Response

from app.modules.auth.interface import AdminPrincipal, AdminRole, require_admin_roles
from app.modules.reports import service
from app.shared.db import engine_of, snapshot
from app.shared.json_body import JsonRoute
from app.shared.schemas import DropIdPath

router = APIRouter(prefix="/admin/reports", tags=["admin"], route_class=JsonRoute)

DropReader = Annotated[
    AdminPrincipal,
    Depends(require_admin_roles(AdminRole.ADMIN, AdminRole.OPS, AdminRole.FINANCE, AdminRole.COMPLIANCE)),
]
ComplianceReader = Annotated[
    AdminPrincipal, Depends(require_admin_roles(AdminRole.ADMIN, AdminRole.FINANCE, AdminRole.COMPLIANCE))
]
Month = Annotated[str, Query(max_length=7)]
CSV = "text/csv; charset=utf-8"


@router.get("/drops/{dropId}")
async def drop_report(request: Request, drop_id: DropIdPath, admin: DropReader) -> JSONResponse:
    async with snapshot(engine_of(request)) as conn:
        body = await service.drop_report(conn, drop_id)
    return JSONResponse(body)


@router.get("/drops")
async def drops_csv(request: Request, month: Month, admin: DropReader) -> Response:
    async with snapshot(engine_of(request)) as conn:
        body = await service.drops_csv(conn, month)
    return Response(body, media_type=CSV)


@router.get("/compliance")
async def compliance_csv(request: Request, month: Month, admin: ComplianceReader) -> Response:
    async with snapshot(engine_of(request)) as conn:
        body = await service.compliance_csv(conn, month, request.app.version)
    return Response(body, media_type=CSV)

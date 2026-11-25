"""`GET /config` (B18, contract 0.13.1). Public: no session dependency, so an Authorization header is never
read.

`Cache-Control: public, max-age=60` and `Vary: Origin` are set by the API's response-headers middleware
(`app/entrypoints/api.py`) on the 200 and the 304, `no-store` on anything else.
"""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from app.modules.client_config.service import config_body, encode, etag_of, not_modified
from app.modules.flags.interface import FlagKey, is_enabled_cached
from app.shared.config import settings_of
from app.shared.db import engine_of
from app.shared.json_body import JsonRoute

router = APIRouter(tags=["config"], route_class=JsonRoute)


@router.get("/config")
async def get_config(request: Request) -> Response:
    engine = engine_of(request)
    # display only (contract: `flags` drive what the app shows; a write a flag refuses is the truth)
    topup = await is_enabled_cached(engine, FlagKey.TOPUP_ENABLED)
    paid = await is_enabled_cached(engine, FlagKey.PAID_BIDDING_ENABLED)
    content = encode(config_body(settings_of(request), topup=topup, paid_bidding=paid))
    etag = etag_of(content)
    if not_modified(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers={"ETag": etag})
    return Response(content, media_type="application/json", headers={"ETag": etag})

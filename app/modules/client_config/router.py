"""`GET /config` (B18, contract 0.13.1). Public: no session dependency, so an Authorization header is never
read.

`Cache-Control: public, max-age=60` and `Vary: Origin` are set by the API's response-headers middleware
(`app/entrypoints/api.py`) on the 200 and the 304, `no-store` on anything else.

The flags are display only (contract), so when they can't be read (a database blip) the last pair this process
read is served instead of a 503 (security review M4); a process that never read them answers the error.
"""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from app.modules.client_config.service import config_body, encode, etag_of, not_modified
from app.modules.flags.interface import FlagKey, is_enabled_cached
from app.shared.config import settings_of
from app.shared.db import engine_of
from app.shared.errors import safe_error_fields
from app.shared.json_body import JsonRoute
from app.shared.logging import get_logger

router = APIRouter(tags=["config"], route_class=JsonRoute)
log = get_logger(__name__)


async def _flags(request: Request) -> tuple[bool, bool]:
    """(TOPUP_ENABLED, PAID_BIDDING_ENABLED) through the flags' 5 s cache, or the last pair read here."""
    engine = engine_of(request)
    try:
        pair = (
            await is_enabled_cached(engine, FlagKey.TOPUP_ENABLED),
            await is_enabled_cached(engine, FlagKey.PAID_BIDDING_ENABLED),
        )
    except Exception as exc:
        state = request.app.state
        last: tuple[bool, bool] | None = getattr(state, "config_flags", None)
        if last is None:
            raise
        if not getattr(state, "config_flags_stale", False):  # once per outage, not once per request
            log.warning("config_flags_stale", **safe_error_fields(exc))
            state.config_flags_stale = True
        return last
    request.app.state.config_flags, request.app.state.config_flags_stale = pair, False
    return pair


def _encoded(request: Request, flags: tuple[bool, bool]) -> tuple[bytes, str]:
    """The body and its ETag, built once per flag pair: the settings don't change while the process runs."""
    state = request.app.state
    bodies: dict[tuple[bool, bool], tuple[bytes, str]] | None = getattr(state, "config_bodies", None)
    if bodies is None:
        bodies = state.config_bodies = {}
    if flags not in bodies:
        content = encode(config_body(settings_of(request), topup=flags[0], paid_bidding=flags[1]))
        bodies[flags] = (content, etag_of(content))
    return bodies[flags]


@router.get("/config")
async def get_config(request: Request) -> Response:
    # display only (contract: `flags` drive what the app shows; a write a flag refuses is the truth)
    flags = await _flags(request)
    content, etag = _encoded(request, flags)
    if not_modified(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers={"ETag": etag})
    return Response(content, media_type="application/json", headers={"ETag": etag})

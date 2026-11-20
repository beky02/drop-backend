"""WebSocket gateway process: `uvicorn app.entrypoints.gateway:app`.

B01: `/healthz` and `/v1/live`, which answers `ping` with a schema-valid `pong` (time sync, TDD §6.3).
Tickets, sub/unsub, snapshots and fan-out arrive in B08.
"""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from app.shared.config import get_settings
from app.shared.logging import RequestIdMiddleware, configure_logging, get_logger
from app.shared.observability import init_sentry, init_tracing

log = get_logger(__name__)

MAX_MESSAGE_BYTES = 4096


def iso_ms(ts: datetime) -> str:
    """RFC 3339 UTC with milliseconds and `Z`, as the contract requires."""
    return ts.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{ts.microsecond // 1000:03d}Z"


def pong(t0: float) -> dict[str, Any]:
    # Wall clock is correct here: this is time sync for display, not an auction decision.
    return {"type": "pong", "t0": t0, "serverTime": iso_ms(datetime.now(UTC))}


def _client_t0(value: object) -> float:
    """Echo the client's t0 only if it is a finite number (NaN/Infinity aren't valid JSON)."""
    if isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value):
        return value
    return 0


async def healthz(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


async def live(ws: WebSocket) -> None:
    await ws.accept()
    try:
        while True:
            raw = await ws.receive_text()
            if len(raw) > MAX_MESSAGE_BYTES:
                await ws.close(code=1009)
                return
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if isinstance(msg, dict) and msg.get("type") == "ping":
                await ws.send_json(pong(_client_t0(msg.get("t0", 0))))
            # sub / unsub: B08
    except WebSocketDisconnect:
        return


def create_app() -> Starlette:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    init_sentry(settings, "gateway")
    init_tracing(settings, "gateway")
    app = Starlette(routes=[Route("/healthz", healthz), WebSocketRoute("/v1/live", live)])
    app.add_middleware(RequestIdMiddleware)
    return app


app = create_app()

"""WebSocket gateway process: `uvicorn app.entrypoints.gateway:app` (TDD §6; B08, ADR-014).

Run it with `--no-proxy-headers --no-access-log --ws-per-message-deflate false --ws-max-size 4096` (plan D18;
`tools/dev.sh`, `infra/README.md`): the client address comes only from the `ProxyHeadersMiddleware` below with
`TRUSTED_PROXY_IPS` (ADR-011); the access log would print `?ticket=…`; compressing every message once per
socket costs more CPU than the fan-out itself.

- `/healthz`: liveness. `/readyz`: 503 while the event feed is down, so the load balancer sends new sockets to
  another gateway.
- `/v1/live?ticket=…`: one socket (`modules/live.connection.serve`): `sub` / `unsub` / `ping`, snapshots, the
  public stream of every drop it follows and its user's own `you` messages.

Startup (lifespan) builds the read-only engine (`GATEWAY_DATABASE_URL`, the primary; it refuses a database
whose `deployment.env` differs from `DROP_ENV`), the ticket store (Redis, `LIVE_REDIS_TIMEOUT_MS`), the event
feed (its own Redis connection), the hub, and the clock-sync and session-recheck tasks. Nothing connects at
import time. Tests pass `resources=` to inject fakes or their own containers.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.core.hashchain import iso_ms as _iso_ms
from app.modules.live.interface import (
    MAX_MESSAGE_BYTES,
    DbClock,
    DbLiveSource,
    Feed,
    Hub,
    LiveSource,
    OutgoingValidator,
    RedisFeed,
    RedisTickets,
    TicketStore,
    run_clock_sync,
    serve,
)
from app.shared.config import Settings, get_settings
from app.shared.db import assert_deployment_env, create_engine
from app.shared.logging import RequestIdMiddleware, configure_logging, get_logger
from app.shared.observability import init_sentry, init_tracing

log = get_logger(__name__)

__all__ = ["MAX_MESSAGE_BYTES", "GatewayResources", "create_app", "iso_ms"]

POOL_SPARE: Final = 2  # connections beyond GATEWAY_READ_CONCURRENCY: the clock sample, the session recheck


def iso_ms(ts: datetime) -> str:
    """RFC 3339 UTC with milliseconds and `Z`, as the contract requires."""
    return _iso_ms(ts.astimezone(UTC))


@dataclass
class GatewayResources:
    tickets: TicketStore
    feed: Feed
    source: LiveSource
    engine: AsyncEngine | None = None  # closed at shutdown when `owned`
    redis: Redis | None = None
    owned: bool = False


async def build_resources(settings: Settings) -> GatewayResources:
    engine = create_engine(
        settings.gateway_database_url,
        pool_size=settings.gateway_read_concurrency + POOL_SPARE,
        max_overflow=POOL_SPARE,
    )
    try:
        async with engine.connect() as conn:
            await assert_deployment_env(conn, settings.drop_env)
    except BaseException:
        await engine.dispose()
        raise
    timeout = settings.live_redis_timeout_ms / 1000  # a reconnect storm redeems thousands of tickets at once
    redis: Redis = Redis.from_url(settings.redis_url, socket_timeout=timeout, socket_connect_timeout=timeout)
    source = DbLiveSource(
        engine, concurrency=settings.gateway_read_concurrency, session_max_age_s=settings.session_max_age_s
    )
    return GatewayResources(
        RedisTickets(redis, timeout), RedisFeed(settings.redis_url), source, engine, redis, owned=True
    )


async def healthz(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


async def readyz(request: Request) -> JSONResponse:
    hub = getattr(request.app.state, "hub", None)
    ready = isinstance(hub, Hub) and hub.ready
    return JSONResponse({"status": "ok" if ready else "unavailable"}, status_code=200 if ready else 503)


async def live(ws: WebSocket) -> None:
    state = ws.app.state
    await serve(ws, state.hub, state.tickets, state.settings)


def create_app(settings: Settings | None = None, *, resources: GatewayResources | None = None) -> Starlette:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)
    init_sentry(settings, "gateway")

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        res = resources or await build_resources(settings)
        validator = OutgoingValidator() if settings.validate_outgoing else None
        hub = Hub(res.feed, res.source, settings, clock=DbClock(), validator=validator)
        app.state.hub, app.state.tickets = hub, res.tickets
        stop = asyncio.Event()
        res.feed.start(hub)
        tasks = [
            asyncio.create_task(
                run_clock_sync(
                    hub.clock, res.source.sample_clock, stop, every_s=settings.gateway_clock_sync_s
                )
            ),
            asyncio.create_task(hub.run_session_recheck(stop, settings.gateway_session_recheck_s)),
        ]
        try:
            yield
        finally:
            stop.set()
            for task in tasks:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
            await res.feed.stop()
            await hub.aclose()
            if res.owned:
                if res.redis is not None:
                    await res.redis.aclose()
                if res.engine is not None:
                    await res.engine.dispose()

    app = Starlette(
        routes=[Route("/healthz", healthz), Route("/readyz", readyz), WebSocketRoute("/v1/live", live)],
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.add_middleware(RequestIdMiddleware)
    # Outermost (ADR-011): the client address comes from X-Forwarded-For only when the peer is one of
    # TRUSTED_PROXY_IPS. uvicorn runs with --no-proxy-headers, so this is the only place the header is read.
    app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=settings.trusted_proxy_ips)
    init_tracing(settings, "gateway")
    return app


app = create_app()

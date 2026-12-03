"""WebSocket gateway process: `uvicorn app.entrypoints.gateway:app` (TDD §6; B08, ADR-014).

Run it with `--no-proxy-headers --no-access-log --ws-per-message-deflate false --ws-max-size 4096` (plan D18;
`tools/dev.sh`, `infra/README.md`): the client address comes only from the `ProxyHeadersMiddleware` below with
`TRUSTED_PROXY_IPS` (ADR-011); the access log would print `?ticket=…`; compressing every message once per
socket costs more CPU than the fan-out itself.

- `/healthz`: the process answers (constant). `/readyz` (routing): 503 while the event feed is down, the
  process is near `GATEWAY_MAX_SOCKETS`, or the self-probe of a socket's steps fails (B30), so a load balancer
  sends new sockets to another gateway. `/livez` (restart; Render's health check, B30): 503 only once no probe
  has passed for `GATEWAY_STUCK_AFTER_S`, so a short Redis or Postgres blip never restarts the gateway
  (`modules/live/health.py`).
- `/v1/live?ticket=…`: one signed-in socket (`modules/live.connection.serve`): `sub` / `unsub` / `ping`; the
  room (snapshot, stream, its user's own `you`) of each drop its user plays in, the lobby of the others
  (B21a).

Startup (lifespan) builds the read-only engine (`GATEWAY_DATABASE_URL`, the primary; it refuses a database
whose `deployment.env` differs from `DROP_ENV`; the API's pool and connect timeouts, B30), the ticket store
(Redis, `LIVE_REDIS_TIMEOUT_MS`), the event feed (its own Redis connection), the hub, the first probe (after
the feed comes up, within one probe's bound), and the clock-sync, session-recheck, probe and loop-watch tasks.
Nothing connects at import time. Tests pass `resources=` to inject fakes or their own containers.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from redis.asyncio import BlockingConnectionPool, Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.core.hashchain import iso_ms as _iso_ms
from app.modules.live.interface import (
    MAX_MESSAGE_BYTES,
    SESSION_READS,
    DbClock,
    DbLiveSource,
    Feed,
    Hub,
    LiveSource,
    OutgoingValidator,
    RedisFeed,
    RedisTickets,
    SocketPathProbe,
    TicketStore,
    run_clock_sync,
    run_loop_watch,
    serve,
)
from app.shared.config import Settings, get_settings
from app.shared.db import assert_deployment_env, create_engine
from app.shared.logging import (
    RequestIdMiddleware,
    configure_logging,
    get_logger,
    quiet_websocket_request_lines,
)
from app.shared.observability import init_sentry, init_tracing

log = get_logger(__name__)

__all__ = ["MAX_MESSAGE_BYTES", "GatewayResources", "create_app", "iso_ms"]

# Pool: GATEWAY_READ_CONCURRENCY snapshot, `you` and recount reads + the session checks + the clock sample.
POOL_SPARE: Final = SESSION_READS + 1
# Redis connections for ticket redemptions; a storm waits for one, never opens more
TICKET_POOL_MAX: Final = 64
# Every gateway connection: read-only transactions, and no statement or idle transaction can hang a reader.
STATEMENT_TIMEOUT_MS: Final = 5000
SERVER_SETTINGS: Final = {
    "default_transaction_read_only": "on",
    "statement_timeout": str(STATEMENT_TIMEOUT_MS),
    "idle_in_transaction_session_timeout": "10000",
}
# B30: the same bound on the client's side (asyncpg's `command_timeout`), on every statement and on every
# protocol wait the server's can't reach: the pre-ping, a ROLLBACK, a cancel's acknowledgement, a close.
# Without it a cancelled read's cleanup could wait forever on a connection the server never answers, holding
# its permit (B30 concurrency review, MAJOR 1).
COMMAND_TIMEOUT_S: Final = STATEMENT_TIMEOUT_MS / 1000
ABANDONED_WAIT_S: Final = 3.0  # shutdown waits this long for timed-out reads' cleanups before the pool goes
_ROLE_CHECK: Final = text(
    "SELECT pg_is_in_recovery() AS replica, "
    "bool_or(has_table_privilege(current_user, t, 'INSERT,UPDATE,DELETE,TRUNCATE')) AS writes "
    "FROM unnest(CAST(:tables AS text[])) AS t"
)
_WRITABLE_TABLES: Final = (
    "drops", "bids", "bid_attempts", "registrations", "wallets", "ledger_entries", "spend_counters",
    "free_tokens", "users", "auth_sessions", "outbox", "audit_log",
)  # fmt: skip


async def assert_read_only_primary(conn: AsyncConnection) -> None:
    """Refuse to serve unless `GATEWAY_DATABASE_URL` is the primary (a replica's lag would serve snapshots
    older than the stream after them) and its role can't write (security review: least privilege, checked,
    not assumed)."""
    row = (await conn.execute(_ROLE_CHECK, {"tables": list(_WRITABLE_TABLES)})).one()
    if row.replica:
        raise RuntimeError("GATEWAY_DATABASE_URL points at a replica: the gateway must read the primary")
    if row.writes:
        raise RuntimeError("GATEWAY_DATABASE_URL's role can write: the gateway must use a read-only role")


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
        pool_timeout=settings.db_pool_timeout_s,  # B30: as the API, not SQLAlchemy's 30 s and 10 s
        connect_timeout=settings.db_connect_timeout_s,
        server_settings=SERVER_SETTINGS,
        command_timeout=COMMAND_TIMEOUT_S,
    )
    try:
        async with engine.connect() as conn:
            await assert_deployment_env(conn, settings.drop_env)
            await assert_read_only_primary(conn)
    except BaseException:
        await engine.dispose()
        raise
    timeout = settings.live_redis_timeout_ms / 1000  # a reconnect storm redeems thousands of tickets at once
    pool = BlockingConnectionPool.from_url(
        settings.redis_url,
        max_connections=TICKET_POOL_MAX,
        timeout=timeout,
        socket_timeout=timeout,
        socket_connect_timeout=timeout,
    )
    redis: Redis = Redis(connection_pool=pool)
    source = DbLiveSource(
        engine,
        concurrency=settings.gateway_read_concurrency,
        session_max_age_s=settings.session_max_age_s,
        read_timeout_s=settings.gateway_read_timeout_s,
    )
    return GatewayResources(
        RedisTickets(redis, timeout), RedisFeed(settings.redis_url), source, engine, redis, owned=True
    )


async def healthz(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


async def readyz(request: Request) -> JSONResponse:
    """200 while the feed is up, the process is below 95 % of `GATEWAY_MAX_SOCKETS` and the last probe of a
    socket's steps passed recently (B30); else 503, so the load balancer sends new sockets to another gateway
    before they would be refused or left waiting. From memory: no I/O."""
    state = request.app.state
    hub, probe = getattr(state, "hub", None), getattr(state, "probe", None)
    ready = isinstance(hub, Hub) and hub.accepting and isinstance(probe, SocketPathProbe) and probe.passing
    return JSONResponse({"status": "ok" if ready else "unavailable"}, status_code=200 if ready else 503)


async def livez(request: Request) -> JSONResponse:
    """Render's health check (B30): 503 only once no probe has passed for `GATEWAY_STUCK_AFTER_S` (Render then
    restarts the gateway after 60 s more); 200 through anything shorter. From memory; the status only."""
    probe = getattr(request.app.state, "probe", None)
    if not isinstance(probe, SocketPathProbe):
        return JSONResponse({"status": "unavailable"}, status_code=503)  # the lifespan hasn't run
    stuck = probe.report_stuck()
    return JSONResponse({"status": "stuck" if stuck else "ok"}, status_code=503 if stuck else 200)


async def _first_probe(hub: Hub, probe: SocketPathProbe, wait_s: float) -> None:
    """Before serving: wait (at most `wait_s`) for the feed's first connection, then probe once, so `/readyz`
    is right from the first request. A feed still down only fails that probe."""
    await hub.wait_ready(wait_s)
    await probe.check()


async def live(ws: WebSocket) -> None:
    state = ws.app.state
    await serve(ws, state.hub, state.tickets, state.settings)


def create_app(settings: Settings | None = None, *, resources: GatewayResources | None = None) -> Starlette:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)
    quiet_websocket_request_lines()  # uvicorn would log every client's IP and `?ticket=` (security review)
    init_sentry(settings, "gateway")

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        quiet_websocket_request_lines()  # again: uvicorn may have (re)configured its loggers after create_app
        res = resources or await build_resources(settings)
        validator = OutgoingValidator() if settings.validate_outgoing else None
        hub = Hub(res.feed, res.source, settings, clock=DbClock(), validator=validator)
        probe = SocketPathProbe(
            lambda: hub.ready,
            res.tickets,
            res.source,
            every_s=settings.gateway_probe_s,
            timeout_s=settings.gateway_probe_timeout_s(),
            stuck_after_s=settings.gateway_stuck_after_s,
        )
        app.state.hub, app.state.tickets, app.state.probe = hub, res.tickets, probe
        app.state.source = res.source  # tests read its pending cleanups (B30)
        stop = asyncio.Event()
        res.feed.start(hub)
        tasks = [
            asyncio.create_task(
                run_clock_sync(
                    hub.clock, res.source.sample_clock, stop, every_s=settings.gateway_clock_sync_s
                )
            ),
            asyncio.create_task(hub.run_session_recheck(stop, settings.gateway_session_recheck_s)),
            asyncio.create_task(run_loop_watch(stop)),
        ]
        try:
            await _first_probe(hub, probe, settings.gateway_probe_timeout_s())
            tasks.append(asyncio.create_task(probe.run(stop)))
            yield
        finally:
            stop.set()
            for task in tasks:  # each may be mid-read (bounded, but no need to wait it out at shutdown)
                task.cancel()
            for task in tasks:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
            await res.feed.stop()
            await hub.aclose()
            if res.owned:
                if res.redis is not None:
                    await res.redis.aclose()
                if isinstance(res.source, DbLiveSource):  # their connections go back before the pool does
                    await res.source.aclose(ABANDONED_WAIT_S)
                if res.engine is not None:
                    await res.engine.dispose()

    app = Starlette(
        routes=[
            Route("/healthz", healthz),
            Route("/readyz", readyz),
            Route("/livez", livez),
            WebSocketRoute("/v1/live", live),
        ],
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

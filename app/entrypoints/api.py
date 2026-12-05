"""REST API process: `uvicorn app.entrypoints.api:app`.

Every route under `/v1` must exist in `contracts/openapi.yaml` (tests/contract). Infra routes
(`/healthz`) live outside `/v1` and are listed in `tools/contract_drift.INFRA_OPS`.

Startup (lifespan) builds the process resources: the app-role engine, the JWT keys, the telebirr adapter
(by `TELEBIRR_MODE`) and the Redis client behind the rate limiter (B06; the limiter falls back to
per-process windows whenever Redis is unreachable, so startup never waits for it) and the WebSocket tickets
(B08: `POST /live/ticket` answers 503 while Redis is unreachable) and, B16, the SMS adapter the phone login
sends its codes through (`SMS_MODE`; the code goes from the request straight to it). It also refuses to serve
a database whose `deployment.env` differs from `DROP_ENV` (B03 follow-up). Nothing is loaded at import time,
so importing this module (contract drift, tests) has no side effects. Tests pass `resources=` to inject
their own.

B18 (contract 0.13.1): every answer carries `X-Server-Time`, the gateway's estimate of the database clock
(`modules/live` `DbClock`: monotonic clock + the best sampled offset, the host clock until the first sample).
The process's own resources sample it every `API_CLOCK_SYNC_S` on one pooled connection, outside any request;
injected resources don't unless they ask (`sample_clock`), so tests that count statements see no stray query.
CORS (Starlette's middleware) runs only with a `CORS_ORIGINS` allowlist, inside the response headers and
outside the guards, so every problem answer is readable cross-origin.

B16a: the API's version is the contract's `info.version`, read from `contracts/openapi.yaml` (the image ships
it) at the first `create_app`, so a contract bump never edits this file. B19a: the reader lives in
`app/shared/contract_version.py`, off the perf paths (BACKLOG §4, B16a concurrency-clock NIT).

B31a (contract 0.13.38): a public process with the shared-read cache on also holds a Redis subscription to
the outbox relay's `drops` channel (`AppResources.drop_feed`, the gateway's `RedisFeed`), so an admin's or the
engine's change to a drop ends the cache's drop copies within the relay's lag (`shared_reads.DropChanges`).
The lifespan asks it for `drops` before its start and stops it at shutdown; startup never waits for Redis
(while the feed is down a copy lasts its N).

B28b (contract 0.13.42): `BodyCap` refuses a request body over the ingress's numbers with 413 `VALIDATION`
before routing, so before any dependency reads a token or a key: staging has no nginx in front (Render), and
FastAPI reads a route's whole body before its dependencies run. In production nginx answers first; this is
its second line.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Final

from fastapi import APIRouter, FastAPI
from fastapi.routing import APIRoute, iter_route_contexts
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.datastructures import Headers
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.adapters.sms import build_sms
from app.adapters.telebirr import build_telebirr
from app.modules.admin.claims_router import router as admin_claims_router
from app.modules.admin.router import router as admin_router
from app.modules.admin.support_router import router as admin_support_router
from app.modules.admin.users_router import router as admin_users_router
from app.modules.auth.interface import JwtKeys, load_jwt_keys
from app.modules.auth.router import router as auth_router
from app.modules.bids.router import router as bids_router
from app.modules.claims.router import router as claims_router
from app.modules.client_config.interface import router as client_config_router
from app.modules.drops.router import router as drops_router
from app.modules.limits.router import router as limits_router
from app.modules.live.interface import DbClock, Feed, FeedDownError, RedisFeed, run_clock_sync
from app.modules.live.router import router as live_router
from app.modules.polls.interface import router as polls_router
from app.modules.public_log.router import router as public_log_router
from app.modules.registrations.router import router as registrations_router
from app.modules.reports.router import router as reports_router
from app.modules.support.router import router as support_router
from app.modules.topups.interface import FinishedMessages
from app.modules.topups.router import router as topups_router
from app.modules.users.router import router as users_router
from app.modules.wallet.router import router as wallet_router
from app.shared.config import Settings, get_settings
from app.shared.contract_version import contract_version
from app.shared.db import assert_deployment_env, create_engine
from app.shared.errors import ErrorCode, ProblemError, install_problem_handlers, problem_response
from app.shared.json_body import JsonRoute
from app.shared.logging import (
    RequestIdMiddleware,
    configure_logging,
    get_logger,
    quiet_websocket_request_lines,
)
from app.shared.observability import init_sentry, init_tracing
from app.shared.outbox import DROPS_TOPIC
from app.shared.ports import SmsPort, TelebirrPort
from app.shared.ratelimit import InFlightCap, QueuedCap, RateLimiter, limits_from_settings
from app.shared.shared_reads import (
    SHARED_VARY,
    DropChanges,
    SharedReadCache,
    has_authorization,
    sets_cache_control,
    shared_read,
)

API_PREFIX = "/v1"
ADMIN_PREFIX = API_PREFIX + "/admin"
WEBHOOKS_PREFIX = API_PREFIX + "/webhooks"
GUARDED_PREFIXES = (ADMIN_PREFIX, WEBHOOKS_PREFIX)  # answer only to their plain spelling (RawPathGuard)
# B28b: the POST routes that read and cap their own body (the payment webhook: `WEBHOOK_MAX_BODY_BYTES`, its
# 400 and its evidence, B09d). `BodyCap` leaves them alone; every other request is capped, another method on
# the same path included (security review m1: its 405 would leave the body unread).
OWN_BODY_CAP: Final = frozenset({WEBHOOKS_PREFIX + "/telebirr/payment"})
REFUSALS_SAID_EVERY_S: Final = 60.0  # B28b: `body_cap.refused`, at most once a minute per process
# Cache-Control (B05 plan D12, security review L5): every response is `no-store` unless it is a shared read's
# anonymous 200, `/config`'s 200 or 304, or the health check. Fails closed: a path we don't recognise is never
# cached. B18: `GET /config` is `public, max-age=60`, and every cacheable answer varies on `Origin` (a CORS
# answer names the origin it was for). B19a: only a shared read's 200 is cacheable (a 404 is heuristically
# cacheable: a drop published later would stay "not found" in a cache). B31 (contract 0.13.35): the shared
# reads are `app/shared/shared_reads.py` `SHARED_READS` (the drop lists, a drop, by-code, `/winners`, a
# result, B34a's current poll), sent `public, max-age=0, s-maxage=N` with `Vary: Authorization, Origin`
# (with a token they carry per-user fields, and get `no-store`); a route's own `Cache-Control` (a body
# showing a winner's mask, plan D4) is kept.
CONFIG_PATH: Final = "/v1/config"
_HEALTH = re.compile(r"/healthz$")
_NO_STORE: Final = (b"cache-control", b"no-store")
SERVER_TIME_HEADER: Final = b"x-server-time"
# B18 (G5, contract 0.13.1): what a browser on an allowlisted origin may send and read. No credentials.
CORS_METHODS: Final = ("GET", "POST", "PUT", "PATCH", "DELETE")
CORS_REQUEST_HEADERS: Final = ("Authorization", "Content-Type", "Idempotency-Key", "Signup-Token")
CORS_EXPOSED_HEADERS: Final = ("Retry-After", "X-Server-Time")
CORS_MAX_AGE_S: Final = 600
CLOCK_SYNC_TASK: Final = "api-clock-sync"


def _cache_headers(
    scope: Scope, status: int, route_headers: Iterable[tuple[bytes, bytes]] = ()
) -> list[tuple[bytes, bytes]]:
    """The answer's `Cache-Control` and `Vary` (the comment above). A shared read whose route sent a
    `Cache-Control` of its own (`route_headers`) stays `no-store` (B31 plan D4)."""
    path = str(scope.get("path", ""))
    if _HEALTH.search(path):
        return []
    if scope.get("method") not in ("GET", "HEAD"):
        return [_NO_STORE]
    route = _route_path(scope)
    if route == CONFIG_PATH:
        cache = (b"cache-control", b"public, max-age=60") if status in (200, 304) else _NO_STORE
        return [cache, (b"vary", b"Origin")]
    shared = shared_read(route)
    if shared is None:
        return [_NO_STORE]
    if status == 200 and not has_authorization(scope) and not sets_cache_control(route_headers):
        return [shared.cache_control, SHARED_VARY]
    return [_NO_STORE, SHARED_VARY]


def _plain(path: str, raw: bytes | None) -> bool:
    """A guarded path's one spelling: no percent-encoding (the raw path is the decoded one), its prefix in its
    own case, no empty segment and no trailing slash (which Starlette would redirect)."""
    if raw is not None and bytes(raw) != path.encode():
        return False
    if not path.startswith(GUARDED_PREFIXES):
        return False
    return "//" not in path and not path.endswith("/")


def _guarded(path: str) -> bool:
    folded = re.sub("/+", "/", path.lower())
    return any(folded == prefix or folded.startswith(prefix + "/") for prefix in GUARDED_PREFIXES)


def _route_path(scope: Scope) -> str:
    """The path the router matches: uvicorn puts `root_path` in front of `path`, and Starlette takes it off
    again (`get_route_path`). The guards check this one too, so a `--root-path` can't hide an admin path from
    them (B12 security review M2)."""
    path = str(scope.get("path", ""))
    root = str(scope.get("root_path", "") or "")
    if not root or not path.startswith(root):
        return path
    rest = path[len(root) :]
    return rest if not rest or rest.startswith("/") else path


def _dot_segment(path: str) -> bool:
    """A literal `.` or `..` segment: nothing the API serves has one, and nginx matches its locations with
    them resolved but forwards them as sent (B12 security review M1)."""
    return any(segment in (".", "..") for segment in path.split("/"))


def _declares_body(headers: Iterable[tuple[bytes, bytes]]) -> bool:
    """A `Transfer-Encoding`, or a `Content-Length` that isn't 0: the request says a body follows."""
    return any(
        name == b"transfer-encoding" or (name == b"content-length" and value.strip() != b"0")
        for name, value in headers
    )


def _close_if_unread(scope: Scope) -> dict[str, str] | None:
    """B28b (security review m1): an answer given without reading a declared body closes the connection, else
    uvicorn would read and drop the rest for as long as the client sends it."""
    return {"Connection": "close"} if _declares_body(scope.get("headers", ())) else None


async def _refuse(scope: Scope, receive: Receive, send: Send) -> None:
    """404 for HTTP (closing the connection when a body was sent: it is never read); for a WebSocket, a close
    before the handshake (uvicorn answers 403), never a silent return, which uvicorn logs as an error."""
    if scope["type"] == "http":
        err = ProblemError(ErrorCode.NOT_FOUND, 404)
        await problem_response(err, headers=_close_if_unread(scope))(scope, receive, send)
    else:
        await send({"type": "websocket.close", "code": 1008})


class RawPathGuard:
    """Admin and webhook routes answer only to their plain spelling (security review M1; B09d, S2-5).

    uvicorn percent-decodes the path before routing, so `/v1/%61dmin/drops` or
    `/v1/webhooks%2Ftelebirr%2Fpayment` would reach the route while an ingress that matches the raw path sees
    something else. Any request whose decoded path is under a guarded prefix (in any case, with any run of
    slashes) must be spelled plainly, else 404 before routing.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket") and raw_path_refused(scope):
            await _refuse(scope, receive, send)
            return
        await self.app(scope, receive, send)


def raw_path_refused(scope: Scope) -> bool:
    """`RawPathGuard`'s test: a guarded path that isn't spelled plainly."""
    path, route = str(scope.get("path", "")), _route_path(scope)
    return (_guarded(path) or _guarded(route)) and not _plain(route, scope.get("raw_path"))


def _is_admin(path: str) -> bool:
    folded = re.sub("/+", "/", path.lower())
    return folded == ADMIN_PREFIX or folded.startswith(ADMIN_PREFIX + "/")


class SurfaceGuard:
    """B12 D6 (ADR-017): a `public` process answers 404 to every admin path, an `admin` process to every path
    but the admin ones and `/healthz`. It reads the decoded path folded as `RawPathGuard` folds it (any case,
    any run of slashes), so no spelling of an admin path reaches an admin route on a public process. `all`
    (dev and tests) serves both."""

    def __init__(self, app: ASGIApp, surface: str) -> None:
        self.app = app
        self.surface = surface

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket") and surface_refused(scope, self.surface):
            await _refuse(scope, receive, send)
            return
        await self.app(scope, receive, send)


def surface_refused(scope: Scope, surface: str) -> bool:
    """`SurfaceGuard`'s test."""
    if surface == "all":
        return False
    path, route = str(scope.get("path", "")), _route_path(scope)
    if _dot_segment(path):
        return True
    if surface == "public":
        return _is_admin(path) or _is_admin(route)
    return not (_is_admin(route) or route == "/healthz")


class GuardedCORSMiddleware(CORSMiddleware):
    """Starlette's CORS (B18, G5), except that a preflight for a path the guards refuse isn't answered here:
    it goes on to the guard, whose 404 then carries the CORS headers (B18 security review M1). Without it a
    public process would answer `OPTIONS /v1/admin/…` 200, against ADR-017's "404 to every admin path"."""

    def __init__(self, app: ASGIApp, surface: str, allow_origins: tuple[str, ...]) -> None:
        super().__init__(
            app,
            allow_origins=allow_origins,
            allow_methods=CORS_METHODS,
            allow_headers=CORS_REQUEST_HEADERS,
            expose_headers=CORS_EXPOSED_HEADERS,
            allow_credentials=False,  # the API takes a Bearer header: no cookies, ever
            max_age=CORS_MAX_AGE_S,
        )
        self.surface = surface

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and (raw_path_refused(scope) or surface_refused(scope, self.surface)):
            await self.simple_response(scope, receive, send, request_headers=Headers(scope=scope))
            return
        await super().__call__(scope, receive, send)

    def preflight_response(self, request_headers: Headers) -> Response:
        """B28b (security review m1): a preflight is answered here, outside `BodyCap`, without reading a body,
        so one that declares a body closes the connection after the answer."""
        response = super().preflight_response(request_headers)
        if _declares_body((k.encode("latin-1"), v.encode("latin-1")) for k, v in request_headers.items()):
            response.headers["Connection"] = "close"
        return response


def _too_large(cap: int) -> ASGIApp:
    """The 413: problem+json that quotes no byte of the body; `Connection: close`, since the body wasn't read
    to its end (S2-14: uvicorn would otherwise drain the rest to keep the connection)."""
    err = ProblemError(ErrorCode.VALIDATION, 413, f"the request body is over {cap} bytes")
    return problem_response(err, headers={"Connection": "close"})


def _framing(scope: Scope) -> tuple[int | None, bool]:
    """The request's first `Content-Length` (None: absent) and whether it frames the body: only one, all
    digits, and no `Transfer-Encoding` beside it. uvicorn's parsers refuse most other spellings before the
    app, not all (h11 frames a length beside `Transfer-Encoding` by the latter; httptools takes `99999 ` with
    a trailing space); here any other spelling means the body is counted."""
    length, framed = None, True
    for name, value in scope.get("headers", ()):
        if name == b"content-length":
            if length is None and value.isdigit():
                length = int(value)
            else:
                framed = False
        elif name == b"transfer-encoding":
            framed = False
    return length, framed and length is not None


async def _read_up_to(receive: Receive, cap: int) -> tuple[list[Message], bool]:
    """The body's messages as they came, to its end or to the first one that takes the bytes past `cap` (True:
    over). A disconnect ends it too, kept for the app as it came. That last message is as large as the server
    read it (up to its read size, 256 KiB with uvloop), held only until the answer."""
    messages: list[Message] = []
    read = 0
    while True:
        message = await receive()
        messages.append(message)
        if message["type"] != "http.request":
            return messages, False
        read += len(message.get("body", b""))
        if read > cap:
            return messages, True
        if not message.get("more_body", False):
            return messages, False


def _replayed(messages: list[Message], receive: Receive) -> Receive:
    """`receive` for the app: the messages already read, then the server's own."""
    pending = deque(messages)

    async def replay() -> Message:
        return pending.popleft() if pending else await receive()

    return replay


class BodyCap:
    """B28b (contract 0.13.42): a request body over its cap answers 413 `VALIDATION` before routing, so
    before any dependency runs: the ingress's rule where no ingress stands (Render staging), its second line
    where one does.

    The cap goes by path, as the guards fold it (it runs inside them, so the path is plain and on this
    process's surface): `admin_bytes` on the admin paths, none on `OWN_BODY_CAP`, `public_bytes` on every
    other path.
    - A `Content-Length` over the cap: refused at once; the app isn't called and no byte is read.
    - A `Content-Length` within it that frames the body (`_framing`): the app gets the request untouched. The
      server frames the body by that length (h11 and httptools alike), so it can't carry more. Bids take this
      path.
    - No such `Content-Length` (chunked, or none at all): the body is read here first, to its end or to the
      first message that takes it past the cap (then refused; nothing past that message is read). Read whole,
      it is handed to the app as it came. A route that never reads its body (no body parameter, a 404) gets
      the same 413 as one that does.
    """

    def __init__(
        self, app: ASGIApp, public_bytes: int, admin_bytes: int, now: Callable[[], float] = time.monotonic
    ) -> None:
        self.app = app
        self.public_bytes = public_bytes
        self.admin_bytes = admin_bytes
        self.now = now  # when a refusal was said (`refused`): monotonic, never a deadline
        self.unsaid = 0  # refusals since the last `body_cap.refused`
        self.said_at: float | None = None

    def cap_of(self, scope: Scope) -> int | None:
        route = _route_path(scope)
        if scope.get("method") == "POST" and route in OWN_BODY_CAP:
            return None
        return self.admin_bytes if _is_admin(route) else self.public_bytes

    def refused(self, cap: int) -> ASGIApp:
        """The 413, counted (security review m3: deployed processes run without uvicorn's access log). The
        count is said at most once a minute per process, with the cap only: no address, path or query (rule
        11)."""
        # the tail of a burst is said with the next refusal, however late (security re-review)
        self.unsaid += 1
        at = self.now()
        if self.said_at is None or at - self.said_at >= REFUSALS_SAID_EVERY_S:
            get_logger(__name__).warning("body_cap.refused", refused=self.unsaid, cap=cap)
            self.said_at, self.unsaid = at, 0
        return _too_large(cap)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or (cap := self.cap_of(scope)) is None:
            await self.app(scope, receive, send)
            return
        length, framed = _framing(scope)
        if length is not None and length > cap:
            await self.refused(cap)(scope, receive, send)
            return
        if framed:
            await self.app(scope, receive, send)
            return
        messages, over = await _read_up_to(receive, cap)
        if over:
            await self.refused(cap)(scope, receive, send)
            return
        await self.app(scope, _replayed(messages, receive), send)


class ResponseHeadersMiddleware:
    """On every HTTP answer: `Cache-Control: no-store` unless it may be cached (security review L7 in B04; B05
    D12, L5; B18 `/config`; B31 the shared reads, where a route's own `Cache-Control` means `no-store`), and
    `X-Server-Time` (B18, G6): `now_ms()`, the database-clock estimate in epoch ms, with no query. Display
    only: no deadline is ever read from it (rule 2)."""

    def __init__(self, app: ASGIApp, now_ms: Callable[[], int]) -> None:
        self.app = app
        self.now_ms = now_ms

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                route_headers = message.get("headers", [])
                extra = [
                    *_cache_headers(scope, int(message["status"]), route_headers),
                    (SERVER_TIME_HEADER, str(self.now_ms()).encode("ascii")),
                ]
                replaced = {k for k, _ in extra}
                headers = [(k, v) for k, v in route_headers if k.lower() not in replaced]
                message["headers"] = [*headers, *extra]
            await send(message)

        await self.app(scope, receive, send_with_headers)


@dataclass
class AppResources:
    engine: AsyncEngine
    telebirr: TelebirrPort
    jwt_keys: JwtKeys
    owned: bool = False  # True when built here: closed at shutdown
    admin_keys: JwtKeys | None = None  # the admin identity proxy's public key (ADR-010); None → admin 401
    redis: Redis | None = None  # the rate limiter's store (B06) and the WS tickets (B08)
    sample_clock: bool = False  # B18: sample the DB clock for X-Server-Time (True when built here)
    sms: SmsPort | None = None  # B16: the login codes' SMS (None → the phone login's request answers 500)
    drop_feed: Feed | None = None  # B31a: the `drops` channel of the shared-read cache (None → copies last N)


def load_admin_keys(settings: Settings, jwt_keys: JwtKeys) -> JwtKeys | None:
    """The admin token key, never the user-token key (a user-key holder must not be able to mint admins)."""
    if settings.admin_jwt_public_key_path is None:
        return None
    admin = load_jwt_keys(None, settings.admin_jwt_public_key_path)
    if admin.kid == jwt_keys.kid:
        raise RuntimeError("ADMIN_JWT_PUBLIC_KEY_PATH is the user-token key: admin tokens need their own key")
    return admin


def api_engine(settings: Settings) -> AsyncEngine:
    """The app-role engine of an API process. Its wait for a free connection is bounded (B12 D5,
    `DB_POOL_TIMEOUT_S`), so a saturated process answers 503 at once instead of holding requests for 30 s."""
    return create_engine(
        settings.database_url,
        pool_timeout=settings.db_pool_timeout_s,
        connect_timeout=settings.db_connect_timeout_s,
    )


async def build_resources(settings: Settings) -> AppResources:
    engine = api_engine(settings)
    try:
        async with engine.connect() as conn:
            await assert_deployment_env(conn, settings.drop_env)
        jwt_keys = load_jwt_keys(settings.jwt_private_key_path, settings.jwt_public_key_path)
        admin_keys = load_admin_keys(settings, jwt_keys)
        telebirr = build_telebirr(
            settings, max_connections=settings.telebirr_max_in_flight + settings.topup_max_in_flight
        )
    except BaseException:
        await engine.dispose()
        raise
    return AppResources(
        engine,
        telebirr,
        jwt_keys,
        owned=True,
        admin_keys=admin_keys,
        redis=build_redis(settings),
        sample_clock=True,
        sms=build_sms(settings),
        drop_feed=build_drop_feed(settings),
    )


def clock_sample_bound_s(settings: Settings) -> float:
    """The longest one DB-clock sample may take: a pool wait, a connect, and a second for the reads."""
    return settings.db_pool_timeout_s + settings.db_connect_timeout_s + 1


_DB_CLOCK_MS = text("SELECT floor(extract(epoch FROM clock_timestamp()) * 1000)::bigint")


def db_clock_sampler(engine: AsyncEngine, *, within_s: float) -> Callable[[DbClock], Awaitable[None]]:
    """One timed read of the DB clock per call (as the gateway's `DbLiveSource.sample_clock`). The pool
    checkout, the transaction's BEGIN and the statement's prepare happen first (the same statement, untimed),
    so the timed read is one round trip. A sample that takes longer than `within_s` is given up (the
    estimate stays as it was): a blackholed connection can't hold a pool connection for minutes."""

    async def sample(clock: DbClock) -> None:
        async with asyncio.timeout(within_s), engine.connect() as conn:
            await conn.execute(_DB_CLOCK_MS)

            async def read() -> int:
                return int((await conn.execute(_DB_CLOCK_MS)).scalar_one())

            await clock.sample(read)

    return sample


def build_redis(settings: Settings) -> Redis:
    """The client of the limiter and the WS tickets. Connecting is lazy. Each user bounds its own calls: the
    limiter by `REDIS_OP_TIMEOUT_MS` (then its in-memory fallback), a ticket by `LIVE_REDIS_TIMEOUT_MS`; the
    socket timeout is the longer of the two, so it never cuts a ticket short."""
    timeout = max(settings.redis_op_timeout_ms, settings.live_redis_timeout_ms) / 1000
    client: Redis = Redis.from_url(settings.redis_url, socket_timeout=timeout, socket_connect_timeout=timeout)
    return client


def build_drop_feed(settings: Settings) -> Feed | None:
    """B31a (plan D7): the subscription a public process's shared-read cache hears drop changes on, with the
    gateway's defaults (its own connection; pings find a half-open link). None with the cache off, or on the
    admin surface, whose cache never sees a public read (the surface guard stands outside it)."""
    if not settings.public_read_cache_bytes or settings.api_surface == "admin":
        return None
    return RedisFeed(settings.redis_url)


async def want_drops(feed: Feed) -> None:
    """Asked before `feed.start`, so the feed subscribes `drops` on every connection it makes, the first one
    included, and reports `on_up` only once Redis confirmed it (B31a). Down before its start, the feed records
    the channel and raises `FeedDownError`: expected here."""
    with contextlib.suppress(FeedDownError):
        await feed.subscribe(DROPS_TOPIC)


MODULE_ROUTERS: tuple[APIRouter, ...] = (
    auth_router,
    users_router,
    limits_router,
    drops_router,
    registrations_router,
    bids_router,
    live_router,
    wallet_router,
    topups_router,
    claims_router,  # B10
    client_config_router,  # B18
    public_log_router,  # B11
    polls_router,  # B34a: `GET /polls/current`
    support_router,  # B11
    admin_router,
    admin_claims_router,  # B10
    admin_support_router,  # B11
    admin_users_router,  # B16a
    reports_router,  # B11
)


def build_v1_router() -> APIRouter:
    """Every route reads JSON bodies through `JsonRoute` (B09j): a module router must be built with
    `route_class=JsonRoute`. Each route is checked, also in a router included into a module router, and one
    that isn't a `JsonRoute` is refused here (review F1)."""
    router = APIRouter(prefix=API_PREFIX)
    for module_router in MODULE_ROUTERS:
        lenient = sorted(
            str(context.path)
            for context in iter_route_contexts(module_router.routes)
            if isinstance(route := context.original_route, APIRoute) and not isinstance(route, JsonRoute)
        )
        if lenient:
            raise RuntimeError(f"not a JsonRoute: {lenient} (use route_class=JsonRoute)")
        router.include_router(module_router)
    return router


def create_app(
    settings: Settings | None = None,
    *,
    resources: AppResources | None = None,
    server_clock: DbClock | None = None,
) -> FastAPI:
    """`server_clock`: the clock `X-Server-Time` reads (tests pass one with their own wall and monotonic
    clocks); by default a new `DbClock`, sampled while the resources are the process's own."""
    settings = settings or get_settings()
    clock = server_clock or DbClock()
    if settings.drop_env in ("staging", "production") and settings.api_surface == "all":
        # B12 D6 (ADR-017): the public LB reaches public processes only, the admin ingress admin ones only
        raise RuntimeError(
            f"API_SURFACE must be 'public' or 'admin' in {settings.drop_env}: "
            "one process per surface (ADR-017)"
        )
    configure_logging(settings.log_level, settings.log_json)
    quiet_websocket_request_lines()  # a refused WebSocket: uvicorn would log the client's IP and its query
    init_sentry(settings, "api")
    changes = DropChanges()  # B31a: what the cache's feed heard (app.state.drop_changes)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        quiet_websocket_request_lines()  # again: uvicorn may have (re)configured its loggers after create_app
        res = resources or await build_resources(settings)
        app.state.engine, app.state.telebirr, app.state.jwt_keys = res.engine, res.telebirr, res.jwt_keys
        app.state.admin_keys = res.admin_keys
        app.state.redis = res.redis  # B08: WebSocket tickets (None → POST /live/ticket answers 503)
        app.state.sms = res.sms  # B16: the phone login's codes
        app.state.limiter = RateLimiter(
            res.redis,
            op_timeout_s=settings.redis_op_timeout_ms / 1000,
            key_secret=settings.rate_limit_key_secret.encode("utf-8"),
        )
        app.state.telebirr_in_flight = InFlightCap(settings.telebirr_max_in_flight)
        app.state.topup_in_flight = InFlightCap(settings.topup_max_in_flight)  # B09: never starves logins
        app.state.public_log_in_flight = InFlightCap(
            settings.public_log_max_in_flight
        )  # B11: bids come first
        app.state.webhook_in_flight = QueuedCap(  # B09d: webhooks never take the connections bids need
            settings.webhook_max_in_flight, settings.webhook_slot_wait_s
        )
        app.state.webhook_finished = FinishedMessages()  # B09d: replays of finished messages cost nothing
        stop, sampler = asyncio.Event(), None
        feed = res.drop_feed if settings.public_read_cache_bytes else None
        try:
            if feed is not None:  # B31a (plan D7): never waited for; down, a copy lasts its N
                await want_drops(feed)
                feed.start(changes)
            if res.sample_clock:  # B18: the X-Server-Time estimate (display only; nothing else reads it)
                sampler = asyncio.create_task(
                    run_clock_sync(
                        clock,
                        db_clock_sampler(res.engine, within_s=clock_sample_bound_s(settings)),
                        stop,
                        every_s=settings.api_clock_sync_s,
                    ),
                    name=CLOCK_SYNC_TASK,
                )
            # B12 (ADR-017): the surface this process serves, readable in its log (a first line in every log)
            get_logger(__name__).info("api_started", surface=settings.api_surface, version=app.version)
            # B20d (ADR-021 §4): said at deploy, not at the first refusal (admin processes take no paid play)
            if not settings.paid_play_allowed and settings.api_surface != "admin":
                get_logger(__name__).warning(
                    "paid_play.off_at_start",
                    surface=settings.api_surface,
                    reason="production with SAFER_PLAY_ENABLED off: paid joins and bids answer 409 FLAG_OFF",
                )
            yield
        finally:
            stop.set()
            try:
                if feed is not None:
                    await feed.stop()
                if sampler is not None:  # a sample may be waiting on the database: it holds nothing to keep
                    sampler.cancel()
                    await asyncio.wait({sampler})  # never raises its CancelledError; lets ours through
            finally:  # also when our own shutdown is cancelled during that wait
                if res.owned:
                    await res.telebirr.aclose()
                    if res.sms is not None:
                        await res.sms.aclose()
                    await res.engine.dispose()
                    if res.redis is not None:
                        await res.redis.aclose()

    app = FastAPI(
        title="DROP API",
        version=contract_version(),
        docs_url="/docs" if settings.drop_env != "production" else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.drop_env != "production" else None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.limits = limits_from_settings(settings)
    app.state.drop_changes = changes
    install_problem_handlers(app)
    if settings.public_read_cache_bytes:  # B31 (plan D8): inside the guards, CORS and the headers
        app.add_middleware(
            SharedReadCache,
            max_bytes=settings.public_read_cache_bytes,
            route_path=_route_path,
            lead_bound_s=clock_sample_bound_s(settings),  # the longest one read should take
            changes=changes,  # B31a: a drop change ends the drop copies
        )
    # B28b: inside the guards (a path they refuse stays 404 whatever its size), outside the cache and routes
    app.add_middleware(
        BodyCap, public_bytes=settings.public_max_body_bytes, admin_bytes=settings.admin_max_body_bytes
    )
    app.add_middleware(RawPathGuard)
    app.add_middleware(SurfaceGuard, surface=settings.api_surface)  # B12 D6, before routing
    if settings.cors_origin_list:  # B18 (G5): outside the guards, so their problem answers are readable
        app.add_middleware(
            GuardedCORSMiddleware, surface=settings.api_surface, allow_origins=settings.cors_origin_list
        )
    # outside the guards and CORS: their answers are no-store and carry X-Server-Time too (contract)
    app.add_middleware(ResponseHeadersMiddleware, now_ms=clock.now_ms)
    app.add_middleware(RequestIdMiddleware)
    # Outermost (ADR-011): the client address for per-IP limits comes from X-Forwarded-For only when the peer
    # is one of TRUSTED_PROXY_IPS (the right-most untrusted hop). uvicorn runs with --no-proxy-headers, so
    # this is the only place the header is read.
    app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=settings.trusted_proxy_ips)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(build_v1_router())
    init_tracing(settings, "api", app)
    return app


app = create_app()

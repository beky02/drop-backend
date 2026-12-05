"""B18 (contract 0.13.1): CORS from an exact-origin allowlist and `X-Server-Time` on every API answer (plan
AC4, AC5). No database: the engine points at a closed port, so a route that reads it answers 503 +
Retry-After, one of the answers these headers must reach. The clock is a `DbClock` with injected wall and
monotonic clocks and a hand-made sample: no real clock is read (B13a).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, cast

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from starlette.middleware import Middleware
from starlette.routing import Route

from app.entrypoints.api import (
    AppResources,
    GuardedCORSMiddleware,
    RawPathGuard,
    ResponseHeadersMiddleware,
    SurfaceGuard,
    _cache_headers,
    create_app,
)
from app.modules.auth.interface import load_jwt_keys
from app.modules.live.interface import DbClock
from app.shared.config import Settings
from app.shared.db import create_engine
from app.shared.errors import UnhandledErrorMiddleware
from app.shared.logging import RequestIdMiddleware
from app.shared.shared_reads import SharedReadCache
from tests._keys import APP_ID, KeySet, mock_telebirr

ORIGIN = "https://app.drop.et"
OTHER = "https://evil.example"
EXPOSED = "Retry-After, X-Server-Time"


def _clock() -> DbClock:
    """The database 9,895 ms ahead of this host's monotonic clock, which reads 500: X-Server-Time is 10395."""
    clock = DbClock(wall=lambda: 1_000.0, mono=lambda: 500.0)
    clock.add_sample(100.0, 10_000.0, 110.0)
    return clock


def _app(keys: KeySet, *, clock: DbClock | None = None, **overrides: Any) -> TestClient:
    values: dict[str, Any] = {
        "drop_env": "test",
        "jwt_private_key_path": keys.jwt_private,
        "jwt_public_key_path": keys.jwt_public,
        "admin_jwt_public_key_path": keys.admin_public,
        "telebirr_mode": "mock",
        "telebirr_app_id": APP_ID,
    }
    settings = Settings(_env_file=None, **{**values, **overrides})
    engine = create_engine("postgresql+asyncpg://nobody:x@127.0.0.1:1/none")  # refused at once
    resources = AppResources(
        engine,
        mock_telebirr(keys).adapter,
        load_jwt_keys(keys.jwt_private, keys.jwt_public),
        admin_keys=load_jwt_keys(None, keys.admin_public),
    )
    app = create_app(settings, resources=resources, server_clock=clock or _clock())

    @app.get("/v1/boom", include_in_schema=False)
    async def boom() -> None:  # an unexpected error: the 500 passes through every middleware
        raise RuntimeError("boom")

    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def cors(telebirr_keys: KeySet) -> Iterator[TestClient]:
    with _app(telebirr_keys, cors_origins=f"http://localhost:3000,{ORIGIN}") as client:
        yield client


@pytest.fixture
def plain(telebirr_keys: KeySet) -> Iterator[TestClient]:
    with _app(telebirr_keys) as client:
        yield client


def _answers(client: TestClient, headers: dict[str, str] | None = None) -> dict[str, Any]:
    """One answer of each kind: 200, 401, a guard's 404, 422, 500, 503 + Retry-After (the closed database)."""
    h = headers or {}
    return {
        "200": client.get("/healthz", headers=h),
        "401": client.get("/v1/admin/drops", headers=h),
        "404": client.get("/v1/%61dmin/drops", headers=h),  # RawPathGuard, before routing
        "422": client.get("/v1/drops/not-a-uuid", headers=h),
        "500": client.get("/v1/boom", headers=h),
        "503": client.get("/v1/drops?status=live", headers=h),
    }


def test_server_time_on_every_answer(cors: TestClient, plain: TestClient) -> None:
    for client in (cors, plain):
        answers = _answers(client)
        assert {k: r.status_code for k, r in answers.items()} == {k: int(k) for k in answers}
        assert answers["503"].headers["retry-after"]
        for status, resp in answers.items():
            assert resp.headers["x-server-time"] == "10395", status
    preflight = cors.options("/v1/drops", headers={"Origin": ORIGIN, "Access-Control-Request-Method": "GET"})
    assert preflight.status_code == 200 and preflight.headers["x-server-time"] == "10395"


def test_server_time_follows_the_db_clock_estimate(telebirr_keys: KeySet) -> None:
    """The host clock until the first sample, then monotonic + the best (lowest round-trip) offset."""
    mono = [500.0]
    clock = DbClock(wall=lambda: 1_000.0, mono=lambda: mono[0])
    with _app(telebirr_keys, clock=clock) as client:
        assert client.get("/healthz").headers["x-server-time"] == "1000"  # no sample yet: the wall clock
        clock.add_sample(100.0, 10_000.0, 140.0)  # rtt 40: offset 9,880
        clock.add_sample(200.0, 10_200.0, 210.0)  # rtt 10: offset 9,995 wins
        mono[0] = 1_500.0
        assert client.get("/healthz").headers["x-server-time"] == "11495"


def test_cors_allowlisted_origin(cors: TestClient) -> None:
    for origin in (ORIGIN, "http://localhost:3000"):
        resp = cors.get("/healthz", headers={"Origin": origin})
        assert resp.headers["access-control-allow-origin"] == origin
        assert resp.headers["access-control-expose-headers"] == EXPOSED
        assert "Origin" in resp.headers["vary"]
        assert "access-control-allow-credentials" not in resp.headers


def test_cors_on_problem_answers(cors: TestClient) -> None:
    """CORS sits outside the guards and the error handlers: every problem is readable cross-origin, and so is
    a 503's Retry-After (request 010)."""
    for status, resp in _answers(cors, {"Origin": ORIGIN}).items():
        assert resp.headers["access-control-allow-origin"] == ORIGIN, status
        assert resp.headers["access-control-expose-headers"] == EXPOSED, status


def test_cors_preflight(cors: TestClient) -> None:
    for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        resp = cors.options(
            "/v1/drops/x/registrations",
            headers={
                "Origin": ORIGIN,
                "Access-Control-Request-Method": method,
                "Access-Control-Request-Headers": "authorization,content-type,idempotency-key,signup-token",
            },
        )
        assert resp.status_code == 200, method
        assert resp.headers["access-control-allow-origin"] == ORIGIN
        assert set(resp.headers["access-control-allow-methods"].split(", ")) == {
            "GET",
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
        }
        allowed = {h.strip().lower() for h in resp.headers["access-control-allow-headers"].split(",")}
        assert {"authorization", "content-type", "idempotency-key", "signup-token"} <= allowed
        assert resp.headers["access-control-max-age"] == "600"
        assert "access-control-allow-credentials" not in resp.headers
    refused = cors.options(
        "/v1/drops",
        headers={
            "Origin": ORIGIN,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "x-foo",
        },
    )
    assert refused.status_code == 400  # a header nobody sends


def test_cors_other_origin(cors: TestClient) -> None:
    for origin in (
        OTHER,
        "null",
        "https://app.drop.et.evil.example",
        "http://app.drop.et",
        "https://APP.drop.et",
    ):
        resp = cors.get("/healthz", headers={"Origin": origin})
        assert "access-control-allow-origin" not in resp.headers, origin
        preflight = cors.options(
            "/v1/drops", headers={"Origin": origin, "Access-Control-Request-Method": "GET"}
        )
        assert preflight.status_code == 400 and "access-control-allow-origin" not in preflight.headers


def test_no_cors_by_default(plain: TestClient) -> None:
    """G5: an empty allowlist adds no CORS middleware: no CORS header, and a preflight reaches the router."""
    resp = plain.get("/healthz", headers={"Origin": ORIGIN})
    assert not [k for k in resp.headers if k.lower().startswith("access-control-")]
    preflight = plain.options("/v1/drops", headers={"Origin": ORIGIN, "Access-Control-Request-Method": "GET"})
    assert preflight.status_code == 405
    assert not [k for k in preflight.headers if k.lower().startswith("access-control-")]


def test_cacheable_answers_vary_on_origin(cors: TestClient) -> None:
    """A CORS answer names its origin, so a shared cache must key public answers on Origin (`/config`, the
    anonymous drop reads); `/config`'s error is never cached."""
    config = cors.get("/v1/config", headers={"Origin": ORIGIN})  # the flags can't be read: 503
    assert config.status_code == 503
    assert config.headers["cache-control"] == "no-store" and config.headers["vary"] == "Origin"
    drops = cors.get("/v1/drops?status=live", headers={"Origin": ORIGIN})
    assert drops.headers["vary"] == "Authorization, Origin"
    assert (
        drops.status_code == 503 and drops.headers["cache-control"] == "no-store"
    )  # B19a: errors aren't cached


def _scope(path: str, *, method: str = "GET", token: bool = False) -> dict[str, Any]:
    headers = [(b"authorization", b"Bearer x")] if token else []
    return {"type": "http", "method": method, "path": path, "root_path": "", "headers": headers}


VARY = (b"vary", b"Authorization, Origin")
NO_STORE = (b"cache-control", b"no-store")
DROP = "0190d5c2-0000-7000-8000-000000000001"
# B31 (contract 0.13.35, plan D3): every shared read and its N
SHARED = [
    ("/v1/drops", 5),
    (f"/v1/drops/{DROP}", 5),
    ("/v1/drops/by-code/DR-7K2Q9", 5),
    ("/v1/drops/by-code/x", 5),  # a non-code is a 404: only its 200 could be shared, and it has none
    (f"/v1/drops/{DROP}/result", 30),
    ("/v1/winners", 10),
    ("/v1/polls/current", 30),  # B34a (0.13.43)
]


def _shared(max_age: int) -> list[tuple[bytes, bytes]]:
    return [(b"cache-control", f"public, max-age=0, s-maxage={max_age}".encode()), VARY]


@pytest.mark.parametrize(("path", "max_age"), SHARED)
def test_shared_reads_anonymous_200(path: str, max_age: int) -> None:
    """B31 (AC1): an anonymous 200 of a shared read is `public, max-age=0, s-maxage=N` (B19a: by-code is
    one)."""
    assert _cache_headers(_scope(path), 200) == _shared(max_age)
    assert _cache_headers(_scope(path, method="HEAD"), 200) == _shared(max_age)


@pytest.mark.parametrize(("path", "max_age"), SHARED)
def test_shared_reads_with_a_token_are_private(path: str, max_age: int) -> None:
    """B31 (AC2, D6): any Authorization header → `no-store`, `/winners` included (it ignores the token)."""
    assert _cache_headers(_scope(path, token=True), 200) == [NO_STORE, VARY]
    empty = {**_scope(path), "headers": [(b"Authorization", b"")]}
    assert _cache_headers(empty, 200) == [NO_STORE, VARY]


@pytest.mark.parametrize(("path", "max_age"), SHARED)
@pytest.mark.parametrize("status", [201, 204, 206, 301, 302, 304, 401, 403, 404, 409, 422, 429, 500, 503])
def test_shared_read_errors_are_no_store(path: str, max_age: int, status: int) -> None:
    """B19a (BACKLOG §4, the B18 follow-up), B31: only a 200 is shared; a 404 would otherwise be heuristically
    cacheable, and a drop published later would stay "not found" in a cache."""
    assert _cache_headers(_scope(path), status) == [NO_STORE, VARY]


@pytest.mark.parametrize(("path", "max_age"), SHARED)
def test_a_routes_no_store_wins(path: str, max_age: int) -> None:
    """B31 (AC3, D4): a route that answers with a `Cache-Control` of its own (a body showing a winner's mask)
    stays `no-store`."""
    assert _cache_headers(_scope(path), 200, [(b"cache-control", b"no-store")]) == [NO_STORE, VARY]
    assert _cache_headers(_scope(path), 200, [(b"Cache-Control", b"private")]) == [NO_STORE, VARY]
    assert _cache_headers(_scope(path), 200, [(b"content-type", b"application/json")]) == _shared(max_age)


@pytest.mark.parametrize(
    "path",
    [
        "/v1/drops/by-code/x/y",
        "/v1/drops/x/share",
        "/v1/drops/x/y",
        "/v1/drop",
        f"/v1/drops/{DROP}/bids",
        f"/v1/drops/{DROP}/me",
        "/v1/me/drops",
        "/v1/me",
        "/v1/winners/x",
        "/v1/public/drops/x/log.csv",
        "/v1/polls",  # B34a: only the current poll
        "/v1/polls/current/x",
        f"/v1/polls/{DROP}",
        f"/v1/polls/{DROP}/votes",
    ],
)
def test_other_paths_are_never_shared(path: str) -> None:
    assert _cache_headers(_scope(path), 200) == [NO_STORE]


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
def test_a_write_is_never_shared(method: str) -> None:
    for path in (
        "/v1/drops/by-code/DR-7K2Q9",
        f"/v1/drops/{DROP}/registrations",
        "/v1/winners",
        "/v1/polls/current",
    ):
        assert _cache_headers(_scope(path, method=method), 200) == [NO_STORE]


def test_health_and_config_are_unchanged() -> None:
    assert _cache_headers(_scope("/healthz"), 200) == []
    for status in (200, 304):
        assert _cache_headers(_scope("/v1/config"), status) == [
            (b"cache-control", b"public, max-age=60"),
            (b"vary", b"Origin"),
        ]
    assert _cache_headers(_scope("/v1/config"), 503) == [NO_STORE, (b"vary", b"Origin")]


# ---------------------------------------------------------------- B31: the cache in the whole app (AC8, AC10)
class _Clock:
    def __init__(self) -> None:
        self.t = 50.0

    def __call__(self) -> float:
        return self.t


def _winners_stand_in(client: TestClient, clock: _Clock) -> list[int]:
    """Puts a stand-in in front of the real `GET /v1/winners` (no database here) and the cache's clock under
    the test's hand. Call it before the client starts: its lifespan builds the middleware. Returns the call
    log."""
    app = client.app
    assert isinstance(app, FastAPI)
    calls: list[int] = []

    async def winners(request: Request) -> JSONResponse:
        calls.append(len(calls) + 1)
        return JSONResponse({"items": [], "nextCursor": None, "n": len(calls)})

    app.router.routes.insert(0, Route("/v1/winners", winners, methods=["GET"]))
    (cache,) = [m for m in app.user_middleware if _classes([m]) == [SharedReadCache]]
    cache.kwargs["now"] = clock
    return calls


def _classes(middleware: list[Middleware]) -> list[object]:
    """The middleware classes, outermost first (typed as plain objects: Starlette types them as factories)."""
    return [cast(object, m.cls) for m in middleware]


def test_the_cache_is_inside_the_guards_and_off_at_zero(telebirr_keys: KeySet) -> None:
    """D8: inside the guards, CORS, the response headers and the request id; only the unhandled-error
    middleware is inside it (a route that raises reaches it as a 500, never kept)."""
    with _app(telebirr_keys, cors_origins=ORIGIN) as client:
        assert isinstance(client.app, FastAPI)
        classes = _classes(client.app.user_middleware)
        assert classes[-2:] == [SharedReadCache, UnhandledErrorMiddleware]
        outer: list[object] = [RawPathGuard, SurfaceGuard, GuardedCORSMiddleware, ResponseHeadersMiddleware]
        outer.append(RequestIdMiddleware)
        assert all(classes.index(c) < classes.index(SharedReadCache) for c in outer)
        assert client.app.user_middleware[-2].kwargs["max_bytes"] == 4 * 1024 * 1024
        assert client.app.user_middleware[-2].kwargs["lead_bound_s"] == 5  # pool 2 s + connect 2 s + 1
    with _app(telebirr_keys, public_read_cache_bytes=0) as client:
        assert isinstance(client.app, FastAPI)
        assert SharedReadCache not in _classes(client.app.user_middleware)


def test_a_replay_gets_fresh_outer_headers(telebirr_keys: KeySet) -> None:
    """AC10: a replayed answer gets its own CORS origin, request id, server time and the shared Cache-Control;
    a token request runs the route and is `no-store`."""
    mono = [500.0]
    server = DbClock(wall=lambda: 1_000.0, mono=lambda: mono[0])
    server.add_sample(100.0, 10_000.0, 110.0)
    clock = _Clock()
    client = _app(telebirr_keys, clock=server, cors_origins=f"http://localhost:3000,{ORIGIN}")
    calls = _winners_stand_in(client, clock)
    with client:
        first = client.get("/v1/winners", headers={"Origin": ORIGIN})
        mono[0], clock.t = 1_500.0, 52.5
        replay = client.get("/v1/winners", headers={"Origin": "http://localhost:3000"})
        assert calls == [1] and replay.json() == first.json() == {"items": [], "nextCursor": None, "n": 1}
        for resp in (first, replay):
            assert resp.status_code == 200
            assert resp.headers["cache-control"] == "public, max-age=0, s-maxage=10"
            assert resp.headers["vary"] == "Authorization, Origin"
        assert first.headers["access-control-allow-origin"] == ORIGIN
        assert replay.headers["access-control-allow-origin"] == "http://localhost:3000"
        assert first.headers["x-request-id"] != replay.headers["x-request-id"]
        assert (first.headers["x-server-time"], replay.headers["x-server-time"]) == ("10395", "11395")
        assert "age" not in first.headers and replay.headers["age"] == "3"  # 2.5 s, rounded up
        with_token = client.get("/v1/winners", headers={"Origin": ORIGIN, "Authorization": "Bearer x"})
        assert calls == [1, 2] and with_token.json()["n"] == 2
        assert with_token.headers["cache-control"] == "no-store" and "age" not in with_token.headers
        clock.t = 60.0  # N = 10 from the first request's start
        assert client.get("/v1/winners").json()["n"] == 3


def test_a_refused_path_never_reaches_the_cache(telebirr_keys: KeySet) -> None:
    """The guards run first: a public process answers 404 to an admin path whatever the cache holds."""
    client = _app(telebirr_keys, api_surface="public")
    _winners_stand_in(client, _Clock())
    with client:
        assert client.get("/v1/winners").status_code == 200
        assert client.get("/v1/%61dmin/drops").status_code == 404
        assert client.get("/v1/admin/drops").status_code == 404


@pytest.mark.parametrize(
    ("surface", "path"),
    [
        ("public", "/v1/admin/drops"),
        ("public", "/v1/ADMIN/drops"),
        ("admin", "/v1/drops"),
        ("all", "/v1/%61dmin/drops"),  # RawPathGuard
        ("all", "/v1/webhooks%2Ftelebirr%2Fpayment"),
    ],
)
def test_a_preflight_never_skips_the_guards(telebirr_keys: KeySet, surface: str, path: str) -> None:
    """Security review M1: a preflight for a path a guard refuses gets the guard's 404 (readable, with the
    CORS headers), not CORS's 200, so ADR-017's "404 to every admin path" holds for OPTIONS too."""
    with _app(telebirr_keys, cors_origins=ORIGIN, api_surface=surface) as client:
        resp = client.options(path, headers={"Origin": ORIGIN, "Access-Control-Request-Method": "GET"})
        assert resp.status_code == 404 and resp.json()["code"] == "NOT_FOUND"
        assert resp.headers["access-control-allow-origin"] == ORIGIN
        assert "access-control-allow-methods" not in resp.headers  # not a preflight answer

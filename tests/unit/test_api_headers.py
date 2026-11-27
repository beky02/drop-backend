"""B18 (contract 0.13.1): CORS from an exact-origin allowlist and `X-Server-Time` on every API answer (plan
AC4, AC5). No database: the engine points at a closed port, so a route that reads it answers 503 +
Retry-After, one of the answers these headers must reach. The clock is a `DbClock` with injected wall and
monotonic clocks and a hand-made sample: no real clock is read (B13a).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.entrypoints.api import AppResources, _cache_headers, create_app
from app.modules.auth.interface import load_jwt_keys
from app.modules.live.interface import DbClock
from app.shared.config import Settings
from app.shared.db import create_engine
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


@pytest.mark.parametrize(
    "path", ["/v1/drops", "/v1/drops/x", "/v1/drops/by-code/DR-7K2Q9", "/v1/drops/by-code/x"]
)
def test_by_code_is_a_public_read(path: str) -> None:
    """B19a (contract 0.13.7): an anonymous 200 of a drop read (by-code among them) may be cached."""
    assert _cache_headers(_scope(path), 200) == [VARY]
    assert _cache_headers(_scope(path, method="HEAD"), 200) == [VARY]
    assert _cache_headers(_scope(path, token=True), 200) == [NO_STORE, VARY]


@pytest.mark.parametrize("path", ["/v1/drops", "/v1/drops/x", "/v1/drops/by-code/DR-7K2Q9"])
@pytest.mark.parametrize("status", [201, 304, 401, 403, 404, 422, 429, 500, 503])
def test_public_read_errors_are_no_store(path: str, status: int) -> None:
    """B19a (BACKLOG §4, the B18 follow-up): only a 200 goes out without `no-store`; a 404 would otherwise be
    heuristically cacheable, and a drop published later would stay "not found" in a cache."""
    assert _cache_headers(_scope(path), status) == [NO_STORE, VARY]


@pytest.mark.parametrize("path", ["/v1/drops/by-code/x/y", "/v1/drops/x/share", "/v1/drops/x/y", "/v1/drop"])
def test_other_drop_paths_are_never_cached(path: str) -> None:
    assert _cache_headers(_scope(path), 200) == [NO_STORE]


def test_a_write_to_a_drop_path_is_never_cached() -> None:
    assert _cache_headers(_scope("/v1/drops/by-code/DR-7K2Q9", method="POST"), 200) == [NO_STORE]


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

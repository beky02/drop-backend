"""B12 D6 (ADR-017): an API process serves the public routes or the admin routes, never both, in staging
and production (`API_SURFACE`). A public load balancer that forwards an admin path by mistake reaches no
admin route.

None of these requests reaches the database (the engine points at a closed port): the guard answers before
routing, and the routes that do run fail on validation or on the admin token first.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import structlog
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.entrypoints.api import AppResources, create_app
from app.modules.auth.interface import load_jwt_keys
from app.shared.config import Env, Settings
from app.shared.db import create_engine
from app.shared.logging import WebSocketRequestLineFilter
from tests._keys import APP_ID, KeySet, mock_telebirr

CONTRACT_VERSION = yaml.safe_load(
    (Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml").read_text(encoding="utf-8")
)["info"]["version"]
ADMIN_SPELLINGS = (
    "/v1/admin",
    "/v1/admin/drops",
    "/v1/admin/drops/",
    "/v1/ADMIN/drops",
    "/V1/admin/drops",
    "//v1/admin/drops",
    "/v1//admin/drops",
    "/v1/%61dmin/drops",
    "/v1/admin%2Fdrops",
    "/v1/admin/products",  # B29
    "/v1/ADMIN/products",
)
PUBLIC_PATHS = (
    "/v1/drops",
    "/v1/drops/not-a-uuid",
    "/v1/auth/telebirr",
    "/v1/me",
    "/v1/live/ticket",
    "/v1/public/hash/daily/2026-11-25",
    "/v1/webhooks/telebirr/payment",
    "/docs",
    "/openapi.json",
)


def _settings(keys: KeySet, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "drop_env": "test",
        "jwt_private_key_path": keys.jwt_private,
        "jwt_public_key_path": keys.jwt_public,
        "admin_jwt_public_key_path": keys.admin_public,
        "telebirr_mode": "mock",
        "telebirr_app_id": APP_ID,
    }
    return Settings(_env_file=None, **{**values, **overrides})


def _resources(keys: KeySet) -> AppResources:
    engine = create_engine("postgresql+asyncpg://nobody:x@127.0.0.1:1/none")  # never reached
    return AppResources(
        engine,
        mock_telebirr(keys).adapter,  # never called by these requests
        load_jwt_keys(keys.jwt_private, keys.jwt_public),
        admin_keys=load_jwt_keys(None, keys.admin_public),
    )


@pytest.fixture
def client_for(telebirr_keys: KeySet) -> Iterator[Any]:
    clients: list[TestClient] = []

    def build(surface: str) -> TestClient:
        settings = _settings(telebirr_keys, api_surface=surface)
        client = TestClient(
            create_app(settings, resources=_resources(telebirr_keys)), raise_server_exceptions=False
        )
        client.__enter__()
        clients.append(client)
        return client

    yield build
    for client in clients:
        client.__exit__(None, None, None)


def _not_found(response: Any) -> bool:
    return bool(response.status_code == 404 and response.json().get("code") == "NOT_FOUND")


@pytest.mark.parametrize("path", ADMIN_SPELLINGS)
@pytest.mark.parametrize("method", ["GET", "POST", "PATCH"])
def test_a_public_process_never_reaches_an_admin_route(client_for: Any, path: str, method: str) -> None:
    client = client_for("public")
    assert _not_found(client.request(method, path))
    assert _not_found(client.get("/v1/admin/drops"))  # the plain spelling too: 404, not 401


def test_a_public_process_serves_the_public_routes(client_for: Any) -> None:
    client = client_for("public")
    assert client.get("/healthz").status_code == 200
    assert client.get("/v1/drops/not-a-uuid").status_code == 422  # routed: validation answers
    assert client.post("/v1/auth/refresh", json={}).status_code == 422
    assert _not_found(client.get("/v1/admin/drops"))


@pytest.mark.parametrize("surface", ["public", "admin", "all"])
def test_a_process_logs_the_surface_it_serves(telebirr_keys: KeySet, surface: str) -> None:
    """ops can tell from the log which surface a process serves; and every process's log has a line, so the
    B12 runs' PII scan can tell an empty capture from a quiet process."""
    app = create_app(_settings(telebirr_keys, api_surface=surface), resources=_resources(telebirr_keys))
    with structlog.testing.capture_logs() as logs, TestClient(app):  # the app set logging up: capture now
        pass
    started = [line for line in logs if line["event"] == "api_started"]
    assert [(line["surface"], line["version"]) for line in started] == [(surface, app.version)]
    assert app.version == CONTRACT_VERSION  # held to the contract (test_contract_valid checks the same)


@pytest.mark.parametrize(
    ("env", "safer_play", "surface", "warned"),
    [
        ("production", False, "public", True),
        ("production", False, "admin", False),  # an admin process takes no join or bid (security review m2)
        ("production", True, "public", False),
        ("staging", False, "public", False),
        ("test", False, "all", False),
    ],
)
def test_a_process_warns_at_start_when_it_takes_no_paid_play(
    telebirr_keys: KeySet, env: Env, safer_play: bool, surface: str, warned: bool
) -> None:
    """B20d (plan D5, ADR-021 §4): a production public process with safer play off says at start that paid
    joins and bids answer 409 FLAG_OFF, before the first refusal does, with nothing personal in the line. The
    deployed settings are copies: a validated production `Settings` needs production keys and services."""
    settings = _settings(telebirr_keys, api_surface=surface).model_copy(
        update={"drop_env": env, "safer_play_enabled": safer_play}
    )
    app = create_app(settings, resources=_resources(telebirr_keys))
    with structlog.testing.capture_logs() as logs, TestClient(app):  # the app set logging up: capture now
        pass
    refused = [line for line in logs if line["event"] == "paid_play.off_at_start"]
    assert len(refused) == int(warned)
    if warned:
        assert refused[0]["log_level"] == "warning" and refused[0]["surface"] == surface
        assert (
            set(refused[0]) == {"event", "log_level", "surface", "reason"}
            and "FLAG_OFF" in refused[0]["reason"]
        )


def test_the_api_drops_uvicorns_websocket_request_lines(telebirr_keys: KeySet) -> None:
    """B12 security re-review L3: a refused WebSocket makes uvicorn log `<ip> - "WebSocket <path?query>"` on
    `uvicorn.error`, a ticket included; the API drops those lines as the gateway does."""
    logger = logging.getLogger("uvicorn.error")
    logger.filters = [f for f in logger.filters if not isinstance(f, WebSocketRequestLineFilter)]
    create_app(_settings(telebirr_keys, api_surface="public"), resources=_resources(telebirr_keys))
    assert any(isinstance(f, WebSocketRequestLineFilter) for f in logger.filters)


@pytest.mark.parametrize("path", PUBLIC_PATHS)
def test_an_admin_process_serves_nothing_public(client_for: Any, path: str) -> None:
    client = client_for("admin")
    assert _not_found(client.get(path))
    assert _not_found(client.post(path, json={}))


def test_an_admin_process_serves_the_admin_routes(client_for: Any) -> None:
    client = client_for("admin")
    assert client.get("/healthz").status_code == 200
    assert _not_found(client.get("/v1/drops/not-a-uuid"))  # and nothing else (see the test above)
    r = client.get("/v1/admin/drops")  # routed: the admin token check answers first
    assert (r.status_code, r.json()["code"]) == (401, "UNAUTHENTICATED")
    assert _not_found(client.get("/v1/%61dmin/drops"))  # B05's guard still holds on the admin surface
    for method in ("GET", "POST"):  # B29: the catalogue too
        r = client.request(method, "/v1/admin/products")
        assert (r.status_code, r.json()["code"]) == (401, "UNAUTHENTICATED")


def test_dev_and_test_serve_both(client_for: Any) -> None:
    """The default (`all`): one process for both, as dev and the tests run today."""
    client = client_for("all")
    assert client.get("/v1/admin/drops").status_code == 401
    assert client.get("/v1/drops/not-a-uuid").status_code == 422


@pytest.mark.parametrize("env", ["staging", "production"])
def test_staging_and_production_refuse_both_on_one_process(env: Env) -> None:
    with pytest.raises(RuntimeError, match="API_SURFACE"):
        create_app(Settings.model_construct(drop_env=env, api_surface="all"))
    for surface in ("public", "admin"):
        app = create_app(Settings.model_construct(drop_env=env, api_surface=surface))
        assert isinstance(app, FastAPI)


def test_the_setting() -> None:
    assert Settings(_env_file=None).api_surface == "all"
    for surface in ("public", "admin", "all"):
        assert Settings(_env_file=None, api_surface=surface).api_surface == surface
    with pytest.raises(ValidationError, match="api_surface"):
        Settings(_env_file=None, api_surface="both")


# ------------------------------------------------------------------ B12 security review M1, M2, L6, L4
async def _through(guard_cls: Any, scope: dict[str, Any], **kwargs: Any) -> tuple[bool, list[dict[str, Any]]]:
    """Runs one ASGI scope through a guard: (did the app behind it run, what the guard sent)."""
    reached: list[bool] = []
    sent: list[dict[str, Any]] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        reached.append(True)

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b""}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    await guard_cls(app, **kwargs)(scope, receive, send)
    return bool(reached), sent


def _scope(path: str, *, root_path: str = "", raw: bytes | None = None, kind: str = "http") -> dict[str, Any]:
    """As uvicorn 0.54 builds it (`h11_impl.py`): `path` is `root_path` + the decoded target, and `raw_path`
    is `root_path` + the target as sent."""
    target = path[len(root_path) :] if root_path else path
    return {
        "type": kind,
        "path": path,
        "root_path": root_path,
        "raw_path": root_path.encode() + (raw if raw is not None else target.encode()),
        "method": "GET",
        "headers": [],
    }


@pytest.mark.parametrize("surface", ["public", "admin"])
async def test_a_root_path_hides_nothing_from_the_surface_guard(surface: str) -> None:
    """M2: with `--root-path /api` uvicorn sends `/api/v1/admin/drops`; Starlette routes `/v1/admin/drops`."""
    from app.entrypoints.api import SurfaceGuard

    admin_path = _scope("/api/v1/admin/drops", root_path="/api")
    public_path = _scope("/api/v1/drops", root_path="/api")
    health = _scope("/api/healthz", root_path="/api")
    reached = {}
    for name, scope in (("admin", admin_path), ("public", public_path), ("health", health)):
        reached[name] = (await _through(SurfaceGuard, scope, surface=surface))[0]
    if surface == "public":
        assert reached == {"admin": False, "public": True, "health": True}
    else:
        assert reached == {"admin": True, "public": False, "health": True}


async def test_under_a_root_path_the_raw_path_guard_refuses_every_admin_path() -> None:
    """uvicorn puts `root_path` in front of `raw_path` too, so no raw path equals the route path: every
    guarded path is refused, the plain spelling included. That fails closed, and loudly (an admin process
    would answer 404 to everything); no deployment uses a root_path (B12 security re-review L7)."""
    from app.entrypoints.api import RawPathGuard

    encoded = _scope("/api/v1/admin/drops", root_path="/api", raw=b"/v1/%61dmin/drops")
    plain = _scope("/api/v1/admin/drops", root_path="/api")
    assert (await _through(RawPathGuard, encoded))[0] is False
    assert (await _through(RawPathGuard, plain))[0] is False
    assert (await _through(RawPathGuard, _scope("/v1/admin/drops")))[0] is True  # without one: served


@pytest.mark.parametrize("surface", ["public", "admin"])
@pytest.mark.parametrize(
    "path", ["/v1/admin/../drops", "/v1/drops/./x", "/v1/admin/drops/..", "/v1/./admin/drops"]
)
async def test_dot_segments_are_refused(surface: str, path: str) -> None:
    """M1: nginx matches with dot segments resolved but forwards them as sent; nothing here has one."""
    from app.entrypoints.api import SurfaceGuard

    reached, sent = await _through(SurfaceGuard, _scope(path), surface=surface)
    assert reached is False
    assert sent[0]["status"] == 404


async def test_a_refused_websocket_is_closed_not_dropped() -> None:
    """L6: returning without a message makes uvicorn log an error and answer 500; a close before the
    handshake is a clean 403."""
    from app.entrypoints.api import RawPathGuard, SurfaceGuard

    for guard, kwargs, path in (
        (SurfaceGuard, {"surface": "public"}, "/v1/admin/drops"),
        (RawPathGuard, {}, "/v1/%61dmin/drops"),
    ):
        scope = _scope(path.replace("%61", "a"), raw=path.encode(), kind="websocket")
        reached, sent = await _through(guard, scope, **kwargs)
        assert reached is False
        assert sent == [{"type": "websocket.close", "code": 1008}]


def test_the_guards_404s_are_no_store(client_for: Any) -> None:
    """Contract L6: `Cache-Control: no-store` on every response but anonymous drop reads, the guards' too."""
    client = client_for("public")
    r = client.get("/v1/admin/drops")
    assert r.status_code == 404
    assert r.headers["cache-control"] == "no-store"
    encoded = client.get("/v1/%61dmin/drops")
    assert encoded.headers["cache-control"] == "no-store"

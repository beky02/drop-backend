"""B12 D6 (ADR-017): an API process serves the public routes or the admin routes, never both, in staging
and production (`API_SURFACE`). A public load balancer that forwards an admin path by mistake reaches no
admin route.

None of these requests reaches the database (the engine points at a closed port): the guard answers before
routing, and the routes that do run fail on validation or on the admin token first.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.entrypoints.api import AppResources, create_app
from app.modules.auth.interface import load_jwt_keys
from app.shared.config import Settings
from app.shared.db import create_engine
from tests._keys import APP_ID, KeySet, mock_telebirr

TODO = pytest.mark.xfail(strict=True, reason="B12 D6: not built yet")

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


@pytest.fixture
def client_for(telebirr_keys: KeySet) -> Iterator[Any]:
    clients: list[TestClient] = []

    def build(surface: str) -> TestClient:
        settings = _settings(telebirr_keys, api_surface=surface)
        engine = create_engine("postgresql+asyncpg://nobody:x@127.0.0.1:1/none")  # never reached
        resources = AppResources(
            engine,
            mock_telebirr(telebirr_keys).adapter,  # never called by these requests
            load_jwt_keys(telebirr_keys.jwt_private, telebirr_keys.jwt_public),
            admin_keys=load_jwt_keys(None, telebirr_keys.admin_public),
        )
        client = TestClient(create_app(settings, resources=resources), raise_server_exceptions=False)
        client.__enter__()
        clients.append(client)
        return client

    yield build
    for client in clients:
        client.__exit__(None, None, None)


def _not_found(response: Any) -> bool:
    return bool(response.status_code == 404 and response.json().get("code") == "NOT_FOUND")


@TODO
@pytest.mark.parametrize("path", ADMIN_SPELLINGS)
@pytest.mark.parametrize("method", ["GET", "POST", "PATCH"])
def test_a_public_process_never_reaches_an_admin_route(client_for: Any, path: str, method: str) -> None:
    client = client_for("public")
    assert _not_found(client.request(method, path))
    assert _not_found(client.get("/v1/admin/drops"))  # the plain spelling too: 404, not 401


@TODO
def test_a_public_process_serves_the_public_routes(client_for: Any) -> None:
    client = client_for("public")
    assert client.get("/healthz").status_code == 200
    assert client.get("/v1/drops/not-a-uuid").status_code == 422  # routed: validation answers
    assert client.post("/v1/auth/refresh", json={}).status_code == 422
    assert _not_found(client.get("/v1/admin/drops"))


@TODO
@pytest.mark.parametrize("path", PUBLIC_PATHS)
def test_an_admin_process_serves_nothing_public(client_for: Any, path: str) -> None:
    client = client_for("admin")
    assert _not_found(client.get(path))
    assert _not_found(client.post(path, json={}))


@TODO
def test_an_admin_process_serves_the_admin_routes(client_for: Any) -> None:
    client = client_for("admin")
    assert client.get("/healthz").status_code == 200
    assert _not_found(client.get("/v1/drops/not-a-uuid"))  # and nothing else (see the test above)
    r = client.get("/v1/admin/drops")  # routed: the admin token check answers first
    assert (r.status_code, r.json()["code"]) == (401, "UNAUTHENTICATED")
    assert _not_found(client.get("/v1/%61dmin/drops"))  # B05's guard still holds on the admin surface


def test_dev_and_test_serve_both(client_for: Any) -> None:
    """The default (`all`): one process for both, as dev and the tests run today."""
    client = client_for("all")
    assert client.get("/v1/admin/drops").status_code == 401
    assert client.get("/v1/drops/not-a-uuid").status_code == 422


@TODO
@pytest.mark.parametrize("env", ["staging", "production"])
def test_staging_and_production_refuse_both_on_one_process(env: str) -> None:
    with pytest.raises(RuntimeError, match="API_SURFACE"):
        create_app(Settings.model_construct(drop_env=env, api_surface="all"))
    for surface in ("public", "admin"):
        app = create_app(Settings.model_construct(drop_env=env, api_surface=surface))
        assert isinstance(app, FastAPI)


@TODO
def test_the_setting() -> None:
    assert Settings(_env_file=None).api_surface == "all"
    for surface in ("public", "admin", "all"):
        assert Settings(_env_file=None, api_surface=surface).api_surface == surface
    with pytest.raises(ValidationError, match="api_surface"):
        Settings(_env_file=None, api_surface="both")

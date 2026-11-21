"""B05 admin auth over HTTP: separate audience and key, `role` claim, role matrix (ADR-010, PRD §8)."""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.entrypoints.api import AppResources, create_app, load_admin_keys
from app.modules.auth.interface import load_jwt_keys
from tests._api import ApiRig, api_settings
from tests._db import DbUrls
from tests._keys import KeySet, mock_telebirr
from tools.admin_token import mint_admin_token

pytestmark = pytest.mark.slow

ROUTES = ("create", "list", "publish")
ALLOWED = {
    "create": {"ADMIN", "OPS"},
    "publish": {"ADMIN", "OPS"},
    "list": {"ADMIN", "OPS", "FINANCE", "COMPLIANCE"},
}


async def _call(api: ApiRig, route: str, headers: dict[str, str], drop_id: str | None = None) -> Any:
    if route == "create":
        return await api.client.post("/v1/admin/drops", json=await api.drop_body(), headers=headers)
    if route == "list":
        return await api.client.get("/v1/admin/drops", headers=headers)
    return await api.client.post(
        f"/v1/admin/drops/{drop_id}/publish", json={"reason": "go live"}, headers=headers
    )


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())}


@pytest.mark.parametrize("route", ROUTES)
async def test_no_or_bad_admin_token_401(api: ApiRig, route: str) -> None:
    drop = (await api.create_drop())["id"] if route == "publish" else None
    user = await api.consented_session()
    assert api.admin_signer is not None
    now = int(time.time())
    user_key = api.jwt_keys.private
    assert user_key is not None
    bad_tokens = {
        "none": None,
        "user_session": user["accessToken"],
        "expired": mint_admin_token(api.admin_signer, role="ADMIN", iat=now - 4000, ttl_s=3000),
        "too_long_lived": mint_admin_token(api.admin_signer, role="ADMIN", ttl_s=3601),
        "wrong_issuer": mint_admin_token(api.admin_signer, role="ADMIN", issuer="drop-api"),
        "user_audience": mint_admin_token(api.admin_signer, role="ADMIN", audience="drop-miniapp"),
        "signed_with_user_key": mint_admin_token(user_key, role="ADMIN"),
        "unknown_role": mint_admin_token(api.admin_signer, role="ROOT"),
        "id_token_typ": mint_admin_token(api.admin_signer, role="ADMIN", headers={"typ": "JWT"}),
        "no_typ": mint_admin_token(api.admin_signer, role="ADMIN", headers={"kid": "x"}),
    }
    for name, token in bad_tokens.items():
        headers = {"Idempotency-Key": str(uuid.uuid4())} if token is None else _bearer(token)
        resp = await _call(api, route, headers, drop)
        assert (resp.status_code, resp.json()["code"]) == (401, "UNAUTHENTICATED"), name


@pytest.mark.parametrize("role", ["ADMIN", "OPS", "FINANCE", "SUPPORT", "COMPLIANCE"])
@pytest.mark.parametrize("route", ROUTES)
async def test_role_matrix(api: ApiRig, route: str, role: str) -> None:
    drop = (await api.create_drop())["id"] if route == "publish" else None
    resp = await _call(api, route, api.admin_headers(role), drop)
    if role in ALLOWED[route]:
        assert resp.status_code in (200, 201), resp.text
    else:
        assert (resp.status_code, resp.json()["code"]) == (403, "FORBIDDEN")


@pytest.mark.parametrize(
    "path",
    ["/v1/%61dmin/drops", "/v1/admin%2Fdrops", "/v1/adm%69n/drops", "/v1/ADMIN/drops", "/v1/Admin/drops"],
)
async def test_encoded_or_odd_admin_paths_404(api: ApiRig, path: str) -> None:
    """Security review M1: an admin path that isn't spelled plainly never reaches the admin router."""
    plain = await api.client.get("/v1/admin/drops", headers=api.admin_headers("ADMIN"))
    assert plain.status_code == 200
    resp = await api.client.get(path, headers=api.admin_headers("ADMIN"))
    assert (resp.status_code, resp.json()["code"]) == (404, "NOT_FOUND"), path


async def test_admin_token_is_not_a_user_token(api: ApiRig) -> None:
    headers = api.admin_headers("ADMIN")
    for path in ("/v1/me", f"/v1/drops/{uuid.uuid4()}/me"):
        resp = await api.client.get(path, headers=headers)
        assert (resp.status_code, resp.json()["code"]) == (401, "UNAUTHENTICATED"), path


@pytest.fixture
async def api_without_admin_key(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet
) -> AsyncIterator[ApiRig]:
    import httpx

    settings = api_settings(telebirr_keys, clean_db, admin_jwt_public_key_path=None)
    rig = mock_telebirr(telebirr_keys)
    jwt_keys = load_jwt_keys(telebirr_keys.jwt_private, telebirr_keys.jwt_public)
    app = create_app(settings, resources=AppResources(app_engine, rig.adapter, jwt_keys))
    lifespan = app.router.lifespan_context(app)
    await lifespan.__aenter__()
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api")
    from tools.admin_token import load_signing_key

    yield ApiRig(
        client,
        rig,
        settings,
        jwt_keys,
        app_engine,
        admin_signer=load_signing_key(telebirr_keys.admin_private),
    )
    await client.aclose()
    await rig.adapter.aclose()
    await lifespan.__aexit__(None, None, None)


async def test_unconfigured_admin_key_fails_closed(api_without_admin_key: ApiRig) -> None:
    resp = await api_without_admin_key.client.get(
        "/v1/admin/drops", headers=api_without_admin_key.admin_headers("ADMIN")
    )
    assert (resp.status_code, resp.json()["code"]) == (401, "UNAUTHENTICATED")


def test_admin_key_must_differ_from_user_key(telebirr_keys: KeySet, clean_db: DbUrls) -> None:
    jwt_keys = load_jwt_keys(telebirr_keys.jwt_private, telebirr_keys.jwt_public)
    same = api_settings(telebirr_keys, clean_db, admin_jwt_public_key_path=telebirr_keys.jwt_public)
    with pytest.raises(RuntimeError, match="own key"):
        load_admin_keys(same, jwt_keys)
    ok = api_settings(telebirr_keys, clean_db)
    loaded = load_admin_keys(ok, jwt_keys)
    assert loaded is not None and loaded.kid != jwt_keys.kid
    assert (
        load_admin_keys(api_settings(telebirr_keys, clean_db, admin_jwt_public_key_path=None), jwt_keys)
        is None
    )

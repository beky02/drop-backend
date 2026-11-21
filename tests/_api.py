"""The real API app on the Testcontainers DB with the telebirr mock wired in-process (no sockets).

`api` fixture → `ApiRig`: an `httpx.AsyncClient` on the app (lifespan run with injected resources), the mock
rig (server + adapter + notify sink) and helpers to log in, accept consent and call writes with a fresh
Idempotency-Key.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.entrypoints.api import AppResources, create_app
from app.modules.auth.interface import JwtKeys, load_jwt_keys
from app.shared.config import Settings
from tests._db import DbUrls
from tests._keys import APP_ID, KeySet, MockTelebirrRig, mock_telebirr

CONSENT_VERSION = "2026-11-19"
MSISDN = "251912345642"


def api_settings(keys: KeySet, urls: DbUrls, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "drop_env": "test",
        "database_url": urls.app,
        "jwt_private_key_path": keys.jwt_private,
        "jwt_public_key_path": keys.jwt_public,
        "telebirr_mode": "mock",
        "telebirr_app_id": APP_ID,
        "telebirr_private_key_path": keys.merchant_private_path,
        "telebirr_public_key_path": keys.telebirr_public_path,
        "consent_version": CONSENT_VERSION,
        "log_json": True,
        "log_level": "DEBUG",
    }
    return Settings(_env_file=None, **{**values, **overrides})


@dataclass
class ApiRig:
    client: httpx.AsyncClient
    telebirr: MockTelebirrRig
    settings: Settings
    jwt_keys: JwtKeys
    engine: AsyncEngine

    async def login(self, msisdn: str = MSISDN, suffix: str = "") -> dict[str, Any]:
        resp = await self.client.post("/v1/auth/telebirr", json={"authCode": f"test-{msisdn}{suffix}"})
        assert resp.status_code == 200, resp.text
        body: dict[str, Any] = resp.json()
        return body

    @staticmethod
    def bearer(session: dict[str, Any]) -> dict[str, str]:
        return {"Authorization": f"Bearer {session['accessToken']}"}

    def write_headers(self, session: dict[str, Any], key: uuid.UUID | None = None) -> dict[str, str]:
        return {**self.bearer(session), "Idempotency-Key": str(key or uuid.uuid4())}

    async def consent(self, session: dict[str, Any]) -> None:
        resp = await self.client.post(
            "/v1/me/consent",
            json={"version": CONSENT_VERSION, "isAdult": True},
            headers=self.write_headers(session),
        )
        assert resp.status_code == 204, resp.text

    async def consented_session(self, msisdn: str = MSISDN) -> dict[str, Any]:
        session = await self.login(msisdn)
        await self.consent(session)
        return session

    async def me(self, session: dict[str, Any]) -> dict[str, Any]:
        resp = await self.client.get("/v1/me", headers=self.bearer(session))
        assert resp.status_code == 200, resp.text
        body: dict[str, Any] = resp.json()
        return body


async def start_api(engine: AsyncEngine, keys: KeySet, urls: DbUrls, **overrides: Any) -> tuple[ApiRig, Any]:
    settings = api_settings(keys, urls, **overrides)
    rig = mock_telebirr(keys)
    jwt_keys = load_jwt_keys(keys.jwt_private, keys.jwt_public)
    app = create_app(settings, resources=AppResources(engine, rig.adapter, jwt_keys))
    lifespan = app.router.lifespan_context(app)
    await lifespan.__aenter__()
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api")
    return ApiRig(client, rig, settings, jwt_keys, engine), lifespan


@pytest.fixture
async def api(app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet) -> AsyncIterator[ApiRig]:
    rig, lifespan = await start_api(app_engine, telebirr_keys, clean_db)
    try:
        yield rig
    finally:
        await rig.client.aclose()
        await rig.telebirr.adapter.aclose()
        await lifespan.__aexit__(None, None, None)

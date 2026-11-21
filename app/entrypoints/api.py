"""REST API process: `uvicorn app.entrypoints.api:app`.

Every route under `/v1` must exist in `contracts/openapi.yaml` (tests/contract). Infra routes
(`/healthz`) live outside `/v1` and are listed in `tools/contract_drift.INFRA_OPS`.

Startup (lifespan) builds the process resources: the app-role engine, the JWT keys and the telebirr adapter
(by `TELEBIRR_MODE`). It also refuses to serve a database whose `deployment.env` differs from `DROP_ENV`
(B03 follow-up). Nothing is loaded at import time, so importing this module (contract drift, tests) has no
side effects. Tests pass `resources=` to inject their own.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import APIRouter, FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.adapters.telebirr import build_telebirr
from app.modules.admin.router import router as admin_router
from app.modules.auth.interface import JwtKeys, load_jwt_keys
from app.modules.auth.router import router as auth_router
from app.modules.drops.router import router as drops_router
from app.modules.limits.router import router as limits_router
from app.modules.registrations.router import router as registrations_router
from app.modules.users.router import router as users_router
from app.shared.config import Settings, get_settings
from app.shared.db import assert_deployment_env, create_engine
from app.shared.errors import install_problem_handlers
from app.shared.logging import RequestIdMiddleware, configure_logging
from app.shared.observability import init_sentry, init_tracing
from app.shared.ports import TelebirrPort

API_PREFIX = "/v1"
# tokens, KYC data and admin views: never cached
NO_STORE_PREFIXES = (API_PREFIX + "/auth", API_PREFIX + "/me", API_PREFIX + "/admin")
_PER_USER_DROP_PATH = re.compile(r"^/v1/drops/[^/]+/(me|share)$")  # B05 plan D12


def _no_store(scope: Scope) -> bool:
    path = str(scope.get("path", ""))
    if path.startswith(NO_STORE_PREFIXES) or _PER_USER_DROP_PATH.match(path):
        return True
    # a /drops* response to a request with a token carries `isRegistered` (per user)
    if path == API_PREFIX + "/drops" or path.startswith(API_PREFIX + "/drops/"):
        return any(k.lower() == b"authorization" for k, _ in scope.get("headers", []))
    return False


class NoStoreMiddleware:
    """`Cache-Control: no-store` on per-user responses (security review L7; B05 D12), replays included."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not _no_store(scope):
            await self.app(scope, receive, send)
            return

        async def send_no_store(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"cache-control"]
                message["headers"] = [*headers, (b"cache-control", b"no-store")]
            await send(message)

        await self.app(scope, receive, send_no_store)


@dataclass
class AppResources:
    engine: AsyncEngine
    telebirr: TelebirrPort
    jwt_keys: JwtKeys
    owned: bool = False  # True when built here: closed at shutdown
    admin_keys: JwtKeys | None = None  # the admin identity proxy's public key (ADR-010); None → admin 401


def load_admin_keys(settings: Settings, jwt_keys: JwtKeys) -> JwtKeys | None:
    """The admin token key, never the user-token key (a user-key holder must not be able to mint admins)."""
    if settings.admin_jwt_public_key_path is None:
        return None
    admin = load_jwt_keys(None, settings.admin_jwt_public_key_path)
    if admin.kid == jwt_keys.kid:
        raise RuntimeError("ADMIN_JWT_PUBLIC_KEY_PATH is the user-token key: admin tokens need their own key")
    return admin


async def build_resources(settings: Settings) -> AppResources:
    engine = create_engine(settings.database_url)
    try:
        async with engine.connect() as conn:
            await assert_deployment_env(conn, settings.drop_env)
        jwt_keys = load_jwt_keys(settings.jwt_private_key_path, settings.jwt_public_key_path)
        admin_keys = load_admin_keys(settings, jwt_keys)
        telebirr = build_telebirr(settings)
    except BaseException:
        await engine.dispose()
        raise
    return AppResources(engine, telebirr, jwt_keys, owned=True, admin_keys=admin_keys)


def build_v1_router() -> APIRouter:
    router = APIRouter(prefix=API_PREFIX)
    router.include_router(auth_router)
    router.include_router(users_router)
    router.include_router(limits_router)
    router.include_router(drops_router)
    router.include_router(registrations_router)
    router.include_router(admin_router)
    return router


def create_app(settings: Settings | None = None, *, resources: AppResources | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)
    init_sentry(settings, "api")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        res = resources or await build_resources(settings)
        app.state.engine, app.state.telebirr, app.state.jwt_keys = res.engine, res.telebirr, res.jwt_keys
        app.state.admin_keys = res.admin_keys
        try:
            yield
        finally:
            if res.owned:
                await res.telebirr.aclose()
                await res.engine.dispose()

    app = FastAPI(
        title="DROP API",
        version="0.3.0",
        docs_url="/docs" if settings.drop_env != "production" else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.drop_env != "production" else None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    install_problem_handlers(app)
    app.add_middleware(NoStoreMiddleware)
    app.add_middleware(RequestIdMiddleware)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(build_v1_router())
    init_tracing(settings, "api", app)
    return app


app = create_app()

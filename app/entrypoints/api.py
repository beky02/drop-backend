"""REST API process: `uvicorn app.entrypoints.api:app`.

Every route under `/v1` must exist in `contracts/openapi.yaml` (tests/contract). Infra routes
(`/healthz`) live outside `/v1` and are listed in `tools/contract_drift.INFRA_PATHS`.
"""

from __future__ import annotations

from fastapi import APIRouter, FastAPI

from app.shared.config import Settings, get_settings
from app.shared.errors import install_problem_handlers
from app.shared.logging import RequestIdMiddleware, configure_logging
from app.shared.observability import init_sentry, init_tracing

API_PREFIX = "/v1"


def build_v1_router() -> APIRouter:
    """Module routers are included here as tasks implement them (B04 onwards)."""
    return APIRouter(prefix=API_PREFIX)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)
    init_sentry(settings, "api")

    app = FastAPI(
        title="DROP API",
        version="0.1.1",
        docs_url="/docs" if settings.drop_env != "production" else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.drop_env != "production" else None,
    )
    install_problem_handlers(app)
    app.add_middleware(RequestIdMiddleware)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(build_v1_router())
    init_tracing(settings, "api", app)
    return app


app = create_app()

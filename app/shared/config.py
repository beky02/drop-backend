"""Process configuration, loaded from the environment (and `.env` in dev).

Feature flags are NOT here: they live in the `feature_flags` table (TDD §11.2, from B03/B04)
and default to OFF there. Keeping one source of truth avoids an env var silently enabling money.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Final, Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from starlette.requests import HTTPConnection

Env = Literal["dev", "test", "staging", "production"]

# Dev-only keys live here (`make keys`); production refuses any key path inside it.
DEV_KEYS_DIR: Final = Path(__file__).resolve().parents[2] / "tools" / "keys"


def _is_dev_key(path: Path) -> bool:
    resolved = path.resolve()
    return resolved.is_relative_to(DEV_KEYS_DIR) or "/tools/keys/" in resolved.as_posix()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    drop_env: Env = "dev"

    database_url: str = "postgresql+asyncpg://drop_app:drop@localhost:5432/drop"
    database_migrator_url: str = "postgresql+asyncpg://drop_migrator:drop@localhost:5432/drop"
    database_readonly_url: str = "postgresql+asyncpg://drop_readonly:drop@localhost:5432/drop"
    redis_url: str = "redis://localhost:6379/0"

    jwt_private_key_path: Path | None = None
    jwt_public_key_path: Path | None = None
    jwt_issuer: str = "drop-api"
    jwt_audience: str = "drop-miniapp"
    access_token_ttl_s: int = 900  # TDD §2.1: 15 min
    refresh_token_ttl_s: int = 7 * 24 * 3600  # TDD §2.1: 7 days (sliding, per token)

    # The rules/terms version users must accept (A1). Bumping it makes everyone accept again.
    consent_version: str = "2026-11-19"

    telebirr_mode: Literal["mock", "real"] = "mock"
    telebirr_base_url: str = "http://localhost:9090"
    telebirr_app_id: str = "drop-dev-app"
    telebirr_short_code: str = "000000"
    telebirr_private_key_path: Path | None = None  # our merchant key (signs requests)
    telebirr_public_key_path: Path | None = None  # telebirr's key (verifies notifies)
    telebirr_timeout_s: float = 5.0
    telebirr_notify_url: str = "http://localhost:8000/v1/webhooks/telebirr/payment"

    sms_mode: Literal["sink", "gateway"] = "sink"

    sentry_dsn: str = ""
    otel_exporter_otlp_endpoint: str = ""
    otel_service_name: str = "drop"

    support_phone: str = ""
    public_miniapp_base_url: str = "http://localhost:3000"

    log_level: str = "INFO"
    log_json: bool = True

    engine_heartbeat_s: float = 5.0

    @model_validator(mode="after")
    def _production_guards(self) -> Settings:
        if self.drop_env == "production":
            if self.telebirr_mode != "real":
                raise ValueError("TELEBIRR_MODE must be 'real' in production")
            if self.sms_mode != "gateway":
                raise ValueError("SMS_MODE must be 'gateway' in production")
            for name in ("database_url", "database_migrator_url", "database_readonly_url"):
                url = getattr(self, name)
                if name not in self.model_fields_set or ":drop@" in url or "@localhost" in url:
                    raise ValueError(f"{name.upper()} must be set explicitly in production (no dev default)")
            for name in (
                "jwt_private_key_path",
                "jwt_public_key_path",
                "telebirr_private_key_path",
                "telebirr_public_key_path",
            ):
                path = getattr(self, name)
                if path is None or _is_dev_key(path):
                    raise ValueError(f"{name.upper()} must point at a production key (not tools/keys/)")
            for name in ("telebirr_app_id", "telebirr_short_code", "telebirr_notify_url"):
                if name not in self.model_fields_set or not getattr(self, name):
                    raise ValueError(f"{name.upper()} must be set explicitly in production")
            if not self.telebirr_notify_url.startswith("https://"):
                raise ValueError("TELEBIRR_NOTIFY_URL must be https in production")
        if not self.consent_version:
            raise ValueError("CONSENT_VERSION must not be empty")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def settings_of(conn: HTTPConnection) -> Settings:
    """The settings the running app was built with (`app.state.settings`), for FastAPI dependencies."""
    settings = getattr(conn.app.state, "settings", None)
    if not isinstance(settings, Settings):
        raise RuntimeError("app.state.settings is not set (use app.entrypoints.api.create_app)")
    return settings

"""Process configuration, loaded from the environment (and `.env` in dev).

Feature flags are NOT here: they live in the `feature_flags` table (TDD §11.2, from B03/B04)
and default to OFF there. Keeping one source of truth avoids an env var silently enabling money.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Env = Literal["dev", "test", "staging", "production"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    drop_env: Env = "dev"

    database_url: str = "postgresql+asyncpg://drop_app:drop@localhost:5432/drop"
    database_migrator_url: str = "postgresql+asyncpg://drop_migrator:drop@localhost:5432/drop"
    database_readonly_url: str = "postgresql+asyncpg://drop_readonly:drop@localhost:5432/drop"
    redis_url: str = "redis://localhost:6379/0"

    jwt_private_key_path: Path | None = None
    jwt_public_key_path: Path | None = None

    telebirr_mode: Literal["mock", "real"] = "mock"
    telebirr_base_url: str = "http://localhost:9090"
    telebirr_app_id: str = ""
    telebirr_short_code: str = ""
    telebirr_private_key_path: Path | None = None
    telebirr_public_key_path: Path | None = None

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
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()

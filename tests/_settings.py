"""Settings helpers for the unit tests (B25e concurrency-clock NIT 6, taken by B33): a deployment's
environment as `Settings` checks it, shared by the test modules that used to import them from one another
(`test_shared_basics.py`, `test_client_config.py`). Pure: they only set environment variables."""

from __future__ import annotations

import pytest


def production_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "JWT_PRIVATE_KEY_PATH",
        "JWT_PUBLIC_KEY_PATH",
        "TELEBIRR_PRIVATE_KEY_PATH",
        "TELEBIRR_PUBLIC_KEY_PATH",
        "ADMIN_JWT_PUBLIC_KEY_PATH",
    ):
        monkeypatch.setenv(name, f"/run/secrets/{name.lower()}.pem")
    monkeypatch.setenv("SHARE_URL_TEMPLATE", "https://s.drop.et/d/{code}")  # B23e: the share page
    monkeypatch.setenv("TELEBIRR_APP_ID", "app-123")
    monkeypatch.setenv("TELEBIRR_SHORT_CODE", "123456")
    monkeypatch.setenv("TELEBIRR_NOTIFY_URL", "https://api.drop.et/v1/webhooks/telebirr/payment")
    monkeypatch.setenv("TELEBIRR_BASE_URL", "https://telebirr.example.et")
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "10.0.0.2")  # B06: the load balancer
    monkeypatch.setenv("PRODUCT_IMAGE_HOSTS", "cdn.drop.et")  # B29: the image CDN
    monkeypatch.setenv("RATE_LIMIT_KEY_SECRET", "k" * 40)  # B06: keys the rate-limit hashes
    monkeypatch.setenv("AUTH_HASH_SECRET", "h" * 40)  # B16: keys the phone login's hashes
    monkeypatch.setenv("LIVE_WS_URL", "wss://api.drop.et/v1/live")  # B08: handed out with tickets
    monkeypatch.setenv(  # B08: the gateway's read-only role, on the primary
        "GATEWAY_DATABASE_URL", "postgresql+asyncpg://drop_readonly:s3cret@db-primary.internal:5432/drop"
    )
    b18_deployment(monkeypatch, web_host="miniapp.drop.et")


def b18_deployment(monkeypatch: pytest.MonkeyPatch, *, web_host: str) -> None:
    """B18 (G4): what GET /config serves, set for a deployment (no dev placeholder)."""
    monkeypatch.setenv("CONSENT_VERSION", "2026-11-19")
    for name, page in (("TERMS", "terms"), ("PRIVACY", "privacy")):
        for lang in ("am", "en"):
            monkeypatch.setenv(f"{name}_URL_{lang.upper()}", f"https://drop.et/legal/{page}?lang={lang}")
    monkeypatch.setenv("SUPPORT_PHONE", "+251911000000")
    monkeypatch.setenv("SUPPORT_CALLS_FROM", "+251911000001")
    monkeypatch.setenv("WEB_HOST", web_host)
    monkeypatch.setenv("SHARE_HOST", "s.drop.et")
    monkeypatch.setenv("MEDIA_HOST", "media.drop.et")  # B23c: DROP's media host


def afromessage(monkeypatch: pytest.MonkeyPatch) -> None:
    """B16b: production sends through AfroMessage, with its token, sender name and the owner's budgets."""
    monkeypatch.setenv("SMS_MODE", "afromessage")
    monkeypatch.setenv("AFROMESSAGE_TOKEN", "tok-from-the-secret-store")
    monkeypatch.setenv("AFROMESSAGE_SENDER", "DROP")
    monkeypatch.setenv("SMS_HOURLY_BUDGET_LOGIN", "300")
    monkeypatch.setenv("SMS_HOURLY_BUDGET_NOTICES", "2000")


TEAM_NUMBER = "+251911000001"  # B28: a staging deployment lists its team's numbers (a made-up one here)


def deploy_as(monkeypatch: pytest.MonkeyPatch, env: str) -> None:
    """DROP_ENV, and in staging the team's numbers it now requires with the phone login served (B28)."""
    monkeypatch.setenv("DROP_ENV", env)
    if env == "staging":
        monkeypatch.setenv("OTP_ALLOWED_NUMBERS", TEAM_NUMBER)


def production_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DROP_ENV", "production")
    monkeypatch.setenv("TELEBIRR_MODE", "real")
    afromessage(monkeypatch)
    for name in ("DATABASE_URL", "DATABASE_MIGRATOR_URL", "DATABASE_READONLY_URL"):
        monkeypatch.setenv(name, "postgresql+asyncpg://u:s3cret@db.internal:5432/drop")
    monkeypatch.setenv(
        "REDIS_URL", "rediss://:s3cret@redis.internal:6380/0"
    )  # B07: explicit, with credentials
    production_keys(monkeypatch)


def deployed(monkeypatch: pytest.MonkeyPatch, env: str) -> None:
    """A whole deployment of `env` (staging or production): production's environment, then its DROP_ENV."""
    production_env(monkeypatch)
    deploy_as(monkeypatch, env)

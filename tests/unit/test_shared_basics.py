from __future__ import annotations

import asyncio
import json

import pytest
import structlog
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from app.entrypoints import engine
from app.shared.config import Settings
from app.shared.ids import uuid7
from app.shared.logging import REDACTED, RequestIdMiddleware, configure_logging, get_logger


# ---------------------------------------------------------------- ids
def test_uuid7_version_and_order() -> None:
    ids = [uuid7() for _ in range(200)]
    assert all(i.version == 7 for i in ids)
    assert ids == sorted(ids)
    assert len(set(ids)) == len(ids)


# ---------------------------------------------------------------- config
def test_settings_defaults_are_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("DROP_ENV", "TELEBIRR_MODE", "SMS_MODE"):
        monkeypatch.delenv(var, raising=False)
    s = Settings(_env_file=None)
    assert s.drop_env == "dev"
    assert s.telebirr_mode == "mock"
    assert s.sms_mode == "sink"


def test_settings_read_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://example:6380/2")
    assert Settings(_env_file=None).redis_url == "redis://example:6380/2"


def test_production_requires_explicit_db_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DROP_ENV", "production")
    monkeypatch.setenv("TELEBIRR_MODE", "real")
    monkeypatch.setenv("SMS_MODE", "gateway")
    with pytest.raises(ValidationError, match="DATABASE_URL"):
        Settings(_env_file=None)
    for name in ("DATABASE_URL", "DATABASE_MIGRATOR_URL", "DATABASE_READONLY_URL"):
        monkeypatch.setenv(name, "postgresql+asyncpg://u:s3cret@db.internal:5432/drop")
    _production_keys(monkeypatch)
    assert Settings(_env_file=None).drop_env == "production"
    monkeypatch.setenv(
        "DATABASE_READONLY_URL", "postgresql+asyncpg://drop_readonly:drop@db.internal:5432/drop"
    )
    with pytest.raises(ValidationError, match="DATABASE_READONLY_URL"):
        Settings(_env_file=None)


def _production_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "JWT_PRIVATE_KEY_PATH",
        "JWT_PUBLIC_KEY_PATH",
        "TELEBIRR_PRIVATE_KEY_PATH",
        "TELEBIRR_PUBLIC_KEY_PATH",
    ):
        monkeypatch.setenv(name, f"/run/secrets/{name.lower()}.pem")
    monkeypatch.setenv("TELEBIRR_APP_ID", "app-123")
    monkeypatch.setenv("TELEBIRR_SHORT_CODE", "123456")
    monkeypatch.setenv("TELEBIRR_NOTIFY_URL", "https://api.drop.et/v1/webhooks/telebirr/payment")
    monkeypatch.setenv("TELEBIRR_BASE_URL", "https://telebirr.example.et")


def _production_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DROP_ENV", "production")
    monkeypatch.setenv("TELEBIRR_MODE", "real")
    monkeypatch.setenv("SMS_MODE", "gateway")
    for name in ("DATABASE_URL", "DATABASE_MIGRATOR_URL", "DATABASE_READONLY_URL"):
        monkeypatch.setenv(name, "postgresql+asyncpg://u:s3cret@db.internal:5432/drop")
    _production_keys(monkeypatch)


@pytest.mark.parametrize(
    "name",
    ["JWT_PRIVATE_KEY_PATH", "JWT_PUBLIC_KEY_PATH", "TELEBIRR_PRIVATE_KEY_PATH", "TELEBIRR_PUBLIC_KEY_PATH"],
)
def test_production_refuses_missing_or_dev_keys(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    _production_env(monkeypatch)
    assert Settings(_env_file=None).drop_env == "production"
    monkeypatch.setenv(name, "./tools/keys/dev_es256.pem")
    with pytest.raises(ValidationError, match=name):
        Settings(_env_file=None)
    monkeypatch.delenv(name)
    with pytest.raises(ValidationError, match=name):
        Settings(_env_file=None)


@pytest.mark.parametrize(
    "name", ["TELEBIRR_APP_ID", "TELEBIRR_SHORT_CODE", "TELEBIRR_NOTIFY_URL", "TELEBIRR_BASE_URL"]
)
def test_production_requires_telebirr_merchant_settings(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    _production_env(monkeypatch)
    monkeypatch.delenv(name)
    with pytest.raises(ValidationError, match=name):
        Settings(_env_file=None)


@pytest.mark.parametrize(
    ("name", "url"),
    [
        ("TELEBIRR_NOTIFY_URL", "http://api.drop.et/v1/webhooks/telebirr/payment"),
        ("TELEBIRR_BASE_URL", "http://x"),
    ],
)
def test_production_telebirr_urls_must_be_https(monkeypatch: pytest.MonkeyPatch, name: str, url: str) -> None:
    _production_env(monkeypatch)
    monkeypatch.setenv(name, url)
    with pytest.raises(ValidationError, match=f"{name} must be https"):
        Settings(_env_file=None)


def test_staging_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DROP_ENV", "staging")
    monkeypatch.delenv("TELEBIRR_MODE", raising=False)
    with pytest.raises(ValidationError, match="TELEBIRR_MODE must be set explicitly in staging"):
        Settings(_env_file=None)
    monkeypatch.setenv("TELEBIRR_MODE", "mock")  # an explicit choice is allowed
    assert Settings(_env_file=None).telebirr_mode == "mock"
    monkeypatch.setenv("JWT_PRIVATE_KEY_PATH", "./tools/keys/dev_es256.pem")
    with pytest.raises(ValidationError, match="must not point at tools/keys/ in staging"):
        Settings(_env_file=None)


@pytest.mark.parametrize(
    ("env", "value"),
    [("ACCESS_TOKEN_TTL_S", "0"), ("ACCESS_TOKEN_TTL_S", "86400"), ("REFRESH_TOKEN_TTL_S", "10")],
)
def test_token_lifetimes_are_bounded(monkeypatch: pytest.MonkeyPatch, env: str, value: str) -> None:
    monkeypatch.setenv(env, value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_refresh_ttl_within_session_age(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_MAX_AGE_S", "3600")
    with pytest.raises(ValidationError, match="SESSION_MAX_AGE_S"):
        Settings(_env_file=None)


def test_consent_version_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONSENT_VERSION", "")
    with pytest.raises(ValidationError, match="CONSENT_VERSION"):
        Settings(_env_file=None)


def test_production_refuses_mocks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DROP_ENV", "production")
    monkeypatch.setenv("TELEBIRR_MODE", "mock")
    with pytest.raises(ValidationError, match="TELEBIRR_MODE"):
        Settings(_env_file=None)


# ---------------------------------------------------------------- logging
def _logging_app() -> Starlette:
    log = get_logger("t")

    async def hello(_: Request) -> PlainTextResponse:
        log.info("hello_handled")
        return PlainTextResponse("hi")

    app = Starlette(routes=[Route("/hello", hello)])
    app.add_middleware(RequestIdMiddleware)
    return app


def _json_lines(out: str) -> list[dict[str, object]]:
    return [json.loads(line) for line in out.splitlines() if line.startswith("{")]


def test_request_id_is_echoed_and_logged(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", json=True)
    with TestClient(_logging_app()) as client:
        r = client.get("/hello", headers={"X-Request-ID": "abc-123"})
    assert r.headers["x-request-id"] == "abc-123"
    lines = [ln for ln in _json_lines(capsys.readouterr().out) if ln.get("event") == "hello_handled"]
    assert lines and lines[0]["request_id"] == "abc-123"


def test_unsafe_request_id_is_replaced() -> None:
    with TestClient(_logging_app()) as client:
        r = client.get("/hello", headers={"X-Request-ID": "bad id\r\nx: y"})
    assert r.headers["x-request-id"] != "bad id\r\nx: y"
    assert len(r.headers["x-request-id"]) == 36


def test_pii_is_redacted(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", json=True)
    get_logger("t").info(
        "user_event",
        msisdn="+251912345678",
        authorization="Bearer abc.def",
        note="call me on 0912345678 or 251712345678",
        nested={"refresh_token": "r1", "ok": 5},
    )
    out = capsys.readouterr().out
    assert "912345678" not in out
    assert "712345678" not in out
    assert "abc.def" not in out
    assert "r1" not in out
    line = _json_lines(out)[-1]
    assert line["msisdn"] == REDACTED
    assert line["nested"] == {"refresh_token": REDACTED, "ok": 5}
    structlog.reset_defaults()


# ---------------------------------------------------------------- engine
async def test_engine_heartbeats_until_stopped() -> None:
    stop = asyncio.Event()
    task = asyncio.create_task(engine.run(stop, heartbeat_s=0.01))
    await asyncio.sleep(0.05)
    stop.set()
    beats = await asyncio.wait_for(task, timeout=1)
    assert beats >= 2

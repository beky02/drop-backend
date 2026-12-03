from __future__ import annotations

import asyncio
import json
import re
import time
import uuid

import pytest
import structlog
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from app.core.clock import from_ms
from app.entrypoints import engine
from app.modules.lifecycle.interface import Outcome
from app.shared.config import Settings, share_url_template_for
from app.shared.db import create_engine
from app.shared.ids import uuid7
from app.shared.logging import REDACTED, RequestIdMiddleware, configure_logging, get_logger
from app.shared.redaction import public_text_problem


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
    _afromessage(monkeypatch)
    with pytest.raises(ValidationError, match="DATABASE_URL"):
        Settings(_env_file=None)
    for name in ("DATABASE_URL", "DATABASE_MIGRATOR_URL", "DATABASE_READONLY_URL"):
        monkeypatch.setenv(name, "postgresql+asyncpg://u:s3cret@db.internal:5432/drop")
    monkeypatch.setenv(
        "REDIS_URL", "rediss://:s3cret@redis.internal:6380/0"
    )  # B07: explicit, with credentials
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


def _afromessage(monkeypatch: pytest.MonkeyPatch) -> None:
    """B16b: production sends through AfroMessage, with its token, sender name and the owner's budgets."""
    monkeypatch.setenv("SMS_MODE", "afromessage")
    monkeypatch.setenv("AFROMESSAGE_TOKEN", "tok-from-the-secret-store")
    monkeypatch.setenv("AFROMESSAGE_SENDER", "DROP")
    monkeypatch.setenv("SMS_HOURLY_BUDGET_LOGIN", "300")
    monkeypatch.setenv("SMS_HOURLY_BUDGET_NOTICES", "2000")


TEAM_NUMBER = "+251911000001"  # B28: a staging deployment lists its team's numbers (a made-up one here)


def _deploy_as(monkeypatch: pytest.MonkeyPatch, env: str) -> None:
    """DROP_ENV, and in staging the team's numbers it now requires with the phone login served (B28)."""
    monkeypatch.setenv("DROP_ENV", env)
    if env == "staging":
        monkeypatch.setenv("OTP_ALLOWED_NUMBERS", TEAM_NUMBER)


def _production_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DROP_ENV", "production")
    monkeypatch.setenv("TELEBIRR_MODE", "real")
    _afromessage(monkeypatch)
    for name in ("DATABASE_URL", "DATABASE_MIGRATOR_URL", "DATABASE_READONLY_URL"):
        monkeypatch.setenv(name, "postgresql+asyncpg://u:s3cret@db.internal:5432/drop")
    monkeypatch.setenv(
        "REDIS_URL", "rediss://:s3cret@redis.internal:6380/0"
    )  # B07: explicit, with credentials
    _production_keys(monkeypatch)


@pytest.mark.parametrize(
    "name",
    [
        "JWT_PRIVATE_KEY_PATH",
        "JWT_PUBLIC_KEY_PATH",
        "TELEBIRR_PRIVATE_KEY_PATH",
        "TELEBIRR_PUBLIC_KEY_PATH",
        "ADMIN_JWT_PUBLIC_KEY_PATH",
    ],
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
    "name",
    [
        "TELEBIRR_APP_ID",
        "TELEBIRR_SHORT_CODE",
        "TELEBIRR_NOTIFY_URL",
        "TELEBIRR_BASE_URL",
    ],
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
    with pytest.raises(ValidationError, match="ADMIN_JWT_PUBLIC_KEY_PATH must be set in staging"):
        Settings(_env_file=None)
    monkeypatch.setenv("ADMIN_JWT_PUBLIC_KEY_PATH", "/run/secrets/admin_idp.pub")
    with pytest.raises(
        ValidationError, match="SHARE_URL_TEMPLATE must be set explicitly to https in staging"
    ):
        Settings(_env_file=None)
    monkeypatch.setenv("SHARE_URL_TEMPLATE", "https://staging.miniapp.drop.et/drop?code={code}")
    with pytest.raises(ValidationError, match="TRUSTED_PROXY_IPS must be set explicitly in staging"):
        Settings(_env_file=None)
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "10.0.0.2")
    with pytest.raises(ValidationError, match="RATE_LIMIT_KEY_SECRET must be set"):
        Settings(_env_file=None)
    monkeypatch.setenv("RATE_LIMIT_KEY_SECRET", "k" * 40)
    with pytest.raises(ValidationError, match="LIVE_WS_URL must be set explicitly to wss:// in staging"):
        Settings(_env_file=None)
    monkeypatch.setenv("LIVE_WS_URL", "wss://staging-api.drop.et/v1/live")
    with pytest.raises(ValidationError, match="SMS_MODE must be set explicitly in staging"):  # B10
        Settings(_env_file=None)
    monkeypatch.setenv("SMS_MODE", "sink")
    monkeypatch.setenv("SMS_SINK_URL", "http://sms-sink.staging.internal:9091")  # numbers in the clear
    with pytest.raises(ValidationError, match="SMS_SINK_URL must be https"):
        Settings(_env_file=None)
    monkeypatch.setenv("SMS_SINK_URL", "https://sms-sink.staging.internal")
    # B18 (G4): GET /config's dev placeholders never reach a deployment
    with pytest.raises(ValidationError, match="TERMS_URL_AM must be an https URL"):
        Settings(_env_file=None)
    for name in ("TERMS_URL_AM", "TERMS_URL_EN", "PRIVACY_URL_AM", "PRIVACY_URL_EN"):
        monkeypatch.setenv(name, "https://drop.et/legal")
    with pytest.raises(ValidationError, match="CONSENT_VERSION must be set explicitly in staging"):
        Settings(_env_file=None)
    monkeypatch.setenv("CONSENT_VERSION", "2026-11-19")
    with pytest.raises(ValidationError, match="SUPPORT_PHONE must be set explicitly in staging"):
        Settings(_env_file=None)
    monkeypatch.setenv("SUPPORT_PHONE", "+251911000000")
    with pytest.raises(ValidationError, match="SUPPORT_CALLS_FROM must be set explicitly in staging"):
        Settings(_env_file=None)
    monkeypatch.setenv("SUPPORT_CALLS_FROM", "+251911000001")
    with pytest.raises(ValidationError, match="WEB_HOST must be set explicitly in staging"):
        Settings(_env_file=None)
    monkeypatch.setenv("WEB_HOST", "localhost:3000")
    monkeypatch.setenv("SHARE_HOST", "s.staging.drop.et")
    with pytest.raises(ValidationError, match="MEDIA_HOST must be set explicitly in staging"):  # B23c
        Settings(_env_file=None)
    monkeypatch.setenv("MEDIA_HOST", "localhost:3000")
    with pytest.raises(ValidationError, match="WEB_HOST must not be a local host in staging"):
        Settings(_env_file=None)
    monkeypatch.setenv("WEB_HOST", "app.staging.drop.et")
    with pytest.raises(ValidationError, match="MEDIA_HOST must not be a local host in staging"):  # B23c
        Settings(_env_file=None)
    monkeypatch.setenv("MEDIA_HOST", "media.staging.drop.et")
    # B23e: B19a's deep link (on WEB_HOST) is no longer the share link: the share page on SHARE_HOST is
    with pytest.raises(
        ValidationError, match=re.escape("SHARE_URL_TEMPLATE must be https://<SHARE_HOST>/d/{code}")
    ):
        Settings(_env_file=None)
    monkeypatch.setenv("SHARE_URL_TEMPLATE", "https://s.staging.drop.et/d/{code}")
    with pytest.raises(ValidationError, match="AUTH_HASH_SECRET must be set"):  # B16
        Settings(_env_file=None)
    monkeypatch.setenv("AUTH_HASH_SECRET", "h" * 40)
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


@pytest.mark.parametrize(
    ("env", "value", "match"),
    [
        ("SHARE_URL_TEMPLATE", "https://x/drop", "exactly one {code}"),
        ("SHARE_URL_TEMPLATE", "https://x/{code}/{code}", "exactly one {code}"),
        ("SHARE_URL_TEMPLATE", "javascript:{code}", "http\\(s\\) URL"),
        # B19a: the old placeholder is refused, alone or beside {code} (it would go out as text)
        ("SHARE_URL_TEMPLATE", "https://x/drop?id={drop_id}", "exactly one {code}"),
        ("SHARE_URL_TEMPLATE", "https://x/drop?code={code}&id={drop_id}", "{drop_id} is no longer replaced"),
        ("ADMIN_JWT_AUDIENCE", "drop-miniapp", "must differ from JWT_AUDIENCE"),
        ("ADMIN_TOKEN_MAX_TTL_S", "86400", "ADMIN_TOKEN_MAX_TTL_S|less than or equal"),
    ],
)
def test_admin_and_share_settings_guards(
    monkeypatch: pytest.MonkeyPatch, env: str, value: str, match: str
) -> None:
    monkeypatch.setenv(env, value)
    with pytest.raises(ValidationError, match=match):
        Settings(_env_file=None)


@pytest.mark.parametrize("env", ["production", "staging"])
def test_admin_key_must_not_be_the_user_key(monkeypatch: pytest.MonkeyPatch, env: str) -> None:
    _production_env(monkeypatch)
    _deploy_as(monkeypatch, env)
    monkeypatch.setenv("ADMIN_JWT_PUBLIC_KEY_PATH", "/run/secrets/jwt_public_key_path.pem")
    with pytest.raises(ValidationError, match="must not be the user-token key"):
        Settings(_env_file=None)


@pytest.mark.parametrize("env", ["production", "staging"])
def test_admin_token_lifetime_capped_at_1h_outside_dev(monkeypatch: pytest.MonkeyPatch, env: str) -> None:
    """Security review L7 / ADR-010: dev may test longer admin tokens; staging and production may not."""
    _production_env(monkeypatch)
    _deploy_as(monkeypatch, env)
    monkeypatch.setenv("ADMIN_TOKEN_MAX_TTL_S", "7200")
    with pytest.raises(ValidationError, match="ADMIN_TOKEN_MAX_TTL_S must be at most 3600"):
        Settings(_env_file=None)
    monkeypatch.setenv("DROP_ENV", "dev")
    assert Settings(_env_file=None).admin_token_max_ttl_s == 7200


def test_production_refuses_plain_http_share_links(monkeypatch: pytest.MonkeyPatch) -> None:
    _production_env(monkeypatch)
    monkeypatch.setenv("SHARE_URL_TEMPLATE", "http://miniapp.drop.et/drop?code={code}")
    with pytest.raises(ValidationError, match="SHARE_URL_TEMPLATE"):
        Settings(_env_file=None)


@pytest.mark.parametrize("env", ["production", "staging"])
@pytest.mark.parametrize(
    "template",
    [
        "https://miniapp.drop.et/drop?code={code}",  # B19a's deep link, on WEB_HOST
        "https://s.drop.et/drop?code={code}",
        "https://s.drop.et/x/{code}",
        "https://s.drop.et/d/{code}?ref=1",  # a query: nothing about the sharer goes in the link (O25)
        "https://s.drop.et/d/{code}/",
        "https://other.drop.et/d/{code}",
        "https://s.drop.et:8443/d/{code}",
        "https://S.drop.et/d/{code}",
    ],
)
def test_deployed_share_links_are_the_share_page(
    monkeypatch: pytest.MonkeyPatch, env: str, template: str
) -> None:
    """B23e (plan D3, criterion 7): outside dev and test the share link is exactly the share page,
    `https://<SHARE_HOST>/d/{code}`, which the contract's `^https://` and the share host's ingress expect."""
    _production_env(monkeypatch)
    _deploy_as(monkeypatch, env)
    assert Settings(_env_file=None).share_url_template == "https://s.drop.et/d/{code}"
    monkeypatch.setenv("SHARE_URL_TEMPLATE", template)
    with pytest.raises(
        ValidationError, match=re.escape("SHARE_URL_TEMPLATE must be https://<SHARE_HOST>/d/{code}")
    ):
        Settings(_env_file=None)


def test_the_default_share_link_is_the_share_page() -> None:
    """B23e (D3): the dev and test default is https on the default share host, so it passes the contract's
    pattern everywhere; dev and test keep B19a's looser rule (http(s), one {code})."""
    s = Settings(_env_file=None)
    assert s.share_url_template == share_url_template_for(s.share_host) == "https://localhost:3000/d/{code}"
    assert Settings(
        _env_file=None, share_url_template="http://localhost:8000/v1/share/{code}"
    ).share_url_template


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
async def test_engine_leader_loops_survive_an_unreachable_db_and_stop() -> None:
    """B07: a tick that can't reach the DB is logged and retried; the loop keeps beating and stops cleanly."""
    settings = Settings(_env_file=None, drop_env="test", engine_tick_s=0.05, engine_heartbeat_s=0.05)
    db = create_engine("postgresql+asyncpg://nobody:x@127.0.0.1:1/none", pool_size=1, max_overflow=0)
    stop = asyncio.Event()
    leader = engine.Leader(db, settings, uuid.uuid4())
    task = asyncio.create_task(
        engine.leader_loops(db, None, settings, stop, engine_id=uuid.uuid4(), leader=leader)
    )
    await asyncio.sleep(0.3)
    stop.set()
    await asyncio.wait_for(task, timeout=5)
    await db.dispose()
    assert leader.ticks == 0  # every tick failed (no DB), and the loop went on until stopped


async def test_engine_rearm_floor_and_nothing_armed_after_drain() -> None:
    """B07: a "not due" answer whose time this process thinks has passed (its estimate of the DB clock runs
    ahead) re-arms at least 10 ms ahead instead of launching at once and spinning on the row; after `drain`
    nothing is armed or launched."""
    settings = Settings(_env_file=None, drop_env="test")
    db = create_engine("postgresql+asyncpg://nobody:x@127.0.0.1:1/none", pool_size=1, max_overflow=0)
    leader = engine.Leader(db, settings, uuid.uuid4())
    drop = uuid.uuid4()
    now_ms = int(leader._db_now_ms())  # before a tick: the wall clock stands in for the DB clock
    assert abs(now_ms - time.time() * 1000) < 1000
    leader._record(Outcome("close", drop, "NOT_DUE", "deadline moved", next_due=from_ms(now_ms - 500)))
    fire_ms, handle = leader._timers[("close", drop)]
    assert fire_ms >= now_ms + 10
    assert not leader._running
    await leader.drain()
    assert handle.cancelled()
    leader.at_db_ms("close", drop, now_ms - 1)  # already due: would launch at once
    leader.launch("start", drop)
    assert not leader._timers
    assert not leader._running
    await db.dispose()


class _HangingConn:
    async def execute(self, *_: object) -> None:
        await asyncio.sleep(3600)

    async def commit(self) -> None:  # pragma: no cover - never reached
        raise AssertionError


async def test_engine_lock_check_that_hangs_counts_as_lost() -> None:
    """B07 review: a lock session that stops answering (a partitioned network) is a lost lock, in time."""
    started = time.monotonic()
    assert await engine.lock_alive(_HangingConn(), 0.1) is False  # type: ignore[arg-type]
    assert time.monotonic() - started < 1


def test_engine_lock_session_settings() -> None:
    settings = Settings(_env_file=None, drop_env="test", engine_lock_idle_timeout_s=12.5)
    assert engine.lock_session_settings(settings) == {
        "tcp_keepalives_idle": "5",
        "tcp_keepalives_interval": "2",
        "tcp_keepalives_count": "3",
        "tcp_user_timeout": "10000",
        "idle_session_timeout": "12500",
    }
    assert engine.alive_timeout_s(settings) == 2.0
    assert engine.alive_timeout_s(Settings(_env_file=None, drop_env="test", engine_tick_s=5)) == 10.0
    with pytest.raises(ValidationError, match="ENGINE_LOCK_IDLE_TIMEOUT_S"):
        Settings(_env_file=None, drop_env="test", engine_tick_s=5, engine_lock_idle_timeout_s=10)


@pytest.mark.parametrize(
    ("value", "match"),
    [
        ("*", "must not be"),
        ("0.0.0.0/0", "too wide"),
        ("10.0.0.0/7", "too wide"),
        ("::/0", "too wide"),
        ("10.0.0.0/33", "IPs or CIDRs"),
        ("lb.internal", "IPs or CIDRs"),
        ("10.0.0.2, nonsense", "IPs or CIDRs"),
    ],
)
def test_trusted_proxy_ips_must_be_narrow_networks_outside_dev(
    monkeypatch: pytest.MonkeyPatch, value: str, match: str
) -> None:
    """B06 security review L2: a too-wide or unparsable entry would trust every hop or silently trust none."""
    _production_env(monkeypatch)
    monkeypatch.setenv("TRUSTED_PROXY_IPS", value)
    with pytest.raises(ValidationError, match=match):
        Settings(_env_file=None)


def test_trusted_proxy_ips_accepts_lb_addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    _production_env(monkeypatch)
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "10.0.0.2, 10.0.1.0/24, fd00::/48")
    assert Settings(_env_file=None).trusted_proxy_ips.startswith("10.0.0.2")


@pytest.mark.parametrize("value", ["dev-only-rate-limit-key", "short"])
def test_rate_limit_key_secret_required_outside_dev(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    _production_env(monkeypatch)
    monkeypatch.setenv("RATE_LIMIT_KEY_SECRET", value)
    with pytest.raises(ValidationError, match="RATE_LIMIT_KEY_SECRET"):
        Settings(_env_file=None)


# ---------------------------------------------------------------- public text (B07 security review)
@pytest.mark.parametrize(
    "text",
    [
        "call 0911,234,567",
        "call 0911*234*567",
        "call 0911    234    567",
        "call +251 (0) 911 223 344",
        "call \uff10\uff19\uff11\uff11\uff12\uff13\uff14\uff15\uff16\uff17",  # full-width digits (NFKC)
        "mail abebe\uff20gmail.com",  # full-width @
        "mail abebe@gmail.com",
        "mail abebe (at) gmail dot com",
        "mail abebe [AT] gmail",
        "see https://t.me/someone",
        "see WWW.example.com",
        "pause \u202edesrever",  # bidi override (Cf)
        "zero\u200bwidth",  # zero-width space (Cf)
        "pause now\x00please",  # NUL (Cc): Postgres would refuse it with a 500
        "tab\there",
    ],
)
def test_public_text_refuses_contacts_and_control_characters(text: str) -> None:
    assert public_text_problem(text) is not None


@pytest.mark.parametrize(
    "text",
    [
        "the supplier could not deliver",
        "postponed: ETB 1,000 short of the target",
        "resume at 18:00 Addis time",
        "room 12 at 3 pm, then 45 more minutes",
        "\u12a0\u1245\u122b\u1262\u12cd \u121d\u122d\u1271\u1295 \u12a0\u120b\u12f0\u1228\u1230\u121d",
        "two lines\nare fine",
    ],
)
def test_public_text_allows_ordinary_reasons(text: str) -> None:
    assert public_text_problem(text) is None


def test_production_requires_an_explicit_redis_url_with_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """B07 security review: the relay publishes private user events (balance, spend)."""
    _production_env(monkeypatch)
    assert Settings(_env_file=None).redis_url.startswith("rediss://")
    monkeypatch.delenv("REDIS_URL")
    with pytest.raises(ValidationError, match="REDIS_URL must be set explicitly"):
        Settings(_env_file=None)
    monkeypatch.setenv("REDIS_URL", "redis://redis.internal:6379/0")
    with pytest.raises(ValidationError, match="REDIS_URL must carry credentials"):
        Settings(_env_file=None)


# ------------------------------------------------------------------ B08 live gateway
@pytest.mark.parametrize("env", ["staging", "production"])
@pytest.mark.parametrize("url", [None, "ws://api.drop.et/v1/live", "https://api.drop.et/v1/live"])
def test_b08_live_ws_url_must_be_wss(monkeypatch: pytest.MonkeyPatch, env: str, url: str | None) -> None:
    _production_env(monkeypatch)
    _deploy_as(monkeypatch, env)
    if url is None:
        monkeypatch.delenv("LIVE_WS_URL")
    else:
        monkeypatch.setenv("LIVE_WS_URL", url)
    with pytest.raises(ValidationError, match=f"LIVE_WS_URL must be set explicitly to wss:// in {env}"):
        Settings(_env_file=None)


@pytest.mark.parametrize(
    "url",
    [
        None,  # the dev default
        "postgresql+asyncpg://drop_readonly:drop@db-primary.internal:5432/drop",  # the dev password
        "postgresql+asyncpg://drop_readonly:s3cret@localhost:5432/drop",
    ],
)
def test_b08_production_needs_an_explicit_gateway_database_url(
    monkeypatch: pytest.MonkeyPatch, url: str | None
) -> None:
    _production_env(monkeypatch)
    if url is None:
        monkeypatch.delenv("GATEWAY_DATABASE_URL")
    else:
        monkeypatch.setenv("GATEWAY_DATABASE_URL", url)
    with pytest.raises(ValidationError, match="GATEWAY_DATABASE_URL must be set explicitly in production"):
        Settings(_env_file=None)


@pytest.mark.parametrize("env", ["staging", "production"])
def test_b08_runtime_validation_refused_outside_dev_and_test(
    monkeypatch: pytest.MonkeyPatch, env: str
) -> None:
    _production_env(monkeypatch)
    _deploy_as(monkeypatch, env)
    assert Settings(_env_file=None).validate_outgoing is False
    monkeypatch.setenv("GATEWAY_VALIDATE_OUTGOING", "true")
    with pytest.raises(ValidationError, match=f"GATEWAY_VALIDATE_OUTGOING must be off in {env}"):
        Settings(_env_file=None)


@pytest.mark.parametrize(
    ("env", "flag", "expected"),
    [("dev", None, True), ("test", None, True), ("dev", "false", False), ("test", "true", True)],
)
def test_b08_runtime_validation_default(
    monkeypatch: pytest.MonkeyPatch, env: str, flag: str | None, expected: bool
) -> None:
    _deploy_as(monkeypatch, env)
    if flag is not None:
        monkeypatch.setenv("GATEWAY_VALIDATE_OUTGOING", flag)
    assert Settings(_env_file=None).validate_outgoing is expected


def test_b08_gateway_defaults() -> None:
    s = Settings(_env_file=None)
    assert s.live_ticket_ttl_s == 60  # TDD §6
    assert s.gateway_bid_interval_ms == 200  # at most 5 bid messages per second
    assert s.gateway_database_url.startswith("postgresql+asyncpg://drop_readonly:")  # plan D14


def test_gateway_probe_settings() -> None:
    """B30: every read on a socket's path bounded at 10 s; a probe every 5 s; "stuck" (Render restarts) only
    after 30 s with no passing probe, which must exceed one interval plus one probe's bound (Redis 1 s, the
    read, 1 s of slack), else a single slow probe would read as stuck."""
    s = Settings(_env_file=None)
    assert (s.gateway_read_timeout_s, s.gateway_probe_s, s.gateway_stuck_after_s) == (10.0, 5.0, 30.0)
    assert s.gateway_probe_timeout_s() == 12.0
    with pytest.raises(ValidationError, match="GATEWAY_STUCK_AFTER_S"):
        Settings(_env_file=None, gateway_stuck_after_s=17.0)  # 5 + 12: not above
    assert Settings(_env_file=None, gateway_stuck_after_s=17.5).gateway_stuck_after_s == 17.5
    with pytest.raises(ValidationError, match="gateway_read_timeout_s"):
        Settings(_env_file=None, gateway_read_timeout_s=0)


def test_production_refuses_the_push_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    """B10 (plan D10): the mock would mark pushes sent that nobody received."""
    _production_env(monkeypatch)
    assert Settings(_env_file=None).push_mode == "none"
    monkeypatch.setenv("PUSH_MODE", "mock")
    with pytest.raises(ValidationError, match="PUSH_MODE"):
        Settings(_env_file=None)


def test_send_batch_fits_inside_the_lease(monkeypatch: pytest.MonkeyPatch) -> None:
    """B10 (concurrency review H1): 16 at a time, 5 s each, a 60 s lease less 10 s: at most 160 a pass."""
    assert Settings(_env_file=None).notify_send_batch == 128
    assert Settings(_env_file=None, notify_send_batch=160).notify_send_batch == 160
    with pytest.raises(ValidationError, match="NOTIFY_SEND_BATCH"):
        Settings(_env_file=None, notify_send_batch=161)
    with pytest.raises(ValidationError, match="NOTIFY_SEND_BATCH"):
        Settings(_env_file=None, notify_lease_s=12, notify_send_timeout_s=5.0)


def test_the_outbox_reader_names_the_drops_topic() -> None:
    """B10 (concurrency review L5): the literal in the reader's statement is `DROPS_TOPIC`."""
    from app.modules.outbox import events
    from app.shared.outbox import DROPS_TOPIC

    assert f"topic = '{DROPS_TOPIC}'" in str(events._AFTER)

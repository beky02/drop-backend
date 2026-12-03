"""B16: the phone login's settings (plan §3, §3.6): 30/90 sessions, the mock sign-in rule, the SMS length
guard, the caps' order and the hash key outside dev and test."""

from __future__ import annotations

from typing import Any, cast

import pytest
from pydantic import ValidationError

from app.core.otp import max_web_host_length
from app.core.refresh import MAX_RETRY_WINDOW_S
from app.shared.config import Settings


def _settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)


def test_sessions_slide_30_days_with_a_90_day_cap() -> None:
    s = _settings()
    assert s.refresh_token_ttl_s == 30 * 24 * 3600
    assert s.session_max_age_s == 90 * 24 * 3600


@pytest.mark.parametrize("window", [0, 1, 30, 60])
def test_refresh_retry_window_bounds(window: int) -> None:
    """B16g: `REFRESH_RETRY_WINDOW_S` defaults to 30 s, 0..60 (0 = the strict rule), the core rule's bound."""
    assert _settings().refresh_retry_window_s == 30
    assert _settings(refresh_retry_window_s=window).refresh_retry_window_s == window
    assert MAX_RETRY_WINDOW_S == 60


@pytest.mark.parametrize("window", [-1, 61, 3600])
def test_refresh_retry_window_out_of_bounds_is_refused(window: int) -> None:
    with pytest.raises(ValidationError):
        _settings(refresh_retry_window_s=window)


def test_phone_login_is_on_by_default() -> None:
    assert _settings().otp_login_enabled is True


@pytest.mark.parametrize(
    ("env", "mode", "served"),
    [
        ("dev", "mock", True),
        ("test", "mock", True),
        ("staging", "mock", False),
        ("production", "mock", False),
        ("staging", "real", True),
        ("production", "real", True),
    ],
)
def test_mock_sign_in_only_in_dev_and_test(env: str, mode: str, served: bool) -> None:
    """ADR-018 Decision 1 (the owner, 26 Nov 2026): whatever OTP_LOGIN_ENABLED says."""
    for otp in (True, False):
        s = Settings.model_construct(
            drop_env=cast(Any, env), telebirr_mode=cast(Any, mode), otp_login_enabled=otp
        )
        assert s.mock_login_served is served


def test_web_host_must_fit_the_code_sms() -> None:
    _settings(web_host="a" * max_web_host_length())
    with pytest.raises(ValidationError, match="WEB_HOST must be at most"):
        _settings(web_host="a" * (max_web_host_length() + 1))


def test_caps_must_widen() -> None:
    with pytest.raises(ValidationError, match="OTP caps must widen"):
        _settings(otp_cap_per_network_hour=11, otp_cap_per_network_day=10)
    with pytest.raises(ValidationError, match="OTP caps must widen"):
        _settings(otp_cap_per_network_day=30, otp_cap_per_number_day=20)


@pytest.mark.parametrize("env", ["staging", "production"])
def test_deployed_needs_a_real_hash_key(monkeypatch: pytest.MonkeyPatch, env: str) -> None:
    from tests.unit.test_client_config import _deployed

    _deployed(monkeypatch, env)
    Settings(_env_file=None)  # the helper sets a real one
    for value in ("", "dev-only-auth-hash-secret", "short"):
        with monkeypatch.context() as m:
            m.setenv("AUTH_HASH_SECRET", value)
            with pytest.raises(ValidationError, match="AUTH_HASH_SECRET must be set"):
                Settings(_env_file=None)
    with monkeypatch.context() as m:
        m.delenv("AUTH_HASH_SECRET")
        with pytest.raises(ValidationError, match="AUTH_HASH_SECRET must be set"):
            Settings(_env_file=None)


def test_the_hash_key_never_shows_in_a_repr() -> None:
    assert "dev-only-auth-hash-secret" not in repr(_settings())


@pytest.mark.parametrize(
    ("env", "sms", "served"),
    [
        ("dev", "sink", True),
        ("test", "sink", True),
        ("staging", "sink", False),  # the sink lists every message: it would hand out login codes
        ("staging", "afromessage", True),  # B16b: the real provider
        ("production", "afromessage", True),
    ],
)
def test_phone_login_needs_a_real_sms_provider_when_deployed(env: str, sms: str, served: bool) -> None:
    """Security review MAJOR 2."""
    on = Settings.model_construct(drop_env=cast(Any, env), sms_mode=cast(Any, sms), otp_login_enabled=True)
    assert on.otp_login_served is served
    off = Settings.model_construct(drop_env=cast(Any, env), sms_mode=cast(Any, sms), otp_login_enabled=False)
    assert off.otp_login_served is False


# ---------------------------------------------------------------- B16b: AfroMessage's settings
TOKEN = "tok-Secret-9f8e7d"
AFRO: dict[str, Any] = {
    "sms_mode": "afromessage",
    "afromessage_token": TOKEN,
    "sms_hourly_budget_login": 300,
    "sms_hourly_budget_notices": 2000,
}


def _deployed(monkeypatch: pytest.MonkeyPatch, env: str) -> None:
    """A full staging or production environment (production's AfroMessage lines included)."""
    from tests.unit.test_shared_basics import _deploy_as, _production_env

    _production_env(monkeypatch)
    _deploy_as(monkeypatch, env)


def test_the_sink_needs_no_afromessage_setting() -> None:
    s = _settings()
    assert s.sms_mode == "sink" and s.afromessage_token.get_secret_value() == ""
    assert s.sms_hourly_budget_login is None and s.sms_hourly_budget_notices is None
    assert s.afromessage_base_url == "https://api.afromessage.com"


def test_afromessage_needs_a_token_and_budgets() -> None:
    _settings(**AFRO)
    with pytest.raises(ValidationError, match="AFROMESSAGE_TOKEN must be set with SMS_MODE=afromessage"):
        _settings(**{**AFRO, "afromessage_token": ""})
    for name in ("sms_hourly_budget_login", "sms_hourly_budget_notices"):
        with pytest.raises(ValidationError, match=f"{name.upper()} must be set with SMS_MODE=afromessage"):
            _settings(**{**AFRO, name: None})
    with pytest.raises(ValidationError, match="greater than or equal to 1"):
        _settings(**{**AFRO, "sms_hourly_budget_login": 0})


def test_empty_budget_lines_mean_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """`.env.example`'s `SMS_HOURLY_BUDGET_*=` lines (copied by `make dev`) start the sink."""
    monkeypatch.setenv("SMS_HOURLY_BUDGET_LOGIN", "")
    monkeypatch.setenv("SMS_HOURLY_BUDGET_NOTICES", " ")
    monkeypatch.setenv("AFROMESSAGE_TOKEN", "")
    s = Settings(_env_file=None)
    assert s.sms_hourly_budget_login is None and s.sms_hourly_budget_notices is None


def test_afromessage_token_is_hidden() -> None:
    s = _settings(**AFRO)
    assert s.afromessage_token.get_secret_value() == TOKEN
    for shown in (repr(s), str(s), str(s.model_dump()), s.model_dump_json()):
        assert TOKEN not in shown


@pytest.mark.parametrize("token", ["tok en", " tok", "tok\n", "tok\x00", "tök", "t" * 4097])
def test_afromessage_token_must_be_one_word(token: str) -> None:
    with pytest.raises(ValidationError, match="AFROMESSAGE_TOKEN must be one printable ASCII word") as caught:
        _settings(**{**AFRO, "afromessage_token": token})
    assert token.strip() not in str(caught.value)  # never echoed


@pytest.mark.parametrize("name", ["afromessage_sender", "afromessage_identifier"])
@pytest.mark.parametrize("value", ["DROP\n", " DROP", "DROP ", "x" * 65])
def test_sender_and_identifier_are_plain(name: str, value: str) -> None:
    with pytest.raises(ValidationError, match=f"{name.upper()} must be printable"):
        _settings(**{**AFRO, name: value})


@pytest.mark.parametrize(
    "url",
    [
        "ftp://api.afromessage.com",
        "https://api.afromessage.com/api",
        "https://u:p@x.et",
        "https://x.et?a=1",
        "https://api.afromessage.com\n",  # urlsplit drops it; httpx would refuse it at start-up (NIT 7)
    ],
)
def test_afromessage_base_url_is_an_origin(url: str) -> None:
    with pytest.raises(ValidationError, match="AFROMESSAGE_BASE_URL must be an http"):
        _settings(**{**AFRO, "afromessage_base_url": url})


@pytest.mark.parametrize("url", ["http://localhost:9093", "http://127.0.0.1:9093", "http://[::1]:9093"])
def test_dev_may_point_afromessage_at_a_local_mock(url: str) -> None:
    assert _settings(**{**AFRO, "afromessage_base_url": url}).sms_mode == "afromessage"


@pytest.mark.parametrize("url", ["http://api.afromessage.com", "http://mock.dev.internal:9093"])
def test_the_token_never_goes_in_the_clear(url: str) -> None:
    """Review m4: dev's `.env` holds the real token (`make sms-test`): http only to this host."""
    with pytest.raises(ValidationError, match="AFROMESSAGE_BASE_URL must be https"):
        _settings(afromessage_base_url=url)  # the sink too: the tool reads it whatever SMS_MODE says


@pytest.mark.parametrize("env", ["staging", "production"])
@pytest.mark.parametrize(
    "url",
    [
        "https://sms-mock.staging.drop.et",
        "https://api.afromessage.com:8443",
        "https://api.afromessage.com.evil.et",
    ],
)
def test_a_deployment_sends_only_to_afromessage(monkeypatch: pytest.MonkeyPatch, env: str, url: str) -> None:
    """Review m3: a hosted mock would collect every code while the phone login is served (B16's MAJOR 2)."""
    _deployed(monkeypatch, env)
    assert Settings(_env_file=None).sms_mode == "afromessage"
    monkeypatch.setenv("AFROMESSAGE_BASE_URL", "https://api.afromessage.com/")
    assert Settings(_env_file=None).afromessage_base_url == "https://api.afromessage.com/"
    monkeypatch.setenv("AFROMESSAGE_BASE_URL", url)
    with pytest.raises(
        ValidationError, match=r"AFROMESSAGE_BASE_URL must be https://api\.afromessage\.com in"
    ):
        Settings(_env_file=None)


def test_production_needs_afromessage_and_a_sender_name(monkeypatch: pytest.MonkeyPatch) -> None:
    _deployed(monkeypatch, "production")
    s = Settings(_env_file=None)
    assert s.afromessage_sender == "DROP" and s.otp_login_served is True
    for default in ("", "AfroMessage", "afromessage"):  # AfroMessage's default sender: beta tests only
        monkeypatch.setenv("AFROMESSAGE_SENDER", default)
        with pytest.raises(ValidationError, match="AFROMESSAGE_SENDER must be the approved sender name"):
            Settings(_env_file=None)
    monkeypatch.setenv("SMS_MODE", "sink")
    with pytest.raises(ValidationError, match="SMS_MODE must be 'afromessage' in production"):
        Settings(_env_file=None)
    monkeypatch.setenv("SMS_MODE", "gateway")  # B16b: the placeholder is gone
    with pytest.raises(ValidationError, match="sms_mode"):
        Settings(_env_file=None)


@pytest.mark.parametrize("sender", ["", "AfroMessage"])
def test_staging_may_use_the_beta_sender(monkeypatch: pytest.MonkeyPatch, sender: str) -> None:
    """The owner's test setting (30 Nov 2026): `AFROMESSAGE_SENDER=AfroMessage` (or empty) off production."""
    _deployed(monkeypatch, "staging")
    monkeypatch.setenv("AFROMESSAGE_SENDER", sender)
    s = Settings(_env_file=None)
    assert s.afromessage_sender == sender and s.otp_login_served is True
    monkeypatch.delenv("AFROMESSAGE_TOKEN")
    with pytest.raises(ValidationError, match="AFROMESSAGE_TOKEN must be set"):
        Settings(_env_file=None)


def test_a_settings_error_never_prints_its_input(monkeypatch: pytest.MonkeyPatch) -> None:
    """B16b: pydantic prints a model error's input by default; the settings hide it (the token, the hash
    secrets and the database URLs' passwords would reach the start-up log)."""
    monkeypatch.setenv("AFROMESSAGE_TOKEN", TOKEN)
    monkeypatch.setenv("AUTH_HASH_SECRET", "hash-Secret-" + "h" * 30)
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://drop_app:pw-Secret-1@db.internal:5432/drop")
    monkeypatch.setenv("SMS_MODE", "afromessage")  # no budgets: a model-level error
    with pytest.raises(ValidationError, match="SMS_HOURLY_BUDGET_LOGIN must be set") as caught:
        Settings(_env_file=None)
    shown = str(caught.value) + repr(caught.value)  # what a crash prints (`errors()` keeps it: never logged)
    assert TOKEN not in shown and "hash-Secret-" not in shown and "pw-Secret-1" not in shown

"""B16: the phone login's settings (plan §3, §3.6): 30/90 sessions, the mock sign-in rule, the SMS length
guard, the caps' order and the hash key outside dev and test."""

from __future__ import annotations

from typing import Any, cast

import pytest
from pydantic import ValidationError

from app.core.otp import max_web_host_length
from app.shared.config import Settings


def _settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)


def test_sessions_slide_30_days_with_a_90_day_cap() -> None:
    s = _settings()
    assert s.refresh_token_ttl_s == 30 * 24 * 3600
    assert s.session_max_age_s == 90 * 24 * 3600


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
        ("staging", "gateway", True),
        ("production", "gateway", True),
    ],
)
def test_phone_login_needs_a_real_sms_provider_when_deployed(env: str, sms: str, served: bool) -> None:
    """Security review MAJOR 2."""
    on = Settings.model_construct(drop_env=cast(Any, env), sms_mode=cast(Any, sms), otp_login_enabled=True)
    assert on.otp_login_served is served
    off = Settings.model_construct(drop_env=cast(Any, env), sms_mode=cast(Any, sms), otp_login_enabled=False)
    assert off.otp_login_served is False

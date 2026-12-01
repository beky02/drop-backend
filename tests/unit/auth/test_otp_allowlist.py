"""B28 (security-privacy MAJOR 2): `OTP_ALLOWED_NUMBERS`, a hosted staging's team numbers. The request path is
in `tests/integration/test_otp_api.py`; these are the settings' rules."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.shared.config import MAX_ALLOWED_NUMBERS, Settings
from tests.unit.test_shared_basics import _production_env


def _settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)


def test_empty_means_every_number() -> None:
    assert _settings().otp_allowed_msisdns is None
    assert _settings(otp_allowed_numbers=" , ").otp_allowed_msisdns is None


def test_entries_are_normalised() -> None:
    allowed = _settings(otp_allowed_numbers="0911000001, +251711000002 ,251911000003,911000001")
    assert allowed.otp_allowed_msisdns == frozenset({"+251911000001", "+251711000002", "+251911000003"})


@pytest.mark.parametrize("bad", ["12345", "+254712345678", "0911000001;0911000002"])
def test_a_bad_entry_is_refused_without_echoing_it(bad: str) -> None:
    with pytest.raises(ValidationError, match="isn't an Ethiopian mobile number") as caught:
        _settings(otp_allowed_numbers=f"0911000001,{bad}")
    assert bad not in str(caught.value)


def test_a_team_list_not_a_user_base() -> None:
    many = ",".join(f"09110{n:05d}" for n in range(MAX_ALLOWED_NUMBERS + 1))
    with pytest.raises(ValidationError, match=f"more than {MAX_ALLOWED_NUMBERS}"):
        _settings(otp_allowed_numbers=many)


def test_the_list_is_never_in_a_repr() -> None:
    settings = _settings(otp_allowed_numbers="0911000001")
    assert "911000001" not in repr(settings)


def test_staging_requires_the_list_while_the_phone_login_is_served(monkeypatch: pytest.MonkeyPatch) -> None:
    _production_env(monkeypatch)  # a full deployment's settings, AfroMessage included
    monkeypatch.setenv("DROP_ENV", "staging")
    with pytest.raises(ValidationError, match="OTP_ALLOWED_NUMBERS must list the team's numbers in staging"):
        Settings(_env_file=None)
    monkeypatch.setenv("OTP_ALLOWED_NUMBERS", "0911000001")
    assert Settings(_env_file=None).otp_allowed_msisdns == frozenset({"+251911000001"})
    monkeypatch.delenv("OTP_ALLOWED_NUMBERS")
    monkeypatch.setenv("OTP_LOGIN_ENABLED", "false")  # no phone login served: nothing to restrict
    assert Settings(_env_file=None).otp_allowed_msisdns is None


def test_production_refuses_the_list(monkeypatch: pytest.MonkeyPatch) -> None:
    _production_env(monkeypatch)
    assert Settings(_env_file=None).drop_env == "production"
    monkeypatch.setenv("OTP_ALLOWED_NUMBERS", "0911000001")
    with pytest.raises(ValidationError, match="OTP_ALLOWED_NUMBERS must be empty in production"):
        Settings(_env_file=None)

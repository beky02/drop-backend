"""B27: a key path is never read as `.`; dev and test with the mock default the telebirr keys."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.shared.config import DEV_KEYS_DIR, Settings

KEY_VARS = (
    "JWT_PRIVATE_KEY_PATH",
    "JWT_PUBLIC_KEY_PATH",
    "TELEBIRR_PRIVATE_KEY_PATH",
    "TELEBIRR_PUBLIC_KEY_PATH",
    "ADMIN_JWT_PUBLIC_KEY_PATH",
)


@pytest.fixture(autouse=True)
def _no_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (*KEY_VARS, "TELEBIRR_MODE"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("name", KEY_VARS)
@pytest.mark.parametrize("value", ["", "   "])
def test_empty_key_path_refused(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError, match=f"{name} is set but empty"):
        Settings(_env_file=None)


@pytest.mark.parametrize("env", ["dev", "test"])
def test_dev_and_test_mock_default_to_dev_keys(monkeypatch: pytest.MonkeyPatch, env: str) -> None:
    monkeypatch.setenv("DROP_ENV", env)
    settings = Settings(_env_file=None)
    assert settings.telebirr_private_key_path == DEV_KEYS_DIR / "merchant_dev_private.pem"
    assert settings.telebirr_public_key_path == DEV_KEYS_DIR / "telebirr_mock_public.pem"
    assert DEV_KEYS_DIR.is_absolute()


def test_an_explicit_path_or_none_is_kept(monkeypatch: pytest.MonkeyPatch, tmp_path: object) -> None:
    monkeypatch.setenv("DROP_ENV", "dev")
    monkeypatch.setenv("TELEBIRR_PRIVATE_KEY_PATH", "/somewhere/merchant.pem")
    settings = Settings(_env_file=None, telebirr_public_key_path=None)
    assert str(settings.telebirr_private_key_path) == "/somewhere/merchant.pem"
    assert settings.telebirr_public_key_path is None


def test_real_mode_keeps_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DROP_ENV", "dev")
    monkeypatch.setenv("TELEBIRR_MODE", "real")
    settings = Settings(_env_file=None)
    assert settings.telebirr_private_key_path is None
    assert settings.telebirr_public_key_path is None


def test_staging_gets_no_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """Staging's guards run on what is set: with no dev default, its refusals are the ones it had."""
    monkeypatch.setenv("DROP_ENV", "staging")
    monkeypatch.setenv("TELEBIRR_MODE", "mock")
    with pytest.raises(ValidationError) as caught:
        Settings(_env_file=None)
    assert "tools/keys" not in str(caught.value)  # the first refusal is not about a defaulted dev key
    monkeypatch.setenv("TELEBIRR_PRIVATE_KEY_PATH", "./tools/keys/merchant_dev_private.pem")
    with pytest.raises(ValidationError, match="TELEBIRR_PRIVATE_KEY_PATH must not point at tools/keys/"):
        Settings(_env_file=None)


def test_unset_paths_stay_unset_outside_dev_and_test() -> None:
    """The default lives in one branch: dev or test, mock mode. Staging and production never reach it."""
    for env in ("staging", "production"):
        fields = Settings.model_construct(drop_env=env, telebirr_mode="mock")
        Settings._default_dev_keys(fields)
        assert fields.telebirr_private_key_path is None
        assert fields.telebirr_public_key_path is None

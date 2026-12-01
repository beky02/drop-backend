"""B28: `tools/staging_admin_token.py`, staging admin tokens signed on the laptop (plan criterion 5)."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

import jwt
import pytest

from app.modules.auth.admin import verify_admin_token
from app.modules.auth.tokens import InvalidTokenError, load_jwt_keys
from tools.staging_admin_token import (
    AUDIENCE,
    STAGING_ISSUER,
    STAGING_OWNER_ID,
    TokenError,
    main,
    staging_token,
)
from tools.staging_secrets import LAPTOP_ONLY, UPLOAD, generate

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def keys(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("staging") / "keys"
    generate(folder)
    return folder


def test_mints_a_token_the_api_accepts(keys: Path) -> None:
    admin_keys = load_jwt_keys(None, keys / UPLOAD / "admin_es256.pub")
    sub = uuid.UUID("0190a5d0-0000-7000-8000-000000000002")
    token = staging_token(keys / LAPTOP_ONLY / "admin_es256.pem", role="FINANCE", sub=sub, ttl_s=900)
    principal = verify_admin_token(
        admin_keys, token, issuer=STAGING_ISSUER, audience=AUDIENCE, max_ttl_s=3600
    )
    assert (principal.role, principal.admin_id) == ("FINANCE", sub)
    assert jwt.get_unverified_header(token)["typ"] == "at+jwt"
    with pytest.raises(InvalidTokenError):  # a dev issuer's token isn't a staging one
        verify_admin_token(admin_keys, token, issuer="drop-admin-idp", audience=AUDIENCE, max_ttl_s=3600)


def test_refuses_a_dev_key(keys: Path, tmp_path: Path) -> None:
    with pytest.raises(TokenError, match="never a dev key"):
        staging_token(
            ROOT / "tools" / "keys" / "admin_dev_es256.pem", role="OPS", sub=STAGING_OWNER_ID, ttl_s=900
        )
    elsewhere = tmp_path / "tools" / "keys"
    elsewhere.mkdir(parents=True)
    shutil.copy(keys / LAPTOP_ONLY / "admin_es256.pem", elsewhere / "admin.pem")
    with pytest.raises(TokenError, match="never a dev key"):
        staging_token(elsewhere / "admin.pem", role="OPS", sub=STAGING_OWNER_ID, ttl_s=900)


@pytest.mark.parametrize("ttl", [59, 3601, 86_400])
def test_refuses_a_ttl_over_an_hour(keys: Path, ttl: int) -> None:
    with pytest.raises(TokenError, match="at most an hour"):
        staging_token(keys / LAPTOP_ONLY / "admin_es256.pem", role="OPS", sub=STAGING_OWNER_ID, ttl_s=ttl)


def test_refuses_a_key_others_can_read(keys: Path, tmp_path: Path) -> None:
    loose = tmp_path / "admin.pem"
    shutil.copy(keys / LAPTOP_ONLY / "admin_es256.pem", loose)
    loose.chmod(0o644)
    with pytest.raises(TokenError, match="read by others"):
        staging_token(loose, role="OPS", sub=STAGING_OWNER_ID, ttl_s=900)


def test_never_reads_dotenv(
    keys: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".env").write_text("ADMIN_JWT_ISSUER=drop-admin-idp\nADMIN_JWT_AUDIENCE=elsewhere\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ADMIN_JWT_ISSUER", "drop-admin-idp")

    def no_settings() -> None:
        raise AssertionError("the staging token tool must not read settings")

    monkeypatch.setattr("app.shared.config.get_settings", no_settings)
    key = keys / LAPTOP_ONLY / "admin_es256.pem"
    assert main(["--role", "OPS", "--key", str(key), "--ttl", "600"]) == 0
    out = capsys.readouterr().out.strip()
    assert out.count("\n") == 0 and out.count(".") == 2  # the token, alone
    claims = jwt.decode(out, options={"verify_signature": False})
    assert (claims["iss"], claims["aud"], claims["role"]) == (STAGING_ISSUER, AUDIENCE, "OPS")
    assert claims["sub"] == str(STAGING_OWNER_ID) and claims["exp"] - claims["iat"] == 600


def test_a_missing_key_says_what_to_run(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--key", str(tmp_path / "none.pem")]) == 1
    assert "make staging-secrets" in capsys.readouterr().err

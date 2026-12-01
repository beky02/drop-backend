"""B28: `tools/staging_secrets.py`, the staging key set (plan criterion 3). Keys go to a pytest folder, which
is outside the repo, as the tool requires."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.adapters.telebirr import build_telebirr
from app.entrypoints.api import load_admin_keys
from app.modules.auth.tokens import load_jwt_keys
from app.shared.config import Settings
from tools.dev_keys import ensure_keys
from tools.staging_secrets import (
    LAPTOP_FILES,
    LAPTOP_ONLY,
    UPLOAD,
    UPLOAD_FILES,
    SecretsError,
    generate,
    main,
)

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def key_set(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("staging") / "keys"
    generate(folder)
    return folder


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_writes_the_key_set_with_private_modes(key_set: Path) -> None:
    assert sorted(p.name for p in (key_set / UPLOAD).iterdir()) == sorted(UPLOAD_FILES)
    assert sorted(p.name for p in (key_set / LAPTOP_ONLY).iterdir()) == sorted(LAPTOP_FILES)
    assert "admin_es256.pem" not in UPLOAD_FILES  # the admin signing key never goes to Render
    for folder in (key_set, key_set / UPLOAD, key_set / LAPTOP_ONLY):
        assert _mode(folder) == 0o700
    for path in key_set.rglob("*"):
        if path.is_file() and b"PRIVATE KEY" in path.read_bytes():
            assert _mode(path) == 0o600, path.name


def test_refuses_a_folder_inside_the_repo(tmp_path: Path) -> None:
    target = ROOT / "build" / "b28-staging-keys-test"
    with pytest.raises(SecretsError, match="inside the repo"):
        generate(target)
    assert not target.exists()


def test_refuses_a_folder_that_is_not_empty(tmp_path: Path) -> None:
    (tmp_path / "old.pem").write_text("x")
    with pytest.raises(SecretsError, match="empty"):
        generate(tmp_path)
    assert [p.name for p in tmp_path.iterdir()] == ["old.pem"]


def test_never_prints_a_private_key(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--dir", str(tmp_path / "keys")]) == 0
    out = capsys.readouterr()
    for stream in (out.out, out.err):
        assert "BEGIN" not in stream and "PRIVATE KEY" not in stream
    assert "admin_es256.pem" in out.out and "never upload" in out.out
    assert main(["--dir", str(tmp_path / "keys")]) == 1  # a second run never overwrites


def _public_pems(folder: Path) -> set[bytes]:
    return {p.read_bytes() for p in folder.rglob("*") if p.is_file() and b"PUBLIC KEY" in p.read_bytes()}


def test_keys_are_fresh_and_not_the_dev_keys(key_set: Path, tmp_path: Path) -> None:
    generate(tmp_path / "again")
    ensure_keys(tmp_path / "dev")
    ours = _public_pems(key_set)
    assert len(ours) == 4
    assert not ours & _public_pems(tmp_path / "again")
    assert not ours & _public_pems(tmp_path / "dev")
    real_dev = ROOT / "tools" / "keys"
    if real_dev.is_dir():  # the owner's own dev keys, when this checkout has them
        assert not ours & _public_pems(real_dev)


def test_the_telebirr_stand_in_has_no_private_half(key_set: Path) -> None:
    stand_in = serialization.load_pem_public_key((key_set / UPLOAD / "telebirr_public.pem").read_bytes())
    assert isinstance(stand_in, rsa.RSAPublicKey)
    for path in key_set.rglob("*"):
        if path.is_file() and b"PRIVATE KEY" in path.read_bytes():
            key = serialization.load_pem_private_key(path.read_bytes(), password=None)
            if isinstance(key, rsa.RSAPrivateKey):
                assert key.public_key().public_numbers() != stand_in.public_numbers(), path.name


def test_the_keys_load_as_the_app_loads_them(key_set: Path) -> None:
    upload = key_set / UPLOAD
    jwt_keys = load_jwt_keys(upload / "jwt_es256.pem", upload / "jwt_es256.pub")
    assert jwt_keys.private is not None
    settings = Settings(
        _env_file=None,
        admin_jwt_public_key_path=upload / "admin_es256.pub",
        telebirr_private_key_path=upload / "telebirr_merchant_private.pem",
        telebirr_public_key_path=upload / "telebirr_public.pem",
    )
    admin = load_admin_keys(settings, jwt_keys)
    assert admin is not None and admin.kid != jwt_keys.kid and admin.private is None
    build_telebirr(settings, max_connections=1)  # our key and the stand-in differ (B09 review X7)

"""B27: `make dev` stops before Docker on an empty, directory or missing key path; no key content leaks."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.shared.config import Settings
from tools import dev_preflight
from tools.dev_keys import ensure_keys

KEY_FILES = {
    "JWT_PRIVATE_KEY_PATH": "dev_es256.pem",
    "JWT_PUBLIC_KEY_PATH": "dev_es256.pub",
    "TELEBIRR_PRIVATE_KEY_PATH": "merchant_dev_private.pem",
    "TELEBIRR_PUBLIC_KEY_PATH": "telebirr_mock_public.pem",
    "ADMIN_JWT_PUBLIC_KEY_PATH": "admin_dev_es256.pub",
}


@pytest.fixture(scope="module")
def keys(tmp_path_factory: pytest.TempPathFactory) -> Path:
    directory = tmp_path_factory.mktemp("keys")
    ensure_keys(directory)
    return directory


@pytest.fixture
def dev_env(monkeypatch: pytest.MonkeyPatch, keys: Path, tmp_path: Path) -> pytest.MonkeyPatch:
    monkeypatch.chdir(tmp_path)  # no `.env` here: the port check reads the environment only
    monkeypatch.delenv("POSTGRES_HOST_PORT", raising=False)
    monkeypatch.setenv("DROP_ENV", "dev")
    monkeypatch.delenv("TELEBIRR_MODE", raising=False)
    for name, file in KEY_FILES.items():
        monkeypatch.setenv(name, str(keys / file))
    return monkeypatch


def _run(capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = dev_preflight.main(lambda: Settings(_env_file=None))
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def test_dev_keys_pass(dev_env: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(capsys) == (0, "")


@pytest.mark.parametrize("name", list(KEY_FILES))
def test_empty_path_fails(dev_env: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], name: str) -> None:
    dev_env.setenv(name, "")
    code, out = _run(capsys)
    assert code == 1
    assert name in out
    assert "make keys" in out


@pytest.mark.parametrize("name", list(KEY_FILES))
def test_directory_fails(
    dev_env: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], name: str, keys: Path
) -> None:
    dev_env.setenv(name, str(keys))
    code, out = _run(capsys)
    assert code == 1
    assert f"{name}={keys} is not a readable file" in out
    assert "make keys" in out


@pytest.mark.parametrize("name", list(KEY_FILES))
def test_missing_file_fails(
    dev_env: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], name: str, tmp_path: Path
) -> None:
    dev_env.setenv(name, str(tmp_path / "absent.pem"))
    code, out = _run(capsys)
    assert code == 1
    assert name in out
    assert "make keys" in out


def test_unset_telebirr_key_in_real_mode_fails(
    dev_env: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    dev_env.setenv("TELEBIRR_MODE", "real")
    dev_env.delenv("TELEBIRR_PUBLIC_KEY_PATH")
    code, out = _run(capsys)
    assert code == 1
    assert "TELEBIRR_PUBLIC_KEY_PATH is not set" in out


def test_output_has_no_key_content(
    dev_env: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], keys: Path
) -> None:
    dev_env.setenv("TELEBIRR_PUBLIC_KEY_PATH", str(keys))  # one failure, every other key readable
    _, out = _run(capsys)
    assert "-----BEGIN" not in out
    for file in KEY_FILES.values():
        body = (keys / file).read_text(encoding="utf-8").splitlines()[1]
        assert body not in out


def test_settings_error_hides_values(dev_env: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    dev_env.setenv("REFRESH_TOKEN_TTL_S", "s3cret-not-a-number")
    code, out = _run(capsys)
    assert code == 1
    assert "refresh_token_ttl_s" in out
    assert "s3cret" not in out


def test_key_pasted_as_path_is_not_printed(
    dev_env: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], keys: Path
) -> None:
    """Security review MINOR 2: a PEM pasted where its path belongs is never echoed."""
    pem = (keys / "merchant_dev_private.pem").read_text(encoding="utf-8")
    dev_env.setenv("TELEBIRR_PRIVATE_KEY_PATH", pem)
    code, out = _run(capsys)
    assert code == 1
    assert "TELEBIRR_PRIVATE_KEY_PATH=<not a path" in out
    assert "-----BEGIN" not in out
    assert pem.splitlines()[1] not in out


def test_unparsable_json_setting_hides_value(
    dev_env: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Security review MINOR 1: a non-JSON value for a list setting exits 1 with no traceback, no value."""
    dev_env.setenv("DEFAULT_DROP_LADDER_SANTIM", "[s3cret")
    code, out = _run(capsys)
    assert code == 1
    assert "default_drop_ladder_santim" in out
    assert "s3cret" not in out


@pytest.mark.parametrize("port", ["0.0.0.0:5432", "abc", "123456"])
def test_bad_postgres_host_port_fails(
    dev_env: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], port: str
) -> None:
    dev_env.setenv("POSTGRES_HOST_PORT", port)
    code, out = _run(capsys)
    assert code == 1
    assert "POSTGRES_HOST_PORT must be a port number" in out


def test_bad_postgres_host_port_in_env_file_fails(
    dev_env: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    dev_env.delenv("POSTGRES_HOST_PORT", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("POSTGRES_HOST_PORT=0.0.0.0:5432\n", encoding="utf-8")
    assert dev_preflight.problems(lambda: Settings(_env_file=None), env_file) == [
        "POSTGRES_HOST_PORT must be a port number (e.g. 5433)"
    ]
    env_file.write_text("POSTGRES_HOST_PORT=5433\n", encoding="utf-8")
    assert dev_preflight.problems(lambda: Settings(_env_file=None), env_file) == []

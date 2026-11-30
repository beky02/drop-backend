"""B27: `make dev` stops before Docker on an empty, directory or missing key path; no key content leaks.

B27c: with `--tls` (`DEV_TLS=1 make dev`) it also stops on a missing, wide, expired or mismatched dev cert or
key, or a `LIVE_WS_URL` that isn't wss on the gateway; and it warns (only) on a database port mismatch."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization

from app.shared.config import Settings
from tools import dev_preflight
from tools.dev_keys import KEYS_DIR, ensure_keys
from tools.dev_tls import TlsFiles, ensure_tls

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


# B27c: `--tls` (`DEV_TLS=1 make dev`). Fixed instants: no test reads the clock (B13a).
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
WSS = "wss://localhost:8001/v1/live"


@pytest.fixture
def tls(dev_env: pytest.MonkeyPatch, tmp_path: Path) -> TlsFiles:
    dev_env.setenv("LIVE_WS_URL", WSS)  # as tools/dev.sh exports it
    directory = tmp_path / "tls"
    ensure_tls(directory, now=NOW)
    return TlsFiles.in_dir(directory)


def _run_tls(capsys: pytest.CaptureFixture[str], files: TlsFiles, now: datetime = NOW) -> tuple[int, str]:
    code = dev_preflight.main(lambda: Settings(_env_file=None), tls=files, now=now)
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def test_tls_good_set_passes(tls: TlsFiles, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run_tls(capsys, tls) == (0, "")


@pytest.mark.parametrize("which", ["ca_cert", "leaf_cert", "leaf_key"])
def test_tls_missing_file_fails(tls: TlsFiles, capsys: pytest.CaptureFixture[str], which: str) -> None:
    path: Path = getattr(tls, which)
    path.unlink()
    code, out = _run_tls(capsys, tls)
    assert code == 1
    assert f"{path} is not a readable file" in out
    assert "tools.dev_tls" in out


@pytest.mark.parametrize("which", ["ca_key", "leaf_key"])
def test_tls_wide_key_fails(tls: TlsFiles, capsys: pytest.CaptureFixture[str], which: str) -> None:
    path: Path = getattr(tls, which)
    path.chmod(0o640)
    code, out = _run_tls(capsys, tls)
    assert code == 1
    assert f"{path} is readable by group or others (a key must be 0600)" in out


@pytest.mark.parametrize("later", [timedelta(days=31), timedelta(days=-1)], ids=["expired", "not-yet-valid"])
def test_tls_expired_leaf_fails(tls: TlsFiles, capsys: pytest.CaptureFixture[str], later: timedelta) -> None:
    code, out = _run_tls(capsys, tls, NOW + later)
    assert code == 1
    assert f"{tls.leaf_cert} has expired or isn't valid yet" in out


def test_tls_mismatched_key_fails(
    tls: TlsFiles, capsys: pytest.CaptureFixture[str], tmp_path_factory: pytest.TempPathFactory
) -> None:
    other = TlsFiles.in_dir(tmp_path_factory.mktemp("other"))
    ensure_tls(other.ca_cert.parent, now=NOW)
    shutil.copy2(other.leaf_key, tls.leaf_key)  # 0600 kept: only the pairing is wrong
    code, out = _run_tls(capsys, tls)
    assert code == 1
    assert f"{tls.leaf_cert} and {tls.leaf_key} are not a cert and its key" in out


def test_tls_leaf_not_from_the_ca_fails(
    tls: TlsFiles, capsys: pytest.CaptureFixture[str], tmp_path_factory: pytest.TempPathFactory
) -> None:
    other = TlsFiles.in_dir(tmp_path_factory.mktemp("other"))
    ensure_tls(other.ca_cert.parent, now=NOW)
    shutil.copy2(other.leaf_cert, tls.leaf_cert)
    shutil.copy2(other.leaf_key, tls.leaf_key)
    code, out = _run_tls(capsys, tls)
    assert code == 1
    assert f"{tls.leaf_cert} is not signed by {tls.ca_cert}" in out


@pytest.mark.parametrize(
    "url",
    [
        "ws://localhost:8001/v1/live?s3cret",
        "wss://localhost:9001/v1/live?s3cret",
        "wss://s3cret.example:8001/v1/live",
        "wss://localhost/v1/live?s3cret",
        "wss://localhost:s3cret/v1/live",
        "wss://[s3cret]:8001/v1/live",  # security review MINOR 2: urlsplit itself raises
        "wss://[::1:8001/v1/live?s3cret",
        "wss://[::1]:8001/v1/live?s3cret",  # the leaf names ::1, but the gateway binds 127.0.0.1 only (NIT 8)
    ],
)
def test_tls_url_must_be_wss_on_the_gateway(
    tls: TlsFiles, capsys: pytest.CaptureFixture[str], dev_env: pytest.MonkeyPatch, url: str
) -> None:
    dev_env.setenv("LIVE_WS_URL", url)
    code, out = _run_tls(capsys, tls)
    assert code == 1
    assert "LIVE_WS_URL must be wss://localhost:8001/v1/live with DEV_TLS=1" in out
    assert "s3cret" not in out  # the setting's value is never printed


@pytest.mark.parametrize("url", ["wss://127.0.0.1:8001/v1/live"])
def test_tls_loopback_ip_url_passes(
    tls: TlsFiles, capsys: pytest.CaptureFixture[str], dev_env: pytest.MonkeyPatch, url: str
) -> None:
    dev_env.setenv("LIVE_WS_URL", url)
    assert _run_tls(capsys, tls) == (0, "")


def test_tls_output_has_no_key_content_or_url(
    tls: TlsFiles, capsys: pytest.CaptureFixture[str], dev_env: pytest.MonkeyPatch
) -> None:
    tls.ca_key.chmod(0o644)
    tls.leaf_key.chmod(0o644)
    dev_env.setenv("LIVE_WS_URL", "ws://localhost:8001/v1/live")
    code, out = _run_tls(capsys, tls)
    assert code == 1
    assert "-----BEGIN" not in out
    assert "ws://localhost:8001/v1/live" not in out
    for key in (tls.ca_key, tls.leaf_key):
        for line in key.read_text(encoding="utf-8").splitlines()[1:-1]:
            assert line not in out


def _encrypted(files: TlsFiles) -> None:
    key = serialization.load_pem_private_key(files.leaf_key.read_bytes(), password=None)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(b"pw"),
    )
    files.leaf_key.write_bytes(pem)  # still 0600


@pytest.mark.parametrize("case", ["key-as-cert", "other-key", "other-ca", "encrypted-key"])
def test_tls_failures_after_reading_print_no_key_content(
    tls: TlsFiles, capsys: pytest.CaptureFixture[str], tmp_path_factory: pytest.TempPathFactory, case: str
) -> None:
    """Security review MINOR 3: the checks that read the cert and key bytes fail without printing them (and an
    encrypted key fails at once: no password prompt)."""
    other = TlsFiles.in_dir(tmp_path_factory.mktemp("other"))
    ensure_tls(other.ca_cert.parent, now=NOW)
    if case == "key-as-cert":
        shutil.copy2(tls.leaf_key, tls.leaf_cert)
    elif case == "other-key":
        shutil.copy2(other.leaf_key, tls.leaf_key)
    elif case == "other-ca":
        shutil.copy2(other.leaf_cert, tls.leaf_cert)
        shutil.copy2(other.leaf_key, tls.leaf_key)
    else:
        _encrypted(tls)
    code, out = _run_tls(capsys, tls)
    assert code == 1
    assert out.startswith("make dev: ")
    assert "-----BEGIN" not in out
    for key in (tls.ca_key, tls.leaf_key, tls.leaf_cert, other.leaf_key):
        for line in key.read_text(encoding="utf-8").splitlines()[1:-1]:
            assert line not in out


def test_tls_is_checked_only_with_the_switch(
    dev_env: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Switch off: no TLS file is looked for, and `.env`'s `ws://` is fine (today's `make dev`)."""
    dev_env.setenv("LIVE_WS_URL", "ws://localhost:8001/v1/live")
    assert _run(capsys) == (0, "")


def test_cli_passes_the_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[TlsFiles | None] = []

    def main(tls: TlsFiles | None = None) -> int:
        seen.append(tls)
        return 0

    monkeypatch.setattr(dev_preflight, "main", main)
    assert dev_preflight._cli([]) == 0
    assert dev_preflight._cli(["--tls"]) == 0
    assert seen == [None, TlsFiles.in_dir(KEYS_DIR)]


# BACKLOG §4 (B27 security-privacy NIT), folded into B27c: a warning, not a stop
URLS = ("DATABASE_URL", "DATABASE_MIGRATOR_URL", "DATABASE_READONLY_URL", "GATEWAY_DATABASE_URL")


def test_port_mismatch_warns_with_names_and_ports_only(
    dev_env: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    dev_env.setenv("POSTGRES_HOST_PORT", "5433")
    for name in URLS[:3]:
        dev_env.setenv(name, "postgresql+asyncpg://drop_app:s3cret@localhost:5433/drop")
    dev_env.setenv("GATEWAY_DATABASE_URL", "postgresql+asyncpg://drop_readonly:s3cret@127.0.0.1:5432/drop")
    code, out = _run(capsys)
    assert code == 0  # printed, never a stop
    assert out == "make dev: warning: GATEWAY_DATABASE_URL's port 5432 is not POSTGRES_HOST_PORT (5433)\n"
    dev_env.delenv("POSTGRES_HOST_PORT")
    dev_env.setenv("GATEWAY_DATABASE_URL", "postgresql+asyncpg://drop_readonly:s3cret@localhost:5433/drop")
    code, out = _run(capsys)
    assert code == 0
    assert out.splitlines() == [
        f"make dev: warning: {name}'s port 5433 is not POSTGRES_HOST_PORT (unset: 5432)" for name in URLS
    ]
    assert "s3cret" not in out and "drop_app" not in out


def test_matching_ports_or_remote_host_print_nothing(
    dev_env: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    dev_env.setenv("POSTGRES_HOST_PORT", "5433")
    for name in URLS:
        dev_env.setenv(name, "postgresql+asyncpg://drop_app:drop@localhost:5433/drop")
    assert _run(capsys) == (0, "")
    dev_env.setenv("DATABASE_URL", "postgresql+asyncpg://drop_app:drop@db.internal:6543/drop")
    assert _run(capsys) == (0, "")
    dev_env.setenv("POSTGRES_HOST_PORT", "nope")  # already a problem: no warning on top of it
    code, out = _run(capsys)
    assert code == 1
    assert "warning" not in out

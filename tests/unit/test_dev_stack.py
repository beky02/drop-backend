"""Review X9 (S-L7): the dev stack has default passwords and money switches, so it is loopback only."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

from app.shared.config import Settings
from tools import dev_tls
from tools.dev_keys import KEYS_DIR

COMPOSE = Path(__file__).resolve().parents[2] / "docker-compose.yml"


def test_every_compose_port_is_loopback() -> None:
    services = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]
    ports = [str(port) for service in services.values() for port in service.get("ports", [])]
    assert len(ports) >= 4
    assert [port for port in ports if not port.startswith("127.0.0.1:")] == []


def test_postgres_port_is_configurable_and_loopback() -> None:
    """B27: `POSTGRES_HOST_PORT` moves the host side (default 5432) beside a local Postgres; loopback."""
    postgres = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]["postgres"]
    assert postgres["ports"] == ["127.0.0.1:${POSTGRES_HOST_PORT:-5432}:5432"]


ROOT = COMPOSE.parent


def test_dev_migrates_after_compose_before_processes() -> None:
    """B27b D1: `make dev` runs the migrate step after `compose up --wait` and before the first process."""
    lines = (ROOT / "tools" / "dev.sh").read_text(encoding="utf-8").splitlines()

    def first(needle: str) -> int:
        return next(i for i, line in enumerate(lines) if needle in line and not line.lstrip().startswith("#"))

    compose = first("docker compose up -d --wait")
    migrate = first("python -m tools.dev_migrate")
    processes = first("uvicorn app.entrypoints.api:app")
    assert compose < migrate < processes
    assert "set -euo pipefail" in lines  # a refused migrate stops the script before the processes


def test_make_help_lists_seed_drop() -> None:
    """B27b criterion 5: `make help` lists `seed-drop` (it greps `target: ## help`), and it is phony."""
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert "\nseed-drop: ## dev/test only:" in makefile
    phony = next(line for line in makefile.splitlines() if line.startswith(".PHONY:"))
    assert "seed-drop" in phony.split()
    assert 'python -m tools.seed_drop --minutes "$(MINUTES)"' in makefile


# B27c: `DEV_TLS=1 make dev`, read from the script as above
DEV_SH = ROOT / "tools" / "dev.sh"
TODAY_GATEWAY = (
    "uv run --frozen uvicorn app.entrypoints.gateway:app --no-proxy-headers --no-access-log "
    "--ws-per-message-deflate false --ws-max-size 4096 --reload --reload-dir app --port 8001"
)


def _code() -> list[str]:
    return [
        line for line in DEV_SH.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("#")
    ]


def _index(lines: list[str], needle: str) -> int:
    return next(i for i, line in enumerate(lines) if needle in line)


def _tls_block(lines: list[str]) -> list[str]:
    """The first `if [ "$tls" = true ]` block, up to its `fi`."""
    start = _index(lines, 'if [ "$tls" = true ]; then')
    end = next(i for i in range(start, len(lines)) if lines[i].strip() == "fi")
    return lines[start : end + 1]


def test_dev_tls_makes_the_cert_and_exports_wss_before_preflight() -> None:
    lines = _code()
    block = _tls_block(lines)
    preflight = _index(lines, "python -m tools.dev_preflight")
    assert _index(lines, 'if [ "$tls" = true ]; then') < preflight < _index(lines, "docker compose up")
    assert any(line.strip().startswith("uv run --frozen python -m tools.dev_tls") for line in block)
    assert '  export LIVE_WS_URL="wss://localhost:8001/v1/live"' in [line.split("  #")[0] for line in block]
    assert "  preflight=(--tls)" in block
    assert (
        lines[preflight].strip()
        == 'uv run --frozen python -m tools.dev_preflight ${preflight[@]+"${preflight[@]}"}'
    )
    (gateway,) = [line for line in lines if "app.entrypoints.gateway" in line]
    assert gateway == f'{TODAY_GATEWAY} ${{gateway_tls[@]+"${{gateway_tls[@]}}"}} & pids+=($!)'


def test_dev_tls_paths_match_dev_tls() -> None:
    (line,) = [line.strip() for line in _tls_block(_code()) if line.strip().startswith("gateway_tls=(")]
    keys = "tools/keys"
    assert (
        line
        == f"gateway_tls=(--ssl-keyfile {keys}/{dev_tls.LEAF_KEY} --ssl-certfile {keys}/{dev_tls.LEAF_CERT})"
    )
    assert KEYS_DIR == ROOT / "tools" / "keys"  # where dev_tls writes by default
    text = DEV_SH.read_text(encoding="utf-8")
    assert f"$PWD/tools/keys/{dev_tls.CA_CERT}" in text and f"$PWD/tools/keys/{dev_tls.LEAF_CERT}" in text


def test_dev_tls_prints_https_wss_and_both_cert_paths() -> None:
    lines = _code()
    start = _index(lines, 'echo "api ')
    shown = lines[start : _index(lines, 'echo "telebirr')]
    assert shown == [
        'echo "api      http://localhost:8000/healthz   (docs: /docs)"',
        'if [ "$tls" = true ]; then',
        '  echo "gateway  https://localhost:8001/healthz  wss://localhost:8001/v1/live"',
        f'  echo "dev TLS  CA cert (trust this one) $PWD/tools/keys/{dev_tls.CA_CERT}"',
        f'  echo "         leaf cert $PWD/tools/keys/{dev_tls.LEAF_CERT}"',
        "else",
        '  echo "gateway  http://localhost:8001/healthz   ws://localhost:8001/v1/live"',  # today's line
        "fi",
    ]


def test_dev_without_tls_is_unchanged() -> None:
    """Switch off: the arrays stay empty, so the preflight and the gateway get today's arguments, and nothing
    outside the `if` block exports a URL or touches the TLS files."""
    lines = _code()
    block = _tls_block(lines)
    assert "preflight=()" in lines and "gateway_tls=()" in lines
    outside = [line for line in lines if line not in block]
    assert not [
        line for line in outside if any(s in line for s in ("LIVE_WS_URL", "tools.dev_tls", "--ssl", "--tls"))
    ]
    script = "set -euo pipefail\na=()\nprintf '[%s]' x ${a[@]+\"${a[@]}\"} y\n"
    out = subprocess.run(["/bin/bash", "-c", script], capture_output=True, text=True, check=True).stdout
    assert out == "[x][y]"  # an empty array adds no argument, even in macOS's bash 3.2


def _switch(value: str | None) -> subprocess.CompletedProcess[str]:
    lines = DEV_SH.read_text(encoding="utf-8").splitlines()
    start = _index(lines, 'case "${DEV_TLS:-}" in')
    case = "\n".join(lines[start : _index(lines, "esac") + 1])
    env = {"PATH": "/usr/bin:/bin"} | ({} if value is None else {"DEV_TLS": value})
    script = f'set -euo pipefail\n{case}\necho "tls=$tls"\n'
    return subprocess.run(["/bin/bash", "-c", script], capture_output=True, text=True, env=env, check=False)


@pytest.mark.parametrize(("value", "tls"), [(None, "false"), ("", "false"), ("0", "false"), ("1", "true")])
def test_dev_tls_switch_values(value: str | None, tls: str) -> None:
    result = _switch(value)
    assert (result.returncode, result.stdout) == (0, f"tls={tls}\n")


@pytest.mark.parametrize("value", ["yes", "true", "2", " 1"])
def test_dev_tls_other_value_stops(value: str) -> None:
    result = _switch(value)
    assert result.returncode == 1
    assert result.stdout == ""
    assert "make dev: DEV_TLS must be 1 (the gateway over wss) or unset" in result.stderr


def test_dev_script_parses() -> None:
    subprocess.run(["/bin/bash", "-n", str(DEV_SH)], check=True)


def test_nothing_under_app_reads_dev_tls() -> None:
    """The switch is the dev script's alone: no `Settings` field, no app code (B27c scope 1)."""
    hits = [path for path in (ROOT / "app").rglob("*.py") if "DEV_TLS" in path.read_text(encoding="utf-8")]
    assert hits == []
    assert "dev_tls" not in Settings.model_fields

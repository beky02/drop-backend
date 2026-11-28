"""Review X9 (S-L7): the dev stack has default passwords and money switches, so it is loopback only."""

from __future__ import annotations

from pathlib import Path

import yaml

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

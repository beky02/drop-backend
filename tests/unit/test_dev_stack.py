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

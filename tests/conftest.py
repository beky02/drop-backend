from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from tools.contract_marks import implemented_view

ROOT = Path(__file__).resolve().parent.parent
CONTRACTS = ROOT / "contracts"

# Tests never read the developer's .env and never talk to real services.
os.environ.setdefault("DROP_ENV", "test")
os.environ.setdefault("TELEBIRR_MODE", "mock")
os.environ.setdefault("SENTRY_DSN", "")
os.environ.setdefault("OTEL_EXPORTER_OTLP_ENDPOINT", "")

# Docker Desktop (macOS): Testcontainers' Ryuk reaper must mount the socket path *inside* the VM,
# not ~/.docker/run/docker.sock. Must be set before testcontainers is imported.
if sys.platform == "darwin":
    os.environ.setdefault("TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE", "/var/run/docker.sock")


@pytest.fixture(scope="session")
def contract_full() -> dict[str, Any]:
    """`openapi.yaml` as written, marks included (B17)."""
    data: dict[str, Any] = yaml.safe_load((CONTRACTS / "openapi.yaml").read_text(encoding="utf-8"))
    return data


@pytest.fixture(scope="session")
def contract(contract_full: dict[str, Any]) -> dict[str, Any]:
    """What the server does today: the contract without what is marked not built (`implemented_view`, B17).
    Every test that compares the code with the contract reads this one."""
    return implemented_view(contract_full)


@pytest.fixture(scope="session")
def ws_schema_full() -> dict[str, Any]:
    data: dict[str, Any] = json.loads((CONTRACTS / "ws-events.schema.json").read_text(encoding="utf-8"))
    return data


@pytest.fixture(scope="session")
def ws_schema(ws_schema_full: dict[str, Any]) -> dict[str, Any]:
    """The WS schema without what is marked not built (B17), as `contract`."""
    return implemented_view(ws_schema_full)


@pytest.fixture(autouse=True)
def fresh_flag_cache() -> None:
    """B18 (contract-keeper MAJOR 1): the flags' 5 s cache is per process, so a flag one test read must never
    answer the next one (a test would pass or fail by order, and lean on the 5 s TTL)."""
    from app.modules.flags.interface import clear_cache

    clear_cache()


# B13a: opt-in, every guarded wait timed against its bound (tests/_deadlines.py), before a helper is imported.
if os.environ.get("DROP_MEASURE_DEADLINES") == "1":
    from tests import _deadlines

    _deadlines.install()

    def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
        _deadlines.write()


# Testcontainers + per-role DB fixtures, shared by tests/integration and tests/concurrency (one container).
from tests._api import api  # noqa: E402
from tests._db import (  # noqa: E402
    app_engine,
    clean_db,
    db_urls,
    migrator_engine,
    paid_flags_on,
    pg_url,
    readonly_engine,
    redis_url,
)
from tests._keys import telebirr_keys  # noqa: E402
from tests._payments import pay  # noqa: E402

__all__ = [
    "api",
    "app_engine",
    "clean_db",
    "db_urls",
    "migrator_engine",
    "paid_flags_on",
    "pay",
    "pg_url",
    "readonly_engine",
    "redis_url",
    "telebirr_keys",
]

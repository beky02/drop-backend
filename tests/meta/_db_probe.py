"""B13d D3: a pytest plugin for `tests/meta/test_slow_marks.py`. After `-m` has deselected, it writes every
collected test whose fixtures (pytest's own closure) reach a container to the file `DROP_DB_PROBE_OUT` names,
one node id per line. Run with `--collect-only`: nothing runs, no container starts."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

CONTAINERS = frozenset({"pg_url", "redis_url"})  # tests/_db.py: Testcontainers Postgres and Redis


@pytest.hookimpl(trylast=True)  # after the mark plugin's deselection
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    found = [item.nodeid for item in items if CONTAINERS & set(getattr(item, "fixturenames", ()))]
    Path(os.environ["DROP_DB_PROBE_OUT"]).write_text("".join(f"{node}\n" for node in found))

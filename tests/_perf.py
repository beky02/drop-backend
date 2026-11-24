"""B13a (M4): a perf test's numbers, for `make perf`'s table.

`report("wallet_wait", {"max_ms": 12.5})` writes `build/wallet_wait.json`; with `key=` the figures go under
that key, so several tests can share one file. The file names:
- the tests that wrote it (`_tests`, from pytest's `PYTEST_CURRENT_TEST`), so `make perf` can name a perf test
  that wrote nothing;
- the pytest run (`_run`): a file left by another run is replaced, never merged into (B13 review L2).
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any, Final

RUN: Final = uuid.uuid4().hex  # one per pytest process
BUILD: Final = Path(__file__).resolve().parents[1] / "build"


def report(name: str, figures: dict[str, Any], *, key: str | None = None, build: Path | None = None) -> Path:
    build = build or BUILD
    build.mkdir(parents=True, exist_ok=True)
    path = build / f"{name}.json"
    current: dict[str, Any] = {}
    if path.is_file():
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            old = None
        if isinstance(old, dict) and old.get("_run") == RUN:
            current = old
    if key is None:
        current.update(figures)
    else:
        current[key] = figures
    tests = list(current.get("_tests", []))
    test = os.environ.get("PYTEST_CURRENT_TEST")
    if test and test not in tests:
        tests.append(test)
    current["_tests"] = tests
    current["_run"] = RUN
    path.write_text(json.dumps(current, indent=1) + "\n", encoding="utf-8")
    return path

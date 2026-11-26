"""B13d D3 (B13b Follow-ups 2): every test that needs a container is marked `slow` (or `perf`, `load`,
`chaos`), so `make check` and `make gate`'s fast tests need no Docker and the selection sees every DB test."""

from __future__ import annotations

import os
import subprocess  # nosec B404 - a fixed pytest command
import sys
from pathlib import Path

from tools.gate import FAST_MARKS

ROOT = Path(__file__).resolve().parents[2]


def _db_tests(tmp_path: Path, *args: str) -> list[str]:
    """The tests a collect-only run keeps (`args`: marks, paths) whose fixtures reach a container."""
    out = tmp_path / "db_tests.txt"
    argv = [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", "-p", "no:cov"]
    argv += ["-p", "tests.meta._db_probe", *args]
    env = {**os.environ, "DROP_DB_PROBE_OUT": str(out)}
    done = subprocess.run(argv, cwd=ROOT, env=env, capture_output=True, text=True, check=False)  # nosec B603
    assert done.returncode == 0, done.stdout[-2000:]
    return out.read_text().split()


def test_every_db_test_is_marked_slow(tmp_path: Path) -> None:
    unmarked = _db_tests(tmp_path, "-m", FAST_MARKS)
    assert unmarked == [], f"{len(unmarked)} tests need a container but aren't marked slow: {unmarked[:10]}"


def test_the_probe_sees_a_db_test(tmp_path: Path) -> None:
    """A gate that passes everything is worse than none: asked for a DB test file, the probe names them."""
    found = _db_tests(tmp_path, "tests/integration/test_db_helpers.py")
    assert found and all(node.startswith("tests/integration/test_db_helpers.py::") for node in found)

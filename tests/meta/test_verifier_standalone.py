"""B11: the public verifiers are standalone (spec: "copied standalone so it runs without the app"). They
import only the standard library, and run with `python -I` from a directory that holds nothing of the repo."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from tests._public_log import VERIFY_CHAIN, VERIFY_ROOT, run_tool

STDLIB_ONLY = {
    "__future__", "argparse", "collections.abc", "csv", "dataclasses", "datetime", "hashlib", "json", "re",
    "sys", "unicodedata",
}  # fmt: skip
TOOLS = (VERIFY_CHAIN, VERIFY_ROOT)


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, f"{path.name}: relative import"
            found.add(node.module or "")
    return found


@pytest.mark.parametrize("tool", TOOLS, ids=[t.name for t in TOOLS])
def test_imports_only_the_standard_library(tool: Path) -> None:
    imported = _imports(tool)
    assert imported <= STDLIB_ONLY, imported - STDLIB_ONLY
    assert all(m in sys.stdlib_module_names or m.split(".")[0] in sys.stdlib_module_names for m in imported)


@pytest.mark.parametrize("tool", TOOLS, ids=[t.name for t in TOOLS])
def test_runs_isolated_outside_the_repo(tool: Path, tmp_path: Path) -> None:
    copy = tmp_path / tool.name  # a stranger's copy of the one file
    copy.write_bytes(tool.read_bytes())
    proc = subprocess.run(
        [sys.executable, "-I", str(copy), "--help" if tool is VERIFY_CHAIN else "missing.json"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == (0 if tool is VERIFY_CHAIN else 1), proc.stderr
    assert "Traceback" not in proc.stderr


def test_bad_arguments_exit_2(tmp_path: Path) -> None:
    (tmp_path / "log.csv").write_text(
        "seq,handle,bid_number,accepted_at,prev_hash,hash\r\n", encoding="utf-8"
    )
    base = ["log.csv", "--start", "2026-12-01T17:00:00.000Z", "--ladder", "200", "--phases", "[[0,300]]"]
    for drop, extra in (("nope", []), ("0192f3a0-0000-7000-8000-000000000001", ["--ladder", "2.5"])):
        proc = run_tool(VERIFY_CHAIN, tmp_path, [*base, "--drop", drop, *extra])
        assert proc.returncode == 2 and "bad arguments" in proc.stderr
    assert run_tool(VERIFY_ROOT, tmp_path, []).returncode == 2

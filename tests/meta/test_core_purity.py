"""app/core stays pure (B02 criterion 3) and every property test runs ≥ 500 examples (criterion 2).

import-linter (`core-is-pure` in .importlinter) forbids app.* and the I/O libraries, but grimp doesn't
model the standard library, so `os`, `socket`, `time`, `decimal` … would slip through. This walks the
AST instead, with an allowlist, and also bans calls that read the wall clock or the host's timezone.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests.property._settings import FAST, FAST_EXAMPLES, MIN_EXAMPLES, PROPERTY

ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / "app" / "core"
PROPERTY_TESTS = ROOT / "tests" / "property"

ALLOWED_MODULES = {
    "__future__",
    "collections.abc",
    "dataclasses",
    "datetime",  # types and arithmetic only; the calls below are banned
    "enum",
    "functools",
    "hashlib",
    "itertools",
    "json",
    "re",
    "typing",
    "unicodedata",  # NFC check for hash-chain handles (data compiled into Python)
}
# `decimal` is deliberately absent: money is integer santim (CLAUDE.md rule 1).
BANNED_ATTR_CALLS = {"now", "utcnow", "today", "fromtimestamp", "utcfromtimestamp"}
BANNED_NAME_CALLS = {"open", "print", "input", "eval", "exec", "compile", "__import__", "breakpoint"}


def _allowed(module: str) -> bool:
    return module in ALLOWED_MODULES or module == "app.core" or module.startswith("app.core.")


def violations(source: str) -> list[str]:
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found += [f"import {a.name}" for a in node.names if not _allowed(a.name)]
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and not _allowed(node.module or ""):
                found.append(f"from {node.module} import …")
        elif isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Attribute) and f.attr in BANNED_ATTR_CALLS:
                found.append(f".{f.attr}() reads the wall clock or the host timezone")
            elif isinstance(f, ast.Attribute) and f.attr == "astimezone" and not (node.args or node.keywords):
                found.append(".astimezone() with no argument uses the host timezone")
            elif isinstance(f, ast.Name) and f.id in BANNED_NAME_CALLS:
                found.append(f"{f.id}() is I/O or dynamic code")
    return found


def test_core_has_modules() -> None:
    expected = {"money", "clock", "fees", "limits", "payments", "hashchain", "phone"}
    assert {p.stem for p in CORE.glob("*.py")} >= expected


@pytest.mark.parametrize("path", sorted(CORE.glob("*.py")), ids=lambda p: p.name)
def test_core_imports_only_allowlisted_modules(path: Path) -> None:
    imports = [v for v in violations(path.read_text(encoding="utf-8")) if "import" in v]
    assert imports == []


@pytest.mark.parametrize("path", sorted(CORE.glob("*.py")), ids=lambda p: p.name)
def test_core_has_no_wall_clock_calls(path: Path) -> None:
    calls = [v for v in violations(path.read_text(encoding="utf-8")) if "import" not in v]
    assert calls == []


# ---------------------------------------------------------------- the check itself must catch violations
@pytest.mark.parametrize(
    "source",
    [
        "import os\n",
        "from pathlib import Path\n",
        "import time\n",
        "from decimal import Decimal\n",
        "import app.shared.config\n",
        "from app.modules.wallet import interface\n",
    ],
)
def test_purity_check_rejects_os_import(source: str) -> None:
    assert violations(source), source


@pytest.mark.parametrize(
    "source",
    [
        "from datetime import datetime\nx = datetime.now()\n",
        "import datetime\nx = datetime.datetime.utcnow()\n",
        "from datetime import date\nx = date.today()\n",
        "from datetime import datetime\nx = datetime.fromtimestamp(0)\n",
        "def f(dt):\n    return dt.astimezone()\n",
    ],
)
def test_purity_check_rejects_datetime_now(source: str) -> None:
    assert violations(source), source


@pytest.mark.parametrize("source", ["import time\nt = time.time()\n", "open('x')\n", "print(1)\n"])
def test_purity_check_rejects_time_time(source: str) -> None:
    assert violations(source), source


def test_purity_check_accepts_clean_core_code() -> None:
    clean = (
        "from __future__ import annotations\n"
        "from datetime import UTC, datetime\n"
        "from app.core.money import Santim\n"
        "from . import clock\n"
        "def f(dt: datetime) -> datetime:\n    return dt.astimezone(UTC)\n"
    )
    assert violations(clean) == []


# ---------------------------------------------------------------- criterion 2: ≥ 500 examples each
def test_property_tests_use_at_least_500_examples() -> None:
    assert MIN_EXAMPLES >= 500
    # make check opts into a 100-example smoke run; everything else (make verify, CI) must use the full 500
    assert PROPERTY.max_examples == (FAST_EXAMPLES if FAST else MIN_EXAMPLES)
    unsettled: list[str] = []
    count = 0
    for path in sorted(PROPERTY_TESTS.glob("test_*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.FunctionDef):
                continue
            names = {_decorator_name(d) for d in node.decorator_list}
            if "given" in names:
                count += 1
                if "PROPERTY" not in names:
                    unsettled.append(f"{path.name}::{node.name}")
    assert count >= 5, "expected the B02 property tests"
    assert unsettled == [], "every @given test needs @PROPERTY (≥ 500 examples)"


def _decorator_name(d: ast.expr) -> str:
    target = d.func if isinstance(d, ast.Call) else d
    if isinstance(target, ast.Name):
        return target.id
    if isinstance(target, ast.Attribute):
        return target.attr
    return ""

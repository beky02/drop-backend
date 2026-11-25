"""`make verify` (B13): every step runs whatever happened before it, then a table, then the exit.

The steps are the gate's commands from before B13, with one change: pytest skips the `perf` tests, which
measure time and run under `make perf`, without coverage. One red step no longer hides the others (B09d's last
run never reached contract drift, import-linter, bandit or pip-audit).

    python -m tools.gate            # exit 0 only if every step passed
"""

from __future__ import annotations

import os
import subprocess  # nosec B404 - fixed commands of our own, never a shell
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

UV = os.environ.get("UV", "uv")


@dataclass(frozen=True, slots=True)
class Step:
    name: str
    argv: tuple[str, ...]
    env: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Outcome:
    name: str
    code: int
    seconds: float


Runner = Callable[[Step], int]

# B13: timing tests run in `make perf`; B12 (D3): load and chaos tests in `make load` / `make chaos`
VERIFY_MARKS: Final = "not perf and not load and not chaos"

STEPS: tuple[Step, ...] = (
    Step("ruff", (UV, "run", "--frozen", "ruff", "check", ".")),
    Step("format", (UV, "run", "--frozen", "ruff", "format", "--check", ".")),
    Step("mypy", (UV, "run", "--frozen", "mypy", "app", "tools", "tests", "migrations/env.py")),
    Step(
        "pytest",  # cov scope: app/core (pyproject)
        (
            UV,
            "run",
            "--frozen",
            "pytest",
            "-m",
            VERIFY_MARKS,
            "--junitxml=build/verify-junit.xml",  # B13a: each test's call time, for the margins in
            "-o",  # tests/meta/timed_in_verify.py
            "junit_duration_report=call",
            "--cov",
            "--cov-report=term-missing",
            "--cov-fail-under=100",
        ),
        {"DROP_FAST_PROPERTIES": "0"},
    ),
    Step("contract drift", (UV, "run", "--frozen", "python", "-m", "tools.contract_drift")),
    Step("import-linter", (UV, "run", "--frozen", "lint-imports")),
    Step("bandit", (UV, "run", "--frozen", "bandit", "-q", "-c", "pyproject.toml", "-r", "app", "tools")),
    Step(
        "pip-audit",
        (
            UV,
            "run",
            "--frozen",
            "pip-audit",
            "--skip-editable",
            "--progress-spinner",
            "off",
            "--timeout",
            "60",
        ),
    ),
)


def run_step(step: Step) -> int:
    print(f"\n==> {step.name}: {' '.join(step.argv)}", flush=True)
    env = {**os.environ, **step.env}
    return subprocess.run(list(step.argv), env=env, check=False).returncode  # noqa: S603  # nosec B603


def run_all(
    steps: Sequence[Step], runner: Runner = run_step, clock: Callable[[], float] = time.monotonic
) -> list[Outcome]:
    outcomes = []
    for step in steps:
        began = clock()
        code = runner(step)
        outcomes.append(Outcome(step.name, code, round(clock() - began, 1)))
    return outcomes


def exit_code(outcomes: Sequence[Outcome]) -> int:
    return 1 if any(o.code != 0 for o in outcomes) else 0


def summary(outcomes: Sequence[Outcome]) -> str:
    width = max(len(o.name) for o in outcomes)
    lines = ["", "make verify:"]
    for o in outcomes:
        result = "ok" if o.code == 0 else f"FAILED (exit {o.code})"
        lines.append(f"  {o.name:<{width}}  {result:<16} {o.seconds:>7.1f} s")
    failed = [o.name for o in outcomes if o.code != 0]
    lines.append(f"  {'failed: ' + ', '.join(failed) if failed else 'all passed'}")
    return "\n".join(lines)


def main() -> int:
    outcomes = run_all(STEPS)
    print(summary(outcomes))
    return exit_code(outcomes)


if __name__ == "__main__":
    sys.exit(main())

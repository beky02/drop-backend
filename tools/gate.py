"""`make verify` (B13) and `make gate` (B13b): every step runs whatever happened before it, then a table, then
the exit.

`make verify`: the gate's commands from before B13, with one change: pytest skips the `perf` tests, which
measure time and run under `make perf`, without coverage. One red step no longer hides the others (B09d's last
run never reached contract drift, import-linter, bandit or pip-audit).

`make gate` (`--scoped`, B13b): the same static steps and `make golden`, every fast test as verify runs
them (500 property examples, app/core at 100 %), the slow tests the diff reaches (`tools/selection.py`, no
coverage), then `make perf AB=main` on the perf tests the perf-path changes reach: after pytest, never
alongside it.

    python -m tools.gate            # make verify: exit 0 only if every step passed
    python -m tools.gate --scoped   # make gate (see tools/selection.py for its options)
"""

from __future__ import annotations

import os
import subprocess  # nosec B404 - fixed commands of our own, never a shell
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from tools import selection
from tools.runlog import FAULTHANDLER, NAMED, tee

UV = os.environ.get("UV", "uv")


@dataclass(frozen=True, slots=True)
class Step:
    name: str
    argv: tuple[str, ...]
    env: Mapping[str, str] = field(default_factory=dict)
    skip: str = ""  # why it needn't run: it passes without running
    refuse: str = ""  # why a required step won't run: it fails without running
    log: str = ""  # B13g: the step's whole output, unfiltered, also goes to this file


@dataclass(frozen=True, slots=True)
class Outcome:
    name: str
    code: int
    seconds: float
    note: str = ""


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
            *FAULTHANDLER,  # B13g: a test past 10 min prints every stack
            *NAMED,  # B13g: each test id as it starts, so the log names a hung one
        ),
        {"DROP_FAST_PROPERTIES": "0"},
        log="build/verify-pytest.log",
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

# ---------------------------------------------------------------- make gate (B13b)
FAST_MARKS: Final = "not slow and not perf and not load and not chaos"
SLOW_MARKS: Final = selection.SLOW_MARKS
_BY_NAME = {step.name: step for step in STEPS}
STATIC: tuple[Step, ...] = (
    _BY_NAME["ruff"],
    _BY_NAME["format"],
    _BY_NAME["mypy"],
    _BY_NAME["import-linter"],
    _BY_NAME["contract drift"],
    Step("golden", ("make", "golden")),
    _BY_NAME["bandit"],
    _BY_NAME["pip-audit"],
)


def scoped_steps(
    chosen: selection.Selection, *, base: str = "main", no_perf: bool = False, replay: bool = False
) -> tuple[Step, ...]:
    """`make gate`'s steps for a selection: the static ones, every fast test, its slow tests, its perf."""
    fast = Step(
        "fast tests",  # cov scope: app/core (pyproject); the fast tests alone hold it at 100 %
        (
            UV,
            "run",
            "--frozen",
            "pytest",
            "-m",
            FAST_MARKS,
            "--junitxml=build/gate-fast-junit.xml",
            "-o",
            "junit_duration_report=call",
            "--cov",
            "--cov-report=term-missing",
            "--cov-fail-under=100",
            *FAULTHANDLER,
        ),
        {"DROP_FAST_PROPERTIES": "0"},
    )
    files = () if chosen.full else tuple(sorted(chosen.files))
    slow = Step(
        "slow tests",  # no coverage: the fast tests hold app/core, and coverage slows every DB test
        (
            UV,
            "run",
            "--frozen",
            "pytest",
            "-m",
            SLOW_MARKS,
            "--junitxml=build/gate-junit.xml",
            "-o",
            "junit_duration_report=call",
            *FAULTHANDLER,  # B13g: B23d's slow run hung an hour and named no test
            *NAMED,
            *files,
        ),
        skip="" if chosen.full or files else "no slow test reaches the diff",
        log="build/gate-slow.log",
    )
    ids = tuple(sorted(chosen.perf))
    perf_argv = (
        UV,
        "run",
        "--frozen",
        "python",
        "-m",
        "tools.perf",
        "--ab",
        base,
        "--rounds",
        "2",
        "--settle",  # right after the slow tests the load is still up (concurrency-clock, B13b)
        "180",
        "--select",
        *ids,
    )
    if not chosen.perf_paths:
        perf = Step("perf", (), skip="no perf path changed")
    elif (
        not ids
    ):  # selection runs every perf test when the graph reaches none: this is a collection gone wrong
        perf = Step("perf", (), refuse=f"no perf test collected for {', '.join(chosen.perf_paths)}")
    elif no_perf:
        perf = Step("perf", perf_argv, refuse=f"required ({len(ids)} tests), not run (PERF=0)")
    elif replay:  # perf compares the working tree with the base, not the range's end with its start
        perf = Step(
            "perf", perf_argv, refuse=f"required ({len(ids)} tests), not run for a replayed range (DIFF)"
        )
    else:
        perf = Step("perf", perf_argv)
    return (*STATIC, fast, slow, perf)


def run_step(step: Step) -> int:
    print(f"\n==> {step.name}: {' '.join(step.argv)}", flush=True)
    env = {**os.environ, **step.env}
    if step.log:
        print(f"    (all of it also in {step.log})", flush=True)
        return tee(step.argv, Path(step.log), env=env)
    return subprocess.run(list(step.argv), env=env, check=False).returncode  # noqa: S603  # nosec B603


def run_all(
    steps: Sequence[Step], runner: Runner = run_step, clock: Callable[[], float] = time.monotonic
) -> list[Outcome]:
    outcomes = []
    for step in steps:
        if step.skip:
            outcomes.append(Outcome(step.name, 0, 0.0, f"skipped: {step.skip}"))
            continue
        if step.refuse:
            outcomes.append(Outcome(step.name, 1, 0.0, f"NOT RUN: {step.refuse}"))
            continue
        began = clock()
        code = runner(step)
        outcomes.append(Outcome(step.name, code, round(clock() - began, 1)))
    return outcomes


def exit_code(outcomes: Sequence[Outcome]) -> int:
    return 1 if any(o.code != 0 for o in outcomes) else 0


def summary(outcomes: Sequence[Outcome], title: str = "make verify") -> str:
    width = max(len(o.name) for o in outcomes)
    lines = ["", f"{title}:"]
    for o in outcomes:
        result = "ok" if o.code == 0 else f"FAILED (exit {o.code})"
        note = f"  {o.note}" if o.note else ""
        lines.append(f"  {o.name:<{width}}  {result:<16} {o.seconds:>7.1f} s{note}")
    failed = [o.name for o in outcomes if o.code != 0]
    lines.append(f"  {'failed: ' + ', '.join(failed) if failed else 'all passed'}")
    return "\n".join(lines)


def scoped(argv: Sequence[str]) -> int:
    args = selection.arguments(argv, prog="make gate")
    tree = selection.load_tree()
    changed = selection.changed_paths(base=args.base, diff=args.diff)
    added = selection.added_paths(base=args.base, diff=args.diff)  # B13d: a new migration, not an applied one
    edits = selection.edits_of(changed, base=args.base, diff=args.diff)  # B13e: a helper's change, by symbol
    chosen = selection.select(
        changed, tree, added=added, not_code=args.not_code, extra=args.extra, edits=edits
    )
    where = args.diff or f"the working tree against its merge base with {args.base}"
    print(
        f"make gate: {len(changed)} changed paths ({where})\n{selection.describe(chosen, tree)}", flush=True
    )
    steps = scoped_steps(chosen, base=args.base, no_perf=args.no_perf, replay=args.diff is not None)
    if args.dry_run:
        for step in steps:
            print(
                f"  {step.name}: "
                + (f"({step.skip or step.refuse}) " if step.skip or step.refuse else "")
                + " ".join(step.argv)
                + (f"  > {step.log}" if step.log else "")
            )
        return 0
    began = time.monotonic()
    outcomes = run_all(steps)
    print(summary(outcomes, "make gate"))
    print(f"  total {time.monotonic() - began:.0f} s")
    return exit_code(outcomes)


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--scoped"]:
        return scoped(argv[1:])
    outcomes = run_all(STEPS)
    print(summary(outcomes))
    return exit_code(outcomes)


if __name__ == "__main__":
    sys.exit(main())

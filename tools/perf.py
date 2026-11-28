"""`make perf` (B13, B13a): the timing tests, without coverage, on a machine fit to time them, and an A/B.

- Refuses on battery (exit 2): on battery the bid guard fails on `main` too (B09j). The 1-minute load is
  sampled at the start and before and after each run; a run above 4 is marked `loaded` in `build/perf.json`.
- Collects the `perf` tests (a collection error or an empty selection stops it: an empty id list would run the
  whole suite) and runs them by node id, never with coverage (`-p no:cov`; under coverage the bid HTTP p95 is
  170-250 ms on `main` and on a branch alike, B09d). Each run writes a junit file, for every test's outcome.
- Gathers the `build/*.json` the tests wrote during the run into `build/perf.json`. A test writes its numbers
  with `tests/_perf.py::report`, which names it in the file's `_tests`; a working-tree test that ran without
  numbers is named ("no numbers: …").
- `--ab <ref>`: a worktree of `<ref>` in `build/perf-ab/`, and the working tree, `--rounds` times in ABBA
  order (round 1 the ref first, round 2 the tree first, …). Both run the same tests: the working tree's ids
  that `<ref>` has, where a `_tight` id missing in `<ref>` runs under its old name there (B13 renamed them).
  The ids `<ref>` lacks run once more, on their own, after the A/B ("working-only"). Both trees run with this
  interpreter, from their own root, so each imports its own `app`. The worktree is removed afterwards.
- `--select <id or file> …` (B13b, `make gate`): only those perf tests, on both sides of the A/B. One that
  matches no perf test stops it (exit 2), as an empty collection does.
- `--settle <s>` (B13b, `make gate`: right after its pytest step): first wait up to that long, in 5 s steps,
  for the 1-minute load to fall to 4 or below.

    python -m tools.perf [--ab main] [--rounds 2] [--select ID ...] [--settle 180]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess  # nosec B404 - fixed commands of our own, never a shell
import sys
import time
import xml.etree.ElementTree as ET  # nosec B405 - our own pytest's junit files, never input from outside
from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from tools.runlog import FAULTHANDLER

ROOT: Final = Path(__file__).resolve().parents[1]
LOAD_WARN: Final = 4.0
NOT_RESULTS: Final = frozenset({"perf.json", "openapi.generated.json"})
HEADLINE: Final = re.compile(r"(^|\.)((p50|p95|p99|max)(_ms)?|(?!criterion)[a-z0-9_]*_ms)$")
JUNIT: Final = "build/perf-junit.xml"
TIGHT: Final = "_tight"

Runner = Callable[[list[str], Path], int]


class PerfError(Exception):
    """`make perf` can't run what it was asked to (a collection error, nothing to run)."""


def parse_collected(code: int, out: str) -> list[str]:
    """The node ids of `pytest --collect-only` output; anything but a clean, non-empty collection stops us."""
    ids = [line.strip() for line in out.splitlines() if "::" in line and not line.startswith(" ")]
    if code == 5 or (code == 0 and not ids):  # 5: pytest collected nothing
        raise PerfError("no perf tests were collected")
    if code != 0:
        raise PerfError(f"collecting the perf tests failed (exit {code}):\n{out[-2000:]}")
    return ids


def selected(ids: Sequence[str], select: Sequence[str]) -> list[str]:
    """The collected ids `select` names: an id itself, or every id of a file. Anything it names that isn't a
    collected perf test stops us: a typo must not shrink the run without a word."""
    chosen = [node for node in ids if any(node == s or node.startswith(f"{s}::") for s in select)]
    unknown = [s for s in select if not any(node == s or node.startswith(f"{s}::") for node in ids)]
    if unknown:
        raise PerfError(f"--select names no perf test: {', '.join(unknown)}")
    return chosen


def pytest_argv(ids: Sequence[str], junit: Path) -> list[str]:
    """These node ids only, a junit file per run, never coverage."""
    if not ids:
        raise ValueError("an empty selection would run every test")
    return [
        sys.executable,
        "-m",
        "pytest",
        "-p",
        "no:cacheprovider",
        "-p",
        "no:cov",
        f"--junitxml={junit}",
        "-o",
        "junit_duration_report=call",
        *FAULTHANDLER,  # B13g: a test past 10 min prints every stack
        *ids,
    ]  # addopts has -q


def _function(node: str) -> tuple[str, str, str]:
    """(path, function, params) of a node id."""
    path, _, rest = node.partition("::")
    name = rest.split("::")[-1]
    function, bracket, params = name.partition("[")
    return path, function, bracket + params


def _defines(root: Path, path: str, function: str) -> bool:
    source = root / path
    return source.is_file() and re.search(rf"def {re.escape(function)}\(", source.read_text()) is not None


def ref_ids(
    root: Path, ids: Sequence[str], collected: Collection[str] | None = None
) -> tuple[dict[str, str], list[str]]:
    """The working tree's ids `root` has, each with the id it runs under there; and the ones it lacks.
    `collected`: the ref's own perf ids, when it has the marker (B13 on), so an id is there only if pytest
    would run it; a ref older than B13 is asked by function name instead (its old ids aren't `perf`)."""
    mapped: dict[str, str] = {}
    missing: list[str] = []
    for node in ids:
        path, function, params = _function(node)
        old = "::".join([*node.split("::")[:-1], function.removesuffix(TIGHT) + params])
        if collected is not None:
            there = (
                node if node in collected else old if function.endswith(TIGHT) and old in collected else None
            )
        elif _defines(root, path, function):
            there = node
        elif function.endswith(TIGHT) and _defines(root, path, function.removesuffix(TIGHT)):
            there = old
        else:
            there = None
        if there is None:
            missing.append(node)
        else:
            mapped[node] = there
    return mapped, missing


def gather(build: Path, since: float, ran: Collection[str] | None = None) -> dict[str, Any]:
    """What the tests wrote into `build/` during the run, by file name. `ran`: the run's tests; then only the
    files those tests tagged (`tests/_perf.py`) count, never one a concurrent `make verify` wrote."""
    results: dict[str, Any] = {}
    if not build.is_dir():
        return results
    for path in sorted(build.glob("*.json")):
        if path.name not in NOT_RESULTS and path.stat().st_mtime >= since:
            value = json.loads(path.read_text())
            if ran is not None and not (isinstance(value, dict) and tagged({path.stem: value}) & set(ran)):
                continue
            results[path.stem] = value
    return results


def outcomes(junit: Path) -> dict[str, str]:
    """Each test's outcome in one run's junit file: ok, FAILED, xfail or skip."""
    if not junit.is_file():
        return {}
    found: dict[str, str] = {}
    for case in ET.parse(junit).iter("testcase"):  # noqa: S314  # nosec B314 - see the import
        name = case.get("name", "?")
        if case.find("failure") is not None or case.find("error") is not None:
            found[name] = "FAILED"
        elif (skipped := case.find("skipped")) is not None:
            found[name] = "xfail" if skipped.get("type") == "pytest.xfail" else "skip"
        else:
            found[name] = "ok"
    return found


def tagged(results: dict[str, Any]) -> set[str]:
    """The tests that wrote numbers: `tests/_perf.py::report` names them in each file's `_tests`."""
    names: set[str] = set()
    for value in results.values():
        if isinstance(value, dict):
            for current in value.get("_tests", []):
                names.add(str(current).split(" ")[0].split("::")[-1])
    return names


def headline(results: dict[str, Any]) -> dict[str, float]:
    flat: dict[str, float] = {}

    def walk(prefix: str, value: Any) -> None:
        if isinstance(value, dict):
            for key, sub in value.items():
                if not str(key).startswith("_"):
                    walk(f"{prefix}.{key}" if prefix else str(key), sub)
        elif isinstance(value, int | float) and not isinstance(value, bool) and HEADLINE.search(prefix):
            flat[prefix] = float(value)

    walk("", results)
    return flat


def _columns(runs: Sequence[dict[str, Any]]) -> list[str]:
    return [f"{run['tree']} r{run['round']}" + (" L" if run.get("loaded") else "") for run in runs]


def table(runs: Sequence[dict[str, Any]]) -> str:
    columns = _columns(runs)
    rows = [headline(run["results"]) for run in runs]
    keys = sorted({key for row in rows for key in row})
    results = [run.get("outcomes", {}) for run in runs]
    tests = sorted({name for outcome in results for name in outcome})
    width = max([len(key) for key in [*keys, *tests]] + [10])
    cell = max([len(c) for c in columns] + [12])
    lines = [f"{'':<{width}}  " + "  ".join(f"{c:>{cell}}" for c in columns)]
    for key in keys:
        cells = [f"{row[key]:>{cell}.1f}" if key in row else f"{'-':>{cell}}" for row in rows]
        lines.append(f"{key:<{width}}  " + "  ".join(cells))
    if tests:
        lines.append("")
    for name in tests:
        lines.append(f"{name:<{width}}  " + "  ".join(f"{o.get(name, '-'):>{cell}}" for o in results))
    lines.append(f"{'exit':<{width}}  " + "  ".join(f"{run['exit']:>{cell}}" for run in runs))
    lines.append(f"{'load (max)':<{width}}  " + "  ".join(f"{_load(run):>{cell}.1f}" for run in runs))
    return "\n".join(lines)


def _load(run: dict[str, Any]) -> float:
    return float(max(run.get("load_before", 0.0), run.get("load_after", 0.0)))


@dataclass
class Tool:
    root: Path
    power: Callable[[], str]  # "ac", "battery" or "unknown"
    load: Callable[[], float]
    runner: Runner
    collect: Callable[[Path], list[str]]
    worktree: Callable[[str], AbstractContextManager[Path]]
    commit: Callable[[Path], str]
    sleep: Callable[[float], None] = time.sleep

    def settle(self, seconds: float) -> float:
        """The load after waiting up to `seconds` for it to fall to `LOAD_WARN` or below."""
        load, waited = self.load(), 0.0
        while load > LOAD_WARN and waited < seconds:
            self.sleep(5.0)
            waited += 5.0
            load = self.load()
        if waited:
            print(f"make perf: waited {waited:.0f} s for the load to settle: {load:.1f}")
        return load

    def _one(self, tree: str, round_: int, ids: Sequence[str], cwd: Path) -> dict[str, Any]:
        junit = cwd / JUNIT
        junit.unlink(missing_ok=True)
        before = self.load()
        since = time.time()
        code = self.runner(pytest_argv(ids, junit), cwd)
        after = self.load()
        ran = outcomes(junit)
        mine = tree in ("working", "working-only")  # our tests tag what they write; a ref's may not
        return {
            "tree": tree,
            "round": round_,
            "exit": code,
            "load_before": before,
            "load_after": after,
            "loaded": max(before, after) > LOAD_WARN,
            "outcomes": ran,
            "results": gather(cwd / "build", since, set(ran) if mine else None),
        }

    def _runs(self, ab: str | None, rounds: int, ids: list[str]) -> list[dict[str, Any]]:
        if ab is None:
            return [self._one("working", 1, ids, self.root)]
        runs: list[dict[str, Any]] = []
        if rounds % 2:
            print(f"make perf: {rounds} round(s): ABBA needs an even number, so the ref goes first once more")
        with self.worktree(ab) as ref_root:
            try:
                collected: list[str] | None = self.collect(ref_root)
            except PerfError:  # older than B13: no `perf` marker
                collected = None
            mapped, missing = ref_ids(ref_root, ids, collected)
            for node in missing:
                print(f"make perf: not in {ab}: {node}")
            for node, old in mapped.items():
                if old != node:
                    print(f"make perf: in {ab} as {old}: {node}")
            compared = list(mapped)
            for round_ in range(1, rounds + 1):
                arms = [(ab, list(mapped.values()), ref_root), ("working", compared, self.root)]
                for tree, selection, cwd in arms if round_ % 2 else arms[::-1]:  # ABBA
                    if selection:
                        runs.append(self._one(tree, round_, selection, cwd))
        if missing:  # apart from the compared ones: they never share a session with them
            runs.append(self._one("working-only", 1, missing, self.root))
        return runs

    def run(self, *, ab: str | None, rounds: int, select: Sequence[str] = (), settle: float = 0.0) -> int:
        power = self.power()
        if power == "battery":
            print("make perf: on battery, refusing (timings on battery fail on main too; plug in)")
            return 2
        load = self.settle(settle) if settle else self.load()
        if load > LOAD_WARN:
            print(f"make perf: load {load:.1f} is above {LOAD_WARN}: the numbers are marked loaded")
        if power == "unknown":
            print("make perf: power source unknown: make sure the machine is plugged in")
        try:
            ids = self.collect(self.root)
            if select:
                ids = selected(ids, select)
                print(f"make perf: {len(ids)} selected: {' '.join(ids)}")
        except PerfError as exc:
            print(f"make perf: {exc}")
            return 2
        runs = self._runs(ab, rounds, ids)
        record = {
            "commit": self.commit(self.root),
            "ab": ab,
            "select": list(select),
            "power": power,
            "load": load,
            "loaded": load > LOAD_WARN or any(run["loaded"] for run in runs),
            "runs": runs,
        }
        build = self.root / "build"
        build.mkdir(parents=True, exist_ok=True)
        (build / "perf.json").write_text(json.dumps(record, indent=1) + "\n")
        print(table(runs))
        mine = [run for run in runs if run["tree"] in ("working", "working-only")]
        ran = {name for run in mine for name, o in run["outcomes"].items() if o in ("ok", "FAILED")}
        with_numbers = set().union(*(tagged(run["results"]) for run in mine)) if mine else set()
        for name in sorted(ran - with_numbers):
            print(f"make perf: no numbers: {name}")
        return 0 if all(run["exit"] == 0 for run in runs) else 1


# ---------------------------------------------------------------- the real machine
def read_power() -> str:
    if os.uname().sysname == "Darwin":
        out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, check=False).stdout  # noqa: S607  # nosec B603 B607
        if "AC Power" in out:
            return "ac"
        return "battery" if "Battery Power" in out else "unknown"
    supplies = Path("/sys/class/power_supply")
    if supplies.is_dir():
        for supply in supplies.iterdir():
            kind = (supply / "type").read_text().strip() if (supply / "type").is_file() else ""
            online = (supply / "online").read_text().strip() if (supply / "online").is_file() else ""
            if kind == "Mains" and online == "1":
                return "ac"
        for supply in supplies.iterdir():
            status = (supply / "status").read_text().strip() if (supply / "status").is_file() else ""
            if status == "Discharging":
                return "battery"
    return "unknown"


def run_pytest(argv: list[str], cwd: Path) -> int:
    print(f"\n==> {cwd}: {' '.join(argv[1:])}", flush=True)
    return subprocess.run(argv, cwd=cwd, check=False).returncode  # noqa: S603  # nosec B603


def collect_perf_ids(cwd: Path) -> list[str]:
    # no -q of our own: addopts has one, and a second hides the node ids
    argv = [
        sys.executable,
        "-m",
        "pytest",
        "--collect-only",
        "-p",
        "no:cacheprovider",
        "-p",
        "no:cov",
        "-m",
        "perf",
    ]
    done = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, check=False)  # noqa: S603  # nosec B603
    return parse_collected(done.returncode, done.stdout + done.stderr)


def git(*args: str, cwd: Path = ROOT) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)  # noqa: S603, S607  # nosec B603 B607
    return done.stdout.strip()


@contextmanager
def ref_worktree(ref: str) -> Iterator[Path]:
    path = ROOT / "build" / "perf-ab" / re.sub(r"[^A-Za-z0-9._-]", "_", ref)
    if path.exists():
        git("worktree", "remove", "--force", str(path))
    git("worktree", "add", "--detach", str(path), ref)
    try:
        yield path
    finally:
        git("worktree", "remove", "--force", str(path))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="make perf")
    parser.add_argument("--ab", help="a ref to compare with, alternating (e.g. main)")
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--select", nargs="+", default=[], help="these perf ids or files only (B13b)")
    parser.add_argument("--settle", type=float, default=0.0, help="wait up to this long for load <= 4 (B13b)")
    args = parser.parse_args(argv)
    tool = Tool(
        root=ROOT,
        power=read_power,
        load=lambda: os.getloadavg()[0],
        runner=run_pytest,
        collect=collect_perf_ids,
        worktree=ref_worktree,
        commit=lambda cwd: git("rev-parse", "--short", "HEAD", cwd=cwd),
    )
    return tool.run(ab=args.ab, rounds=max(1, args.rounds), select=args.select, settle=args.settle)


if __name__ == "__main__":
    sys.exit(main())

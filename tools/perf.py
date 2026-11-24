"""`make perf` (B13): the timing tests, without coverage, on a machine fit to time them, and an A/B.

- Refuses on battery (exit 2): on battery the bid guard fails on `main` too (B09j). Above a 1-minute load of 4
  it warns, and every result is marked `loaded` in `build/perf.json`.
- Runs `pytest -m perf`, never with coverage (under coverage the bid HTTP p95 is 170-250 ms on `main` and on a
  branch alike, B09d). Then gathers the `build/*.json` the tests wrote during the run into `build/perf.json`.
- `--ab <ref>`: a worktree of `<ref>` in `build/perf-ab/`, and the working tree's perf tests, alternating, ref
  first, `--rounds` times. Both run with this interpreter, from their own root, so each imports its own `app`.
  A ref without the `perf` marker (older than B13) gets the working tree's node ids: the ones it doesn't have
  are listed as "not in <ref>". The worktree is removed afterwards.

    python -m tools.perf [--ab main] [--rounds 2]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess  # nosec B404 - fixed commands of our own, never a shell
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

ROOT: Final = Path(__file__).resolve().parents[1]
LOAD_WARN: Final = 4.0
NOT_RESULTS: Final = frozenset({"perf.json", "openapi.generated.json"})
HEADLINE: Final = re.compile(r"(^|\.)(p50|p95|p99)(_ms)?$")

Runner = Callable[[list[str], Path], int]


class PerfError(Exception):  # B13a stub
    pass


def parse_collected(code: int, out: str) -> list[str]:  # B13a stub
    raise NotImplementedError


def pytest_argv(ids: Sequence[str] | None, junit: Path | None = None) -> list[str]:
    """`ids`: these node ids only; None: every `perf` test. Never coverage."""
    selection = list(ids) if ids is not None else ["-m", "perf"]
    return [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *selection]  # addopts has -q


def present_in(root: Path, ids: Sequence[str]) -> tuple[list[str], list[str]]:
    """The ids whose file and function exist under `root`, and the others."""
    present: list[str] = []
    missing: list[str] = []
    for node in ids:
        path, _, rest = node.partition("::")
        function = rest.split("::")[-1].split("[")[0]
        source = root / path
        found = (
            source.is_file() and re.search(rf"def {re.escape(function)}\(", source.read_text()) is not None
        )
        (present if found else missing).append(node)
    return present, missing


def gather(build: Path, since: float) -> dict[str, Any]:
    """What the tests wrote into `build/` during the run, by file name."""
    results: dict[str, Any] = {}
    if not build.is_dir():
        return results
    for path in sorted(build.glob("*.json")):
        if path.name not in NOT_RESULTS and path.stat().st_mtime >= since:
            results[path.stem] = json.loads(path.read_text())
    return results


def headline(results: dict[str, Any]) -> dict[str, float]:
    flat: dict[str, float] = {}

    def walk(prefix: str, value: Any) -> None:
        if isinstance(value, dict):
            for key, sub in value.items():
                walk(f"{prefix}.{key}" if prefix else str(key), sub)
        elif isinstance(value, int | float) and not isinstance(value, bool) and HEADLINE.search(prefix):
            flat[prefix] = float(value)

    walk("", results)
    return flat


def table(runs: Sequence[dict[str, Any]]) -> str:
    columns = [f"{run['tree']} r{run['round']}" for run in runs]
    rows = [headline(run["results"]) for run in runs]
    keys = sorted({key for row in rows for key in row})
    width = max([len(key) for key in keys] + [10])
    lines = [f"{'':<{width}}  " + "  ".join(f"{c:>12}" for c in columns)]
    for key in keys:
        cells = [f"{row[key]:>12.1f}" if key in row else f"{'-':>12}" for row in rows]
        lines.append(f"{key:<{width}}  " + "  ".join(cells))
    lines.append(f"{'exit':<{width}}  " + "  ".join(f"{run['exit']:>12}" for run in runs))
    return "\n".join(lines)


@dataclass
class Tool:
    root: Path
    power: Callable[[], str]  # "ac", "battery" or "unknown"
    load: Callable[[], float]
    runner: Runner
    collect: Callable[[Path], list[str]]
    worktree: Callable[[str], AbstractContextManager[Path]]
    commit: Callable[[Path], str]

    def _one(self, tree: str, round_: int, argv: list[str], cwd: Path) -> dict[str, Any]:
        since = time.time()
        code = self.runner(argv, cwd)
        return {"tree": tree, "round": round_, "exit": code, "results": gather(cwd / "build", since)}

    def run(self, *, ab: str | None, rounds: int) -> int:
        power = self.power()
        if power == "battery":
            print("make perf: on battery, refusing (timings on battery fail on main too; plug in)")
            return 2
        load = self.load()
        loaded = load > LOAD_WARN
        if loaded:
            print(f"make perf: load {load:.1f} is above {LOAD_WARN}: the numbers are marked loaded")
        if power == "unknown":
            print("make perf: power source unknown: make sure the machine is plugged in")
        runs: list[dict[str, Any]] = []
        if ab is None:
            runs.append(self._one("working", 1, pytest_argv(None), self.root))
        else:
            ids = self.collect(self.root)
            with self.worktree(ab) as ref_root:
                present, missing = present_in(ref_root, ids)
                for node in missing:
                    print(f"make perf: not in {ab}: {node}")
                for round_ in range(1, rounds + 1):
                    if present:
                        runs.append(self._one(ab, round_, pytest_argv(present), ref_root))
                    runs.append(self._one("working", round_, pytest_argv(ids), self.root))
        record = {
            "commit": self.commit(self.root),
            "ab": ab,
            "power": power,
            "load": load,
            "loaded": loaded,
            "runs": runs,
        }
        build = self.root / "build"
        build.mkdir(parents=True, exist_ok=True)
        (build / "perf.json").write_text(json.dumps(record, indent=1) + "\n")
        print(table(runs))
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
    argv = [sys.executable, "-m", "pytest", "--collect-only", "-p", "no:cacheprovider", "-m", "perf"]
    out = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, check=False).stdout  # noqa: S603  # nosec B603
    return [line.strip() for line in out.splitlines() if "::" in line]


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
    return tool.run(ab=args.ab, rounds=max(1, args.rounds))


if __name__ == "__main__":
    sys.exit(main())

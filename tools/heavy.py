"""`make load` and `make chaos` (B12, plan D3): the load and chaos tests, outside `make verify` and
`make perf`.

- They refuse on battery (exit 2), as `make perf` does: a run on battery measures the battery (B09j), and a
  long run that sleeps the laptop leaves the Docker VM's clock behind (B09a).
- They refuse when the disk has less than `MIN_FREE_GIB` free: a full disk failed a run in B13a, and these
  runs write Postgres data (two clusters in the failover) and every process's log.
- On macOS they run under `caffeinate -i -s`, so the machine doesn't sleep in the middle.
- `make load SCENARIO=s1` runs one scenario; without it, every load test (~70 min). The tests write their own
  numbers to `build/load_*.json` / `build/chaos_*.json` (`tests/_perf.py::report`).

    python -m tools.heavy load [s1|s2|s3|s4|k]
    python -m tools.heavy chaos
"""

from __future__ import annotations

import shutil
import subprocess  # nosec B404 - fixed commands of our own, never a shell
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from tools.perf import read_power

ROOT: Final = Path(__file__).resolve().parents[1]
MIN_FREE_GIB: Final = 3.0
KINDS: Final = {"load": "tests/load", "chaos": "tests/chaos"}
SCENARIOS: Final = {
    "s1": "test_s1_one_drop_at_target",
    "s2": "test_s2_twenty_drops",
    "s3": "test_s3_signup_burst_during_a_drop",
    "s4": "test_s4_cancel_at_launch_size",
    "k": "test_k_capacity_knee",
}


@dataclass(frozen=True)
class Machine:
    power: Callable[[], str]  # "ac", "battery" or "unknown"
    free_gib: Callable[[], float]
    run: Callable[[list[str]], int]
    caffeinate: str | None  # the path of `caffeinate`, or None


def pytest_argv(kind: str, scenario: str | None) -> list[str]:
    """`-s`: the tests print their tables as they go; `-m <kind>`: only that kind, from its own folder."""
    argv = [sys.executable, "-m", "pytest", "-s", "-m", kind, KINDS[kind]]
    if scenario is not None:
        argv += ["-k", SCENARIOS[scenario]]
    return argv


def run(args: Sequence[str], machine: Machine) -> int:
    if not args or args[0] not in KINDS:
        print(f"usage: python -m tools.heavy {{{'|'.join(KINDS)}}} [scenario]")
        return 2
    kind, rest = args[0], list(args[1:])
    scenario = rest[0] if rest else None
    if kind == "chaos" and scenario is not None:
        print("make chaos runs every scenario: it takes no SCENARIO")
        return 2
    if scenario is not None and scenario not in SCENARIOS:
        print(f"unknown SCENARIO {scenario!r}: one of {', '.join(SCENARIOS)}")
        return 2
    if machine.power() == "battery":
        print(f"make {kind}: on battery, refusing (plug in: a run on battery measures the battery)")
        return 2
    free = machine.free_gib()
    if free < MIN_FREE_GIB:
        print(
            f"make {kind}: {free:.1f} GiB free, refusing below {MIN_FREE_GIB:.0f} GiB (a full disk fails it)"
        )
        return 2
    argv = pytest_argv(kind, scenario)
    if machine.caffeinate is not None:
        argv = [machine.caffeinate, "-i", "-s", *argv]
    print(f"==> {' '.join(argv)}", flush=True)
    return machine.run(argv)


def _free_gib() -> float:
    return shutil.disk_usage(ROOT).free / 2**30


def _run(argv: list[str]) -> int:
    return subprocess.run(argv, cwd=ROOT, check=False).returncode  # noqa: S603  # nosec B603


def main(argv: Sequence[str] | None = None) -> int:
    machine = Machine(read_power, _free_gib, _run, shutil.which("caffeinate"))
    return run(sys.argv[1:] if argv is None else argv, machine)


if __name__ == "__main__":
    raise SystemExit(main())

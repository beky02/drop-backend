"""B12 D3: `make load` and `make chaos` (`tools/heavy.py`): what they run, and when they refuse."""

from __future__ import annotations

import sys

import pytest

from tools.heavy import MIN_FREE_GIB, SCENARIOS, Machine, pytest_argv, run


def _machine(
    power: str = "ac", free: float = 50.0, caffeinate: str | None = None
) -> tuple[Machine, list[list[str]]]:
    ran: list[list[str]] = []

    def record(argv: list[str]) -> int:
        ran.append(argv)
        return 0

    return Machine(lambda: power, lambda: free, record, caffeinate), ran


def test_load_runs_the_load_tests_only() -> None:
    machine, ran = _machine()
    assert run(["load"], machine) == 0
    assert ran == [[sys.executable, "-m", "pytest", "-s", "-m", "load", "tests/load"]]


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_a_scenario_runs_its_own_test(scenario: str) -> None:
    machine, ran = _machine()
    assert run(["load", scenario], machine) == 0
    assert ran == [pytest_argv("load", scenario)]
    assert ran[0][-2:] == ["-k", SCENARIOS[scenario]]


def test_chaos_runs_every_chaos_test() -> None:
    machine, ran = _machine()
    assert run(["chaos"], machine) == 0
    assert ran == [[sys.executable, "-m", "pytest", "-s", "-m", "chaos", "tests/chaos"]]
    assert run(["chaos", "s1"], machine) == 2  # no scenarios for chaos
    assert len(ran) == 1


def test_caffeinate_keeps_the_mac_awake() -> None:
    machine, ran = _machine(caffeinate="/usr/bin/caffeinate")
    assert run(["chaos"], machine) == 0
    assert ran[0][:3] == ["/usr/bin/caffeinate", "-i", "-s"]


@pytest.mark.parametrize("args", [[], ["perf"], ["load", "s9"]])
def test_bad_arguments_refused(args: list[str]) -> None:
    machine, ran = _machine()
    assert run(args, machine) == 2
    assert ran == []


def test_refuses_on_battery(capsys: pytest.CaptureFixture[str]) -> None:
    machine, ran = _machine(power="battery")
    assert run(["load"], machine) == 2
    assert ran == []
    assert "battery" in capsys.readouterr().out


def test_refuses_on_a_nearly_full_disk(capsys: pytest.CaptureFixture[str]) -> None:
    machine, ran = _machine(free=MIN_FREE_GIB - 0.1)
    assert run(["chaos"], machine) == 2
    assert ran == []
    assert "GiB free" in capsys.readouterr().out


def test_unknown_power_still_runs() -> None:
    """A Linux box without power information (the target hardware) is not a laptop on battery."""
    machine, ran = _machine(power="unknown")
    assert run(["load", "k"], machine) == 0
    assert len(ran) == 1

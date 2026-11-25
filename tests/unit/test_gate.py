"""B13 criterion 3: `make verify` runs every step, even after one fails, and exits 1 if any did."""

from __future__ import annotations

from itertools import count

from tools import gate


def _steps(*names: str) -> tuple[gate.Step, ...]:
    return tuple(gate.Step(name, ("true",)) for name in names)


def _runner(codes: dict[str, int], ran: list[str]) -> gate.Runner:
    def run(step: gate.Step) -> int:
        ran.append(step.name)
        return codes.get(step.name, 0)

    return run


def test_every_step_runs_after_a_failure() -> None:
    ran: list[str] = []
    outcomes = gate.run_all(_steps("ruff", "pytest", "drift", "bandit"), _runner({"pytest": 1}, ran))
    assert ran == ["ruff", "pytest", "drift", "bandit"]
    assert [(o.name, o.code) for o in outcomes] == [("ruff", 0), ("pytest", 1), ("drift", 0), ("bandit", 0)]


def test_exit_is_1_if_any_step_failed() -> None:
    outcomes = gate.run_all(_steps("a", "b"), _runner({"b": 2}, []))
    assert gate.exit_code(outcomes) == 1
    table = gate.summary(outcomes)
    assert "b" in table and "FAILED" in table


def test_exit_is_0_when_all_pass() -> None:
    ticks = count()
    outcomes = gate.run_all(_steps("a", "b"), _runner({}, []), clock=lambda: float(next(ticks)))
    assert gate.exit_code(outcomes) == 0
    assert [o.seconds for o in outcomes] == [1.0, 1.0]


def test_verify_runs_pytest_without_perf_and_every_old_step() -> None:
    by_name = {step.name: step.argv for step in gate.STEPS}
    pytest_argv = by_name["pytest"]
    # B12 D3: nor the load and chaos tests (`make load`, `make chaos`)
    marks = ("-m", "not perf and not load and not chaos")
    assert pytest_argv[pytest_argv.index("-m") : pytest_argv.index("-m") + 2] == marks
    assert "--cov-fail-under=100" in pytest_argv
    assert set(by_name) == {
        "ruff",
        "format",
        "mypy",
        "pytest",
        "contract drift",
        "import-linter",
        "bandit",
        "pip-audit",
    }

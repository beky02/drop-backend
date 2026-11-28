"""B13 criterion 3: `make verify` runs every step, even after one fails, and exits 1 if any did."""

from __future__ import annotations

from itertools import count

from tools import gate, selection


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


# ---------------------------------------------------------------- B13b: make gate (criteria 4 and 5)
def _chosen(**fields: object) -> selection.Selection:
    return selection.Selection(**fields)  # type: ignore[arg-type]


def test_scoped_steps_in_order_once_each() -> None:
    chosen = _chosen(
        files={"tests/integration/test_b.py": ["why"], "tests/integration/test_a.py": ["why"]},
        perf_paths=["app/modules/bids/service.py"],
        perf={"tests/concurrency/test_bid_perf.py::test_x": ["why"]},
    )
    steps = gate.scoped_steps(chosen)
    assert [s.name for s in steps] == [
        "ruff",
        "format",
        "mypy",
        "import-linter",
        "contract drift",
        "golden",
        "bandit",
        "pip-audit",
        "fast tests",
        "slow tests",
        "perf",
    ]
    by_name = {s.name: s for s in steps}
    fast, slow, perf = by_name["fast tests"].argv, by_name["slow tests"].argv, by_name["perf"].argv
    assert fast[fast.index("-m") + 1] == "not slow and not perf and not load and not chaos"
    assert "--cov-fail-under=100" in fast and by_name["fast tests"].env == {"DROP_FAST_PROPERTIES": "0"}
    assert slow[slow.index("-m") + 1] == "slow and not perf and not load and not chaos"
    assert not any(arg.startswith("--cov") for arg in slow)
    assert slow[-2:] == ("tests/integration/test_a.py", "tests/integration/test_b.py")
    assert "--junitxml=build/gate-junit.xml" in slow  # never verify's junit file
    assert perf[perf.index("--ab") + 1] == "main"
    assert perf[perf.index("--select") + 1 :] == ("tests/concurrency/test_bid_perf.py::test_x",)
    assert by_name["golden"].argv == ("make", "golden")


def test_a_fallback_runs_every_slow_test() -> None:
    steps = gate.scoped_steps(_chosen(full=["uv.lock: shared ground"], files={"tests/x.py": ["why"]}))
    (slow,) = [s for s in steps if s.name == "slow tests"]
    assert not slow.skip and not any(
        arg.startswith("tests/") for arg in slow.argv
    )  # no file list: every slow test


def test_skipped_steps_are_ok_and_say_why() -> None:
    steps = gate.scoped_steps(_chosen())
    ran: list[str] = []
    outcomes = gate.run_all(steps, _runner({}, ran))
    assert "slow tests" not in ran and "perf" not in ran
    notes = {o.name: o.note for o in outcomes if o.note}
    assert notes == {
        "slow tests": "skipped: no slow test reaches the diff",
        "perf": "skipped: no perf path changed",
    }
    assert gate.exit_code(outcomes) == 0
    assert "skipped: no perf path changed" in gate.summary(outcomes, "make gate")


def test_a_perf_path_with_no_perf_id_is_red() -> None:
    """concurrency-clock re-read: never green without the perf a perf path requires."""
    steps = gate.scoped_steps(_chosen(perf_paths=["app/modules/live/hub.py"]))
    (perf,) = [s for s in steps if s.name == "perf"]
    assert (perf.skip, perf.refuse) == ("", "no perf test collected for app/modules/live/hub.py")


def test_a_replayed_range_refuses_perf() -> None:
    """concurrency-clock NIT 11: `DIFF=A..B` picks from the range, perf would time the working tree."""
    chosen = _chosen(perf_paths=["app/modules/bids/service.py"], perf={"tests/x.py::test_p": ["why"]})
    (perf,) = [s for s in gate.scoped_steps(chosen, replay=True) if s.name == "perf"]
    assert perf.refuse == "required (1 tests), not run for a replayed range (DIFF)"


def test_perf_waits_for_the_load_after_the_slow_tests() -> None:
    chosen = _chosen(perf_paths=["app/modules/bids/service.py"], perf={"tests/x.py::test_p": ["why"]})
    (perf,) = [s for s in gate.scoped_steps(chosen) if s.name == "perf"]
    assert perf.argv[perf.argv.index("--settle") + 1] == "180"


def test_perf_required_but_not_run_is_red() -> None:
    chosen = _chosen(perf_paths=["app/entrypoints/api.py"], perf={"tests/x.py::test_p": ["why"]})
    ran: list[str] = []
    outcomes = gate.run_all(gate.scoped_steps(chosen, no_perf=True), _runner({}, ran))
    assert "perf" not in ran
    (perf,) = [o for o in outcomes if o.name == "perf"]
    assert (perf.code, perf.note) == (1, "NOT RUN: required (1 tests), not run (PERF=0)")
    assert gate.exit_code(outcomes) == 1


def test_scoped_gate_runs_every_step_after_a_failure() -> None:
    chosen = _chosen(files={"tests/x.py": ["why"]}, perf_paths=["a.py"], perf={"tests/x.py::test_p": ["w"]})
    steps = gate.scoped_steps(chosen)
    ran: list[str] = []
    outcomes = gate.run_all(steps, _runner({"mypy": 1, "slow tests": 1}, ran))
    assert ran == [s.name for s in steps]
    assert gate.exit_code(outcomes) == 1
    assert "failed: mypy, slow tests" in gate.summary(outcomes, "make gate")

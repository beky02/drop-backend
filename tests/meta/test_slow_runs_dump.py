"""B13g: every pytest run the gates start carries pytest's own stack dump (`-o faulthandler_timeout=600`), and
the slow runs name each test as it starts and keep their whole output in a file under `build/`, unfiltered.

B23d's slow run hung over an hour at ~5 % CPU; the dump SIGABRT gave was lost to a `grep` pipe, and `-q` named
no test, so the hang named none. Fast: these read argv lists and the Makefile, and run one tiny child process.
"""

from __future__ import annotations

import io
import re
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from tools import gate, heavy, perf, selection
from tools.runlog import FAULTHANDLER, FAULTHANDLER_SECONDS, NAMED, tee

ROOT = Path(__file__).resolve().parents[2]
FLAG = f"faulthandler_timeout={FAULTHANDLER_SECONDS}"
# D1: B12's load and chaos scenarios run past 10 min by design (`make load` ~70 min): a dump there is noise
TOOLS_THAT_RUN_PYTEST = {"gate.py", "perf.py", "heavy.py", "selection.py"}  # selection: --collect-only


def _has_flag(argv: Sequence[str]) -> bool:
    return any(argv[i] == "-o" and argv[i + 1] == FLAG for i in range(len(argv) - 1))


def _pytest_steps() -> dict[str, gate.Step]:
    files = selection.Selection(files={"tests/x.py": ["why"]})
    full = selection.Selection(full=["uv.lock: shared ground"])
    steps = [*gate.STEPS, *gate.scoped_steps(files), *gate.scoped_steps(full)]
    found: dict[str, gate.Step] = {}
    for step in steps:
        if "pytest" in step.argv:
            found.setdefault(step.name, step)
            assert _has_flag(step.argv), step.name  # both selections, not only the first seen
    return found


def test_the_flag_is_ten_minutes() -> None:
    assert FAULTHANDLER == ("-o", "faulthandler_timeout=600")
    assert NAMED == ("--verbosity=1",)


def test_every_gate_and_verify_pytest_step_has_the_flag() -> None:
    steps = _pytest_steps()
    assert set(steps) == {"pytest", "fast tests", "slow tests"}
    for name, step in steps.items():
        assert _has_flag(step.argv), name


def test_the_slow_runs_name_each_test_and_keep_their_output() -> None:
    steps = _pytest_steps()
    assert {name: s.log for name, s in steps.items()} == {
        "pytest": "build/verify-pytest.log",
        "fast tests": "",
        "slow tests": "build/gate-slow.log",
    }
    for name in ("pytest", "slow tests"):
        assert "--verbosity=1" in steps[name].argv, name


def test_the_check_fails_without_the_flag() -> None:
    """Criterion 6: the negative case: the same argv with the pair removed is caught."""
    argv = list(_pytest_steps()["slow tests"].argv)
    at = argv.index(FLAG)
    assert _has_flag(argv)
    assert not _has_flag(argv[: at - 1] + argv[at + 1 :])
    assert not _has_flag([*argv[: at - 1], "-o", "faulthandler_timeout=60", *argv[at + 1 :]])


def test_perf_pytest_has_the_flag() -> None:
    assert _has_flag(perf.pytest_argv(["tests/x.py::t"], Path("build/j.xml")))


def test_load_and_chaos_have_no_dump() -> None:
    """D1: left out on purpose; if they gain it, choose a longer timeout and update this test."""
    for kind in heavy.KINDS:
        assert not _has_flag(heavy.pytest_argv(kind, None)), kind


def _makefile_pytest_recipes() -> dict[str, str]:
    """target -> its recipe line that runs pytest (`\\` continuations joined, comments dropped)."""
    text = (ROOT / "Makefile").read_text().replace("\\\n", " ")
    found: dict[str, str] = {}
    target = ""
    for line in text.splitlines():
        if m := re.match(r"^([A-Za-z0-9_.-]+):", line):
            target = m.group(1)
        elif line.startswith("\t") and re.search(r"\bpytest\b", line.split("#")[0]):
            found[target] = line.split("#")[0]
    return found


def test_every_makefile_pytest_call_has_the_flag() -> None:
    recipes = _makefile_pytest_recipes()
    assert {"check", "smoke-reconcile"} <= set(recipes)  # the parser still sees them
    for target, line in recipes.items():
        assert f"-o {FLAG}" in line, target


def test_no_other_tool_runs_pytest() -> None:
    """A new tool that runs pytest must be held here too."""
    found = {p.name for p in (ROOT / "tools").glob("*.py") if '"pytest"' in p.read_text()}
    assert found == TOOLS_THAT_RUN_PYTEST


def test_tee_keeps_everything_in_order(tmp_path: Path) -> None:
    """Criterion 4: both streams, in order, to the file and the terminal; the child's exit code."""
    log = tmp_path / "build" / "x.log"
    out = io.BytesIO()
    script = "import sys; print('one'); print('two', file=sys.stderr); sys.exit(3)"
    code = tee([sys.executable, "-c", script], log, out=out)
    assert code == 3
    assert out.getvalue() == b"one\ntwo\n"
    lines = log.read_text().splitlines()
    assert lines[0].startswith("==> ") and lines[0].endswith(script)
    assert lines[1:] == ["one", "two", "==> exit 3"]


def test_run_step_tees_a_step_with_a_log(tmp_path: Path) -> None:
    log = tmp_path / "s.log"
    step = gate.Step("x", (sys.executable, "-c", "print('seen')"), log=str(log))
    assert gate.run_step(step) == 0
    assert "seen" in log.read_text()


class _InterruptOnce(io.BytesIO):
    """The terminal copy raises KeyboardInterrupt on its first write, as Ctrl-C would mid-run."""

    def __init__(self) -> None:
        super().__init__()
        self.fired = False

    def write(self, data: bytes) -> int:  # type: ignore[override]
        if not self.fired:
            self.fired = True
            raise KeyboardInterrupt
        return super().write(data)


def test_ctrl_c_keeps_what_the_child_prints_after_it(tmp_path: Path) -> None:
    """Review MAJOR: after Ctrl-C the child's last words (pytest's interrupt traceback) still reach the log,
    the child is reaped, the log says so, and the interrupt goes on up."""
    log = tmp_path / "x.log"
    script = "import time; print('first', flush=True); time.sleep(0.3); print('last words')"
    with pytest.raises(KeyboardInterrupt):
        tee([sys.executable, "-c", script], log, out=_InterruptOnce())
    text = log.read_text()
    assert "first\n" in text and "last words\n" in text
    assert text.endswith("==> interrupted, exit 0\n")


class _Gone(io.BytesIO):
    def write(self, data: bytes) -> int:  # type: ignore[override]
        raise BrokenPipeError


def test_a_reader_that_goes_away_stops_only_the_terminal_copy(tmp_path: Path) -> None:
    log = tmp_path / "x.log"
    code = tee([sys.executable, "-c", "print('a'); print('b'); raise SystemExit(2)"], log, out=_Gone())
    assert code == 2
    assert log.read_text().splitlines()[1:] == ["a", "b", "==> exit 2"]


def test_large_output_on_both_streams_is_kept_whole(tmp_path: Path) -> None:
    log = tmp_path / "x.log"
    out = io.BytesIO()
    script = "import sys\nfor i in range(3000):\n print('o' * 40, i)\n print('e' * 40, i, file=sys.stderr)"
    assert tee([sys.executable, "-c", script], log, out=out) == 0
    lines = out.getvalue().decode().splitlines()
    assert len(lines) == 6000 and len(out.getvalue()) > 2 * 65536
    assert lines[-2:] == ["o" * 40 + " 2999", "e" * 40 + " 2999"]  # in the order written (unbuffered)
    assert log.read_text().endswith(out.getvalue().decode() + "==> exit 0\n")  # the header aside, the same


def test_the_previous_log_is_kept(tmp_path: Path) -> None:
    log = tmp_path / "x.log"
    for word in ("one", "two"):
        tee([sys.executable, "-c", f"print('{word}')"], log, out=io.BytesIO())
    assert "two" in log.read_text() and "one" in (tmp_path / "x.log.1").read_text()

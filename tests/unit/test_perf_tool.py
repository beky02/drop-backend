"""B13 criterion 4: `make perf` refuses on battery, marks a loaded machine, never runs coverage, merges what
the tests wrote into `build/perf.json`, and `AB=<ref>` alternates the ref and the working tree."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from tools import perf

ID_KEPT = "tests/concurrency/test_x.py::test_kept"
ID_NEW = "tests/concurrency/test_y.py::test_new"


class Runs:
    """A fake pytest: records (argv, cwd) and writes a result file into that tree's `build/`."""

    def __init__(self, code: int = 0) -> None:
        self.calls: list[tuple[list[str], Path]] = []
        self.code = code

    def __call__(self, argv: list[str], cwd: Path) -> int:
        self.calls.append((argv, cwd))
        (cwd / "build").mkdir(parents=True, exist_ok=True)
        (cwd / "build" / "bid_perf.json").write_text(json.dumps({"tx_ms": {"p95": 4.0 + len(self.calls)}}))
        return self.code


def _never(argv: list[str], cwd: Path) -> int:
    raise AssertionError("ran on battery")


def _tool(tmp_path: Path, runner: perf.Runner, *, power: str = "ac", load: float = 1.0) -> perf.Tool:
    @contextmanager
    def worktree(ref: str) -> Iterator[Path]:
        ref_root = tmp_path / "ref"
        (ref_root / "tests" / "concurrency").mkdir(parents=True, exist_ok=True)
        (ref_root / "tests" / "concurrency" / "test_x.py").write_text("async def test_kept() -> None: ...\n")
        yield ref_root

    return perf.Tool(
        root=tmp_path / "tree",
        power=lambda: power,
        load=lambda: load,
        runner=runner,
        collect=lambda cwd: [ID_KEPT, ID_NEW],
        worktree=worktree,
        commit=lambda cwd: "abc123",
    )


def test_refuses_on_battery(tmp_path: Path) -> None:
    assert _tool(tmp_path, _never, power="battery").run(ab=None, rounds=1) == 2


def test_marks_results_above_load_4(tmp_path: Path) -> None:
    runs = Runs()
    assert _tool(tmp_path, runs, load=5.0).run(ab=None, rounds=1) == 0
    written = json.loads((tmp_path / "tree" / "build" / "perf.json").read_text())
    assert written["loaded"] is True and written["load"] == 5.0 and written["power"] == "ac"


def test_never_passes_cov(tmp_path: Path) -> None:
    runs = Runs()
    _tool(tmp_path, runs).run(ab="main", rounds=2)
    assert runs.calls
    for argv, _ in runs.calls:
        assert not any(arg.startswith("--cov") for arg in argv), argv


def test_merges_build_json(tmp_path: Path) -> None:
    runs = Runs()
    stale = tmp_path / "tree" / "build"
    stale.mkdir(parents=True)
    (stale / "old.json").write_text("{}")
    (stale / "openapi.generated.json").write_text("{}")
    assert _tool(tmp_path, runs).run(ab=None, rounds=1) == 0
    written = json.loads((stale / "perf.json").read_text())
    assert written["commit"] == "abc123"
    assert written["runs"][0]["results"] == {"bid_perf": {"tx_ms": {"p95": 5.0}}}


def test_ab_alternates_ref_and_tree(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    runs = Runs()
    assert _tool(tmp_path, runs).run(ab="main", rounds=2) == 0
    order = [cwd.name for _, cwd in runs.calls]
    assert order == ["ref", "tree", "ref", "tree"]
    shown = capsys.readouterr().out
    assert "tx_ms.p95" in shown and "main" in shown


def test_ab_skips_ids_missing_in_ref(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    runs = Runs()
    _tool(tmp_path, runs).run(ab="main", rounds=1)
    (ref_argv, _), (tree_argv, _) = runs.calls
    assert ID_KEPT in ref_argv and ID_NEW not in ref_argv
    assert ID_KEPT in tree_argv and ID_NEW in tree_argv
    assert "not in main" in capsys.readouterr().out


def test_a_failed_run_fails_the_tool(tmp_path: Path) -> None:
    assert _tool(tmp_path, Runs(code=1)).run(ab=None, rounds=1) == 1

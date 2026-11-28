"""B13 criterion 4, B13a criterion 4: `make perf` refuses on battery, marks a loaded run, never runs coverage,
merges what the tests wrote into `build/perf.json`, and `AB=<ref>` runs the same tests in both trees in ABBA
order, the tree-only ones apart, with a number and an outcome for every test."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from xml.sax.saxutils import quoteattr

import pytest

from tools import perf

ID_KEPT = "tests/concurrency/test_x.py::test_kept"
ID_NEW = "tests/concurrency/test_y.py::test_new"
ID_TIGHT = "tests/concurrency/test_x.py::test_old_tight[1-2]"


def _ids(argv: list[str]) -> list[str]:
    return [arg for arg in argv if "::" in arg]


def _junit(path: Path, ids: list[str], failed: frozenset[str] = frozenset()) -> None:
    cases = []
    for node in ids:
        name = node.split("::")[-1]
        inner = '<failure message="boom"/>' if name in failed else ""
        cases.append(f'<testcase classname="tests.x" name={quoteattr(name)} time="1.0">{inner}</testcase>')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'<testsuites><testsuite name="pytest">{"".join(cases)}</testsuite></testsuites>')


class Runs:
    """A fake pytest: records (argv, cwd), writes the junit file it was given and a result file that names the
    first test it ran (as `tests/_perf.py::report` does)."""

    def __init__(self, code: int = 0, failed: frozenset[str] = frozenset(), tag_all: bool = False) -> None:
        self.calls: list[tuple[list[str], Path]] = []
        self.code = code
        self.failed = failed
        self.tag_all = tag_all

    def __call__(self, argv: list[str], cwd: Path) -> int:
        self.calls.append((argv, cwd))
        ids = _ids(argv)
        junit = next(arg.split("=", 1)[1] for arg in argv if arg.startswith("--junitxml="))
        _junit(Path(junit), ids, self.failed)
        tagged = ids if self.tag_all else ids[:1]
        (cwd / "build").mkdir(parents=True, exist_ok=True)
        (cwd / "build" / "bid_perf.json").write_text(
            json.dumps({"tx_ms": {"p95": 4.0 + len(self.calls)}, "_tests": [f"{t} (call)" for t in tagged]})
        )
        return self.code


def _never(argv: list[str], cwd: Path) -> int:
    raise AssertionError("ran on battery")


def _tool(
    tmp_path: Path,
    runner: perf.Runner,
    *,
    power: str = "ac",
    loads: list[float] | None = None,
    ids: list[str] | None = None,
    ref_source: str = "async def test_kept() -> None: ...\nasync def test_old() -> None: ...\n",
    ref_collects: list[str] | None = None,
) -> perf.Tool:
    @contextmanager
    def worktree(ref: str) -> Iterator[Path]:
        ref_root = tmp_path / "ref"
        (ref_root / "tests" / "concurrency").mkdir(parents=True, exist_ok=True)
        (ref_root / "tests" / "concurrency" / "test_x.py").write_text(ref_source)
        yield ref_root

    samples = iter(loads or [])

    def collect(cwd: Path) -> list[str]:
        if cwd.name == "ref":
            if ref_collects is None:  # a ref older than B13: no `perf` marker
                raise perf.PerfError("no perf tests were collected")
            return list(ref_collects)
        return list(ids if ids is not None else [ID_KEPT, ID_NEW])

    return perf.Tool(
        root=tmp_path / "tree",
        power=lambda: power,
        load=lambda: next(samples, 1.0),
        runner=runner,
        collect=collect,
        worktree=worktree,
        commit=lambda cwd: "abc123",
    )


def _record(tmp_path: Path) -> dict[str, object]:
    return json.loads((tmp_path / "tree" / "build" / "perf.json").read_text())  # type: ignore[no-any-return]


def test_refuses_on_battery(tmp_path: Path) -> None:
    assert _tool(tmp_path, _never, power="battery").run(ab=None, rounds=1) == 2


def test_marks_results_above_load_4(tmp_path: Path) -> None:
    runs = Runs()
    assert _tool(tmp_path, runs, loads=[5.0]).run(ab=None, rounds=1) == 0
    written = _record(tmp_path)
    assert written["loaded"] is True and written["load"] == 5.0 and written["power"] == "ac"


def test_load_is_sampled_per_run(tmp_path: Path) -> None:
    """L3: before and after each run; a run is loaded on its own maximum."""
    runs = Runs()
    # the start, then (before, after) per run: ref r1, tree r1, tree-only
    assert _tool(tmp_path, runs, loads=[1.0, 1.0, 1.5, 2.0, 6.0, 1.0, 1.0]).run(ab="main", rounds=1) == 0
    runs_ = _record(tmp_path)["runs"]
    by_arm = [(r["tree"], r["load_before"], r["load_after"], r["loaded"]) for r in runs_]  # type: ignore[attr-defined]
    assert by_arm == [
        ("main", 1.0, 1.5, False),
        ("working", 2.0, 6.0, True),
        ("working-only", 1.0, 1.0, False),
    ]
    assert _record(tmp_path)["loaded"] is True


def test_never_passes_cov(tmp_path: Path) -> None:
    runs = Runs()
    _tool(tmp_path, runs).run(ab="main", rounds=2)
    assert runs.calls
    for argv, _ in runs.calls:
        assert not any(arg.startswith("--cov") for arg in argv), argv
        assert argv[argv.index("no:cov") - 1] == "-p", argv  # L4: the plugin is off, not just unused


def test_merges_build_json(tmp_path: Path) -> None:
    runs = Runs()
    stale = tmp_path / "tree" / "build"
    stale.mkdir(parents=True)
    (stale / "old.json").write_text("{}")
    (stale / "openapi.generated.json").write_text("{}")
    assert _tool(tmp_path, runs).run(ab=None, rounds=1) == 0
    written = _record(tmp_path)
    assert written["commit"] == "abc123"
    assert written["runs"][0]["results"]["bid_perf"]["tx_ms"] == {"p95": 5.0}  # type: ignore[index]
    assert "old" not in written["runs"][0]["results"]  # type: ignore[index]


def test_ab_order_is_abba(tmp_path: Path) -> None:
    runs = Runs()
    assert _tool(tmp_path, runs).run(ab="main", rounds=3) == 0
    order = [cwd.name for _, cwd in runs.calls]
    assert order == ["ref", "tree", "tree", "ref", "ref", "tree", "tree"]  # the last: the tree-only ids


def test_both_arms_run_the_same_ids(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    runs = Runs()
    _tool(tmp_path, runs).run(ab="main", rounds=2)
    compared = [_ids(argv) for argv, _ in runs.calls[:4]]
    assert compared == [[ID_KEPT]] * 4
    shown = capsys.readouterr().out
    assert "tx_ms.p95" in shown and "main" in shown and "not in main" in shown


def test_tree_only_ids_run_apart_after_the_ab(tmp_path: Path) -> None:
    runs = Runs()
    _tool(tmp_path, runs).run(ab="main", rounds=2)
    argv, cwd = runs.calls[-1]
    assert (cwd.name, _ids(argv)) == ("tree", [ID_NEW])
    assert [r["tree"] for r in _record(tmp_path)["runs"]][-1] == "working-only"  # type: ignore[attr-defined]


def test_tight_ids_map_to_old_names_on_an_older_ref(tmp_path: Path) -> None:
    runs = Runs()
    _tool(tmp_path, runs, ids=[ID_TIGHT]).run(ab="old", rounds=1)
    (ref_argv, ref_cwd), (tree_argv, _) = runs.calls
    assert ref_cwd.name == "ref"
    assert _ids(ref_argv) == ["tests/concurrency/test_x.py::test_old[1-2]"]
    assert _ids(tree_argv) == [ID_TIGHT]


def test_the_tight_name_wins_where_the_ref_has_it(tmp_path: Path) -> None:
    runs = Runs()
    source = "async def test_old() -> None: ...\nasync def test_old_tight() -> None: ...\n"
    _tool(tmp_path, runs, ids=[ID_TIGHT], ref_source=source).run(ab="main", rounds=1)
    assert _ids(runs.calls[0][0]) == [ID_TIGHT]


def test_headline_has_max_and_bid_ms() -> None:
    shown = perf.headline(
        {
            "bid_perf": {"tx_ms": {"p95": 2.0, "max": 3.0, "count": 9}, "criterion_p95_ms": 5.0},
            "b09d_flood": {"replay": {"bid_ms": 31.6, "flood": {"200": 1050}}},
            "wallet_wait": {"chain": {"max_ms": 12.0, "busy_tries": 60}},
        }
    )
    assert set(shown) == {
        "bid_perf.tx_ms.p95",
        "bid_perf.tx_ms.max",
        "b09d_flood.replay.bid_ms",
        "wallet_wait.chain.max_ms",
    }


def test_tests_without_numbers_are_named(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    runs = Runs()  # tags only the first id it ran
    _tool(tmp_path, runs, ids=[ID_KEPT, "tests/concurrency/test_x.py::test_old"]).run(ab=None, rounds=1)
    out = capsys.readouterr().out
    assert "no numbers: test_old" in out
    assert "no numbers: test_kept" not in out


def test_every_test_with_numbers_names_none(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _tool(tmp_path, Runs(tag_all=True)).run(ab=None, rounds=1)
    assert "no numbers" not in capsys.readouterr().out


def test_outcome_per_test_from_junit(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    runs = Runs(code=1, failed=frozenset({"test_new"}))
    assert _tool(tmp_path, runs).run(ab=None, rounds=1) == 1
    run = _record(tmp_path)["runs"][0]  # type: ignore[index]
    assert run["outcomes"] == {"test_kept": "ok", "test_new": "FAILED"}
    out = capsys.readouterr().out
    assert "test_new" in out and "FAILED" in out


def test_a_failed_run_fails_the_tool(tmp_path: Path) -> None:
    assert _tool(tmp_path, Runs(code=1)).run(ab=None, rounds=1) == 1


# ---------------------------------------------------------------- L1: collection
def test_collect_fails_on_a_pytest_error() -> None:
    with pytest.raises(perf.PerfError, match="exit 2"):
        perf.parse_collected(2, "tests/x.py::test_a\nERROR collecting tests/y.py\n")


def test_collect_fails_when_it_finds_nothing() -> None:
    with pytest.raises(perf.PerfError, match="no perf tests"):
        perf.parse_collected(5, "no tests ran\n")


def test_collect_reads_the_node_ids() -> None:
    out = "tests/x.py::test_a\ntests/x.py::test_b[1-2]\n\n2 tests collected in 0.1s\n"
    assert perf.parse_collected(0, out) == ["tests/x.py::test_a", "tests/x.py::test_b[1-2]"]


def test_an_empty_selection_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="would run every test"):
        perf.pytest_argv([], tmp_path / "junit.xml")


def test_every_run_dumps_its_stacks_past_ten_minutes(tmp_path: Path) -> None:
    """B13g: a hung perf test prints every thread's stack (pytest's own faulthandler); the ids stay last."""
    argv = perf.pytest_argv(["tests/x.py::test_a"], tmp_path / "junit.xml")
    assert argv[argv.index("faulthandler_timeout=600") - 1] == "-o"
    assert argv[-1] == "tests/x.py::test_a"


def test_the_refs_own_ids_decide_when_it_has_the_marker(tmp_path: Path) -> None:
    """Review L-h: a ref with `perf` is asked what it would run, so a parametrized id it lacks (here `[1]`,
    where it has `[2]`) runs with the tree-only ids instead of failing the ref's whole run."""
    runs = Runs()
    ids = [f"{ID_KEPT}[1]", ID_NEW]
    _tool(tmp_path, runs, ids=ids, ref_collects=[f"{ID_KEPT}[2]"]).run(ab="main", rounds=2)
    assert [(cwd.name, _ids(argv)) for argv, cwd in runs.calls] == [("tree", ids)]


def test_the_ref_collected_maps_tight_ids_too(tmp_path: Path) -> None:
    runs = Runs()
    _tool(tmp_path, runs, ids=[ID_TIGHT], ref_collects=["tests/concurrency/test_x.py::test_old[1-2]"]).run(
        ab="main", rounds=2
    )
    assert _ids(runs.calls[0][0]) == ["tests/concurrency/test_x.py::test_old[1-2]"]


def test_an_untagged_file_in_the_tree_is_not_gathered(tmp_path: Path) -> None:
    """Review L-h: a JSON a concurrent `make verify` writes during the run isn't the perf run's."""

    class AlongsideVerify(Runs):
        def __call__(self, argv: list[str], cwd: Path) -> int:
            code = super().__call__(argv, cwd)
            (cwd / "build" / "bid_race.json").write_text(json.dumps({"rounds": ["closed_at_T"]}))
            return code

    _tool(tmp_path, AlongsideVerify()).run(ab=None, rounds=1)
    assert set(_record(tmp_path)["runs"][0]["results"]) == {"bid_perf"}  # type: ignore[index]


def test_an_odd_number_of_rounds_is_named(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _tool(tmp_path, Runs()).run(ab="main", rounds=1)
    assert "ABBA needs an even number" in capsys.readouterr().out


# ---------------------------------------------------------------- B13b criterion 4: --select
ID_OTHER = "tests/concurrency/test_x.py::test_other"


def test_select_runs_the_same_ids_on_both_sides(tmp_path: Path) -> None:
    """`make gate` passes the perf tests a change reaches; the ref and the tree run those and nothing else."""
    runs = Runs()
    tool = _tool(
        tmp_path,
        runs,
        ids=[ID_KEPT, ID_OTHER, ID_NEW],
        ref_collects=[ID_KEPT, ID_OTHER],
    )
    assert tool.run(ab="main", rounds=2, select=[ID_KEPT]) == 0
    assert [(cwd.name, _ids(argv)) for argv, cwd in runs.calls] == [
        ("ref", [ID_KEPT]),
        ("tree", [ID_KEPT]),
        ("tree", [ID_KEPT]),
        ("ref", [ID_KEPT]),
    ]
    assert _record(tmp_path)["select"] == [ID_KEPT]


def test_select_takes_a_file_for_its_perf_tests(tmp_path: Path) -> None:
    runs = Runs()
    tool = _tool(tmp_path, runs, ids=[ID_KEPT, ID_OTHER, ID_NEW])
    assert tool.run(ab=None, rounds=1, select=["tests/concurrency/test_x.py"]) == 0
    assert [_ids(argv) for argv, _ in runs.calls] == [[ID_KEPT, ID_OTHER]]


def test_select_matching_nothing_refuses(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A typo must not shrink the run without a word, nor (empty) run the whole suite."""
    tool = _tool(tmp_path, _never, ids=[ID_KEPT, ID_NEW])
    assert tool.run(ab="main", rounds=2, select=[ID_KEPT, "tests/concurrency/test_x.py::test_gone"]) == 2
    assert "names no perf test: tests/concurrency/test_x.py::test_gone" in capsys.readouterr().out
    assert perf.selected([ID_KEPT, ID_NEW], [ID_NEW]) == [ID_NEW]


def test_settle_waits_for_the_load_then_runs(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """B13b: right after the gate's slow tests the load is still up; perf waits, bounded, before timing."""
    slept: list[float] = []
    runs = Runs()
    tool = _tool(tmp_path, runs, loads=[6.0, 5.0, 3.0, 1.0, 1.0])
    tool.sleep = slept.append
    assert tool.run(ab=None, rounds=1, settle=60) == 0
    assert slept == [5.0, 5.0]
    assert "waited 10 s for the load to settle: 3.0" in capsys.readouterr().out
    assert _record(tmp_path)["load"] == 3.0


def test_settle_gives_up_after_its_bound(tmp_path: Path) -> None:
    slept: list[float] = []
    tool = _tool(tmp_path, Runs(), loads=[9.0] * 10)
    tool.sleep = slept.append
    assert tool.run(ab=None, rounds=1, settle=10) == 0
    assert slept == [5.0, 5.0]
    assert _record(tmp_path)["loaded"] is True

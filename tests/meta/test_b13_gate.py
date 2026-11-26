"""B13, B13a: `make verify` holds no timing test it hasn't written down, and no threshold moved when the
timing tests moved to `make perf`.

- **Moved** tests carry the `perf` marker; D1's coarse versions don't. `make check` doesn't run `perf` either.
- **Timing outside `perf`** (B13a M1): `tools/timing_scan.py` finds every clock read and every deadline in
  `tests/` (aliases, `_ns`, `loop.time()`, `datetime.now()`, `wait_for`, `timeout=`, SQL intervals, …). Each
  one outside `perf` is in `tests/meta/timed_in_verify.py` with its kind; a bound, guard or race also with its
  bound and the worst seen under a loaded `make verify`, at least 4× apart. The callers of a helper that
  measures are timed too, and a perf-only helper is reached from `perf` tests only. `tests/smoke/` is left out
  because `make verify` never runs it (it needs `DROP_SMOKE=1`). A new timed test fails here until someone
  decides.
- **Thresholds** are pinned: B13's at their values before B13 (4314c1d), the coarse ones at B13's (e5bb207).
"""

from __future__ import annotations

import ast
import fnmatch
import functools
import importlib
from pathlib import Path
from typing import Any

import pytest

from tests.meta.timed_in_verify import TIMED
from tools import timing_scan

ROOT = Path(__file__).resolve().parents[2]
SMOKE = "tests/smoke/"

MOVED = [  # (module, function) that `make perf` runs and `make verify` doesn't
    ("tests.concurrency.test_bid_perf", "test_bid_tx_p95_under_5ms_at_200_per_s"),
    ("tests.concurrency.test_bid_perf", "test_bid_http_p95_reported"),
    ("tests.concurrency.test_gateway_fanout_load", "test_5000_sockets_50_bids_per_s_p95_under_1s"),
    ("tests.concurrency.test_engine_close_latency", "test_close_latency_p95_under_1s_over_100_drops"),
    ("tests.concurrency.test_engine_close_latency", "test_close_latency_burst_reported"),
    ("tests.integration.test_b09b_reconcile", "test_3000_due_asked_in_one_run_with_stale_stats"),
    ("tests.integration.test_b09b_reconcile", "test_claim_cost_with_a_large_backlog"),
    ("tests.concurrency.test_b09d_flood", "test_honest_bid_accepted_under_a_replay_flood"),
    ("tests.concurrency.test_b09d_flood", "test_honest_bid_accepted_under_a_forged_flood"),
    ("tests.concurrency.test_bid_wallet_wait", "test_wallet_chain_never_holds_the_drop_tight"),
    (
        "tests.concurrency.test_bid_wallet_wait",
        "test_colluding_busy_wallets_never_make_an_honest_bid_too_late",
    ),
    (
        "tests.concurrency.test_bid_wallet_wait",
        "test_busy_wallet_is_503_records_nothing_and_the_key_works_after_tight",
    ),
    ("tests.concurrency.test_join_wallet_wait", "test_join_wallet_wait_is_a_true_50_ms_under_a_chain_tight"),
    ("tests.integration.test_wallet_wait", "test_a_held_wallet_is_busy_within_the_bound_tight"),
    # B13a M2: no deadline gives it 4x and still tells the designs apart
    ("tests.concurrency.test_bid_wallet_wait", "test_final_second_bid_is_not_decided_by_anothers_wallet"),
]
COARSE = [  # D1 = A: `make verify` keeps these, with bounds that still tell B09c's design from the one before
    ("tests.concurrency.test_bid_wallet_wait", "test_wallet_chain_never_holds_the_drop"),
    (
        "tests.concurrency.test_bid_wallet_wait",
        "test_busy_wallet_is_503_records_nothing_and_the_key_works_after",
    ),
    ("tests.concurrency.test_join_wallet_wait", "test_join_wallet_wait_is_a_true_50_ms_under_a_chain"),
    ("tests.integration.test_wallet_wait", "test_a_held_wallet_is_busy_within_the_bound"),
]

PINNED: list[Any] = [  # (module, constant, value)
    # B13: at 4314c1d
    ("tests.concurrency.test_bid_perf", "CRITERION_P95_MS", 5.0),
    ("tests.concurrency.test_bid_perf", "HOLD_P95_GUARD_MS", 15.0),
    ("tests.concurrency.test_bid_perf", "HTTP_P95_GUARD_MS", 150.0),
    ("tests.concurrency.test_gateway_fanout_load", "CRITERION_P95_MS", 1000.0),
    ("tests.concurrency.test_engine_close_latency", "CRITERION_P95_MS", 1000),
    ("tests.concurrency.test_engine_close_latency", "BURST_GUARD_MS", 3000),
    ("tests._wallet_wait", "DROP_WAIT_GUARD_MS", 25.0),
    ("tests.concurrency.test_join_wallet_wait", "JOIN_GUARD_MS", 75.0),
    ("tests.integration.test_wallet_wait", "TIGHT_BOUNDS_MS", ((0, 0.0, 25.0), (50, 45.0, 75.0))),
    ("tests.integration.test_b09b_reconcile", "QUEUE_BUILD_GUARD_MS", 3000),
    ("tests.integration.test_b09b_reconcile", "CLAIM_GUARD_MS", 50),
    # B13a L6: B13's coarse bounds, at e5bb207
    ("tests.concurrency.test_bid_wallet_wait", "COARSE_DROP_WAIT_MS", 150.0),
    (
        "tests.concurrency.test_join_wallet_wait",
        "COARSE_JOIN_WAIT_MS",
        500.0,
    ),  # B13a: was 300 (MIN_MISSES decides)
    ("tests.integration.test_wallet_wait", "COARSE_BOUNDS_MS", ((0, 0.0, 150.0), (50, 45.0, 300.0))),
    ("tests._wallet_wait", "TRIALS", 20),
    ("tests._wallet_wait", "CHAIN_WRITERS", 6),
    # B13a H1, M5: new
    ("tests.concurrency.test_join_wallet_wait", "MIN_MISSES", 10),
    ("tests.concurrency.test_bid_wallet_wait", "MIN_BUSY_TRIES", 20),
    ("tests.concurrency._flood_client", "MIN_ANSWERS", 100),
]


def _marks(module: str, name: str) -> set[str]:
    mod = importlib.import_module(module)
    found = getattr(mod, "pytestmark", [])
    found = found if isinstance(found, list) else [found]
    fn = getattr(mod, name)
    return {m.name for m in [*found, *getattr(fn, "pytestmark", [])]}


@pytest.mark.parametrize(("module", "name"), MOVED)
def test_moved_tests_are_perf(module: str, name: str) -> None:
    assert "perf" in _marks(module, name)


@pytest.mark.parametrize(("module", "name"), COARSE)
def test_coarse_versions_stay_in_verify(module: str, name: str) -> None:
    assert "perf" not in _marks(module, name)


def test_verify_selects_no_perf_test() -> None:
    gate = importlib.import_module("tools.gate")
    (step,) = [s for s in gate.STEPS if s.name == "pytest"]
    at = step.argv.index("-m")
    assert step.argv[at + 1] == "not perf and not load and not chaos"  # B12 D3: nor load, nor chaos


def _marked(folder: str) -> list[tuple[str, set[str]]]:
    """(test id, its marks) of every test function in `tests/<folder>`, from the module's `pytestmark` and the
    function's own marks."""
    out: list[tuple[str, set[str]]] = []
    for path in sorted((ROOT / "tests" / folder).glob("test_*.py")):
        module = importlib.import_module(f"tests.{folder}.{path.stem}")
        found = getattr(module, "pytestmark", [])
        found = found if isinstance(found, list) else [found]
        for name in dir(module):
            fn = getattr(module, name)
            if name.startswith("test_") and callable(fn):
                marks = {m.name for m in [*found, *getattr(fn, "pytestmark", [])]}
                out.append((f"tests/{folder}/{path.name}::{name}", marks))
    return out


@pytest.mark.parametrize(("folder", "mark"), [("load", "load"), ("chaos", "chaos")])
def test_load_and_chaos_tests_run_only_in_their_own_target(folder: str, mark: str) -> None:
    """B12 D3: each is `slow` (so `make check` skips it), carries its own mark (so `make verify` and
    `make perf` skip it, and `make load` / `make chaos` select it), and never `perf`."""
    if not (ROOT / "tests" / folder).is_dir():  # pragma: no cover - only until B12 writes them
        pytest.skip(f"tests/{folder} isn't written yet")
    tests = _marked(folder)
    assert tests, f"no tests in tests/{folder}"
    for test_id, marks in tests:
        assert {"slow", mark} <= marks, test_id
        assert "perf" not in marks, test_id


def test_the_timing_scan_skips_what_verify_skips() -> None:
    scan = importlib.import_module("tools.timing_scan")
    assert {"perf", "load", "chaos"} == scan.OFF_VERIFY_MARKS
    assert scan.NOT_IN_VERIFY == (SMOKE, "tests/load/", "tests/chaos/")


def test_check_selects_no_perf_test() -> None:
    """L5: `make check` ran the `_tight` copy in `tests/integration/test_wallet_wait.py` (not `slow`)."""
    check = (ROOT / "Makefile").read_text().split("\ncheck:", 1)[1].split("\n\n", 1)[0]
    assert '-m "not slow and not perf"' in check


@functools.cache
def _problems() -> dict[str, list[str]]:
    skipped = timing_scan.NOT_IN_VERIFY
    found = {name: f for name, f in timing_scan.scan_tree(ROOT).items() if not name.startswith(skipped)}
    return timing_scan.problems(found, TIMED)


def test_timing_outside_perf_is_listed() -> None:
    assert _problems()["unlisted"] == [], "timed in make verify, not in tests/meta/timed_in_verify.py"


def test_nothing_listed_is_stale() -> None:
    assert _problems()["stale"] == [], "listed, but no longer timed (or now perf)"


def test_listed_margins_are_at_least_4x() -> None:
    assert _problems()["margin"] == [], "bound ÷ worst seen under 4 (or numbers where none belong)"


def test_measuring_helpers_callers_are_listed() -> None:
    assert _problems()["measures"] == [], "calls a helper that measures, outside perf, unlisted"


def test_perf_only_helpers_have_only_perf_callers() -> None:
    assert _problems()["perf-only"] == [], "listed as perf-only, but reached from make verify"


def test_smoke_is_skipped_without_drop_smoke() -> None:
    """Why the scan may leave `tests/smoke/` out: every test module there skips unless `DROP_SMOKE=1`."""
    modules = sorted((ROOT / SMOKE).glob("test_*.py"))
    assert modules
    for module in modules:
        source = module.read_text()
        assert 'os.environ.get("DROP_SMOKE") != "1"' in source and "skipif" in source, module.name


@pytest.mark.parametrize(("module", "name", "value"), PINNED)
def test_perf_thresholds_unchanged(module: str, name: str, value: Any) -> None:
    assert getattr(importlib.import_module(module), name) == value


@pytest.mark.parametrize("path", ["CLAUDE.md", ".claude/commands/task.md"])
def test_claude_md_names_make_perf(path: str) -> None:
    assert "make perf AB=main" in (ROOT / path).read_text()


def test_claude_md_names_the_list() -> None:
    assert "tests/meta/timed_in_verify.py" in (ROOT / "CLAUDE.md").read_text()


# ---------------------------------------------------------------- B13b: make gate
def test_gate_pins_its_marks() -> None:
    """`make gate` runs what `make verify` runs, split in two: the fast tests with coverage, the slow ones
    selected; never a `perf`, `load` or `chaos` test inside pytest."""
    gate = importlib.import_module("tools.gate")
    selection = importlib.import_module("tools.selection")
    steps = {s.name: s for s in gate.scoped_steps(selection.Selection(files={"tests/x.py": ["why"]}))}
    for name, marks in (
        ("fast tests", "not slow and not perf and not load and not chaos"),
        ("slow tests", "slow and not perf and not load and not chaos"),
    ):
        argv = steps[name].argv
        assert argv[argv.index("-m") + 1] == marks, name


def test_http_perf_ids_are_perf_tests() -> None:
    selection = importlib.import_module("tools.selection")
    for node in selection.HTTP_PERF:
        path, _, function = node.partition("::")
        assert "perf" in _marks(path.removesuffix(".py").replace("/", "."), function), node


def test_claude_md_names_make_gate_and_its_perf_paths() -> None:
    """The perf trigger is CLAUDE.md's rule; the tool's list must say the same."""
    selection = importlib.import_module("tools.selection")
    text = (ROOT / "CLAUDE.md").read_text()
    assert "make gate" in text
    for glob in [*selection.PERF_PATHS, *selection.HTTP_STACK]:
        assert glob.removesuffix("/*") in text, glob


def test_claude_md_states_the_fallback_list() -> None:
    """B13d: the slow-test fallback is CLAUDE.md's rule (the owner's words, 26 Nov 2026); the tool's list
    must say the same."""
    selection = importlib.import_module("tools.selection")
    text = " ".join((ROOT / "CLAUDE.md").read_text().split())
    for glob in selection.FULL:
        assert f"`{glob}`" in text, glob
    assert "a migration already on `main`" in text
    assert "a new migration runs the migration tests" in text


@pytest.fixture(scope="module")
def real_tree() -> Any:
    """The real tree, once for this file's slow tests (it collects the whole suite twice)."""
    return importlib.import_module("tools.selection").load_tree()


@pytest.mark.slow  # it collects the whole suite twice (tools/selection.py's load_tree)
def test_every_perf_path_reaches_its_perf_tests(real_tree: Any) -> None:
    """concurrency-clock (B13b review, BLOCKER 1, MAJOR 2), on the real tree: every perf path reaches perf
    tests by the graph (not by the every-perf-test fail-safe), and these pairs hold."""
    selection = importlib.import_module("tools.selection")
    tree = real_tree
    files = sorted(
        str(p.relative_to(ROOT)) for p in (ROOT / "app").rglob("*.py") if "__pycache__" not in p.parts
    )
    for glob in selection.PERF_PATHS:
        sample = next(f for f in files if fnmatch.fnmatchcase(f, glob) and not f.endswith("__init__.py"))
        whys = selection.perf_reasons(sample, tree)
        assert whys and "every perf test" not in " ".join(whys.values()), (glob, sample)
    pairs = {
        "app/entrypoints/engine.py": "tests/concurrency/test_engine_close_latency.py",
        "app/modules/lifecycle/service.py": "tests/concurrency/test_engine_close_latency.py",
        "app/entrypoints/gateway.py": "tests/concurrency/test_gateway_fanout_load.py",
        "app/modules/live/hub.py": "tests/concurrency/test_gateway_fanout_load.py",
        "app/modules/topups/webhooks.py": "tests/concurrency/test_b09d_flood.py",
        "app/modules/registrations/service.py": "tests/concurrency/test_join_wallet_wait.py",
        "app/modules/bids/service.py": "tests/concurrency/test_bid_perf.py",
    }
    for path, perf_file in pairs.items():
        reached = {node.split("::")[0] for node in selection.perf_reasons(path, tree)}
        assert perf_file in reached, (path, perf_file)
    assert "tests/concurrency/test_bid_perf.py" in {
        node.split("::")[0] for node in selection.perf_reasons("app/modules/registrations/service.py", tree)
    }  # the bid takes the registration lock through registrations.interface


@pytest.mark.slow  # load_tree
def test_a_new_migration_reaches_its_own_tests(real_tree: Any) -> None:
    """B13d criterion 2 on the real tree: 0013 as if new runs its own test and the migration tests, not by the
    every-slow-test fallback, and (D2: `feature_flags`, `bids` are the bid transaction's) every perf test."""
    selection = importlib.import_module("tools.selection")
    path = "migrations/versions/0013_paid_bids_only.py"
    chosen = selection.select([path], real_tree, added=[path])
    assert chosen.full == []
    assert "tests/integration/test_b18a_migration.py" in chosen.files
    assert set(selection.migration_tests(real_tree)) <= set(chosen.files)
    assert "tests/integration/test_flags_in_db.py" in chosen.files
    assert chosen.perf_paths == [path] and set(chosen.perf) == set(real_tree.perf)


def _touched(source: str, name: str) -> str:
    """`source` with one more statement at the end of its top-level function `name` (a base where only that
    symbol differs)."""
    node = next(n for n in ast.parse(source).body if getattr(n, "name", None) == name)
    lines = source.splitlines(keepends=True)
    end = node.end_lineno or node.lineno
    return "".join([*lines[:end], "    pass\n", *lines[end:]])


@pytest.mark.slow  # load_tree
def test_a_helper_symbol_reaches_its_users_on_the_real_tree(real_tree: Any) -> None:
    """B13e criterion 2 on the real tree: `tools/dev_flags.py`'s `set_flags` (imported inside
    `set_test_flags`) reaches the tests on `paid_flags_on` (by `usefixtures` too) and `tools/seed.py`, not
    every importer of `tests/_db.py`; one `tests/_bidders.py` and one `tests/_api.py` function reach fewer
    files than their file does."""
    selection = importlib.import_module("tools.selection")

    def one(path: str, name: str) -> Any:
        after = real_tree.sources[path]
        edit = selection.Edit(before=_touched(after, name), after=after)
        names, _ = selection.changed_symbols(selection.module_of(path), edit)
        assert names is not None and name in names  # and the module state it writes
        return selection.select([path], real_tree, edits={path: edit})

    for path, name in (
        ("tools/dev_flags.py", "set_flags"),
        ("tests/_bidders.py", "snapshot_counts"),
        ("tests/_api.py", "api"),
    ):
        chosen = one(path, name)
        whole = selection.select([path], real_tree)
        assert chosen.full == [] and len(chosen.files) < len(whole.files), path  # it may also find others
    flags = one("tools/dev_flags.py", "set_flags")
    assert "tests/integration/test_join_api.py" in flags.files  # usefixtures("paid_flags_on")
    assert "tests/integration/test_invariants.py" in flags.files  # tools.seed
    assert "tests/ingress/test_ingress.py" not in flags.files  # db_urls only: no flags, no cleanup

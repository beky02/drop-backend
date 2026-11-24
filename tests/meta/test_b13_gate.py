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
    pytest.param(  # B13a M2: no deadline gives it 4x and still tells the designs apart
        "tests.concurrency.test_bid_wallet_wait",
        "test_final_second_bid_is_not_decided_by_anothers_wallet",
        marks=pytest.mark.xfail(strict=True, reason="B13a: not moved yet"),
    ),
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
    ("tests.concurrency.test_join_wallet_wait", "COARSE_JOIN_WAIT_MS", 300.0),
    ("tests.integration.test_wallet_wait", "COARSE_BOUNDS_MS", ((0, 0.0, 150.0), (50, 45.0, 300.0))),
    ("tests._wallet_wait", "TRIALS", 20),
    ("tests._wallet_wait", "CHAIN_WRITERS", 6),
    # B13a H1, M5: new
    pytest.param(
        "tests.concurrency.test_join_wallet_wait",
        "MIN_MISSES",
        10,
        marks=pytest.mark.xfail(strict=True, reason="B13a: H1 not built yet"),
    ),
    pytest.param(
        "tests.concurrency.test_bid_wallet_wait",
        "MIN_BUSY_TRIES",
        20,
        marks=pytest.mark.xfail(strict=True, reason="B13a: H1 not built yet"),
    ),
    pytest.param(
        "tests.concurrency._flood_client",
        "MIN_ANSWERS",
        100,
        marks=pytest.mark.xfail(strict=True, reason="B13a: M5 not built yet"),
    ),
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
    assert step.argv[at + 1] == "not perf"


@pytest.mark.xfail(strict=True, reason="B13a: L5 not built yet")
def test_check_selects_no_perf_test() -> None:
    """L5: `make check` ran the `_tight` copy in `tests/integration/test_wallet_wait.py` (not `slow`)."""
    check = (ROOT / "Makefile").read_text().split("\ncheck:", 1)[1].split("\n\n", 1)[0]
    assert '-m "not slow and not perf"' in check


@functools.cache
def _problems() -> dict[str, list[str]]:
    found = {name: f for name, f in timing_scan.scan_tree(ROOT).items() if not name.startswith(SMOKE)}
    return timing_scan.problems(found, TIMED)


_UNTIL_LISTED = pytest.mark.xfail(strict=True, reason="B13a: the list isn't filled in yet")


@_UNTIL_LISTED
def test_timing_outside_perf_is_listed() -> None:
    assert _problems()["unlisted"] == [], "timed in make verify, not in tests/meta/timed_in_verify.py"


@_UNTIL_LISTED
def test_nothing_listed_is_stale() -> None:
    assert _problems()["stale"] == [], "listed, but no longer timed (or now perf)"


@_UNTIL_LISTED
def test_listed_margins_are_at_least_4x() -> None:
    assert _problems()["margin"] == [], "bound ÷ worst seen under 4 (or numbers where none belong)"


@_UNTIL_LISTED
def test_measuring_helpers_callers_are_listed() -> None:
    assert _problems()["measures"] == [], "calls a helper that measures, outside perf, unlisted"


@_UNTIL_LISTED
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


@pytest.mark.xfail(strict=True, reason="B13a: CLAUDE.md not edited yet")
def test_claude_md_names_the_list() -> None:
    assert "tests/meta/timed_in_verify.py" in (ROOT / "CLAUDE.md").read_text()

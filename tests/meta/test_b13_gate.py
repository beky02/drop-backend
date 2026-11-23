"""B13: `make verify` holds no timing test, timing that stays has its margin written down, and no threshold
moved when the timing tests moved to `make perf`.

- **Moved** tests carry the `perf` marker; D1's coarse versions don't.
- **Timing outside `perf`**: every function in `tests/` (smoke and meta aside) that reads `time.monotonic` or
  `time.perf_counter` is either in a `perf` test or listed in `TIMED_IN_VERIFY` with what it proves and its
  margin (B13 rule: at least 4×, or not asserted at all). A new timed test fails here until someone decides.
- **Thresholds** are pinned at their values before B13 (4314c1d).
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
TESTS = ROOT / "tests"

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

# "path::function" → what its timing proves and its margin (B13 rule: ≥ 4×, or not asserted)
TIMED_IN_VERIFY: dict[str, str] = {
    "tests/_engine.py::wait_until": (
        "waits for a condition, fails only if it never comes (3 s to 330 s); no bound"
    ),
    "tests/_wallet_wait.py::drop_probe": "measures; the caller asserts (coarse 150 ms against ~5-10 ms: 15x)",
    "tests/_wallet_wait.py::probe": "the probe's own loop; the caller asserts",
    "tests/concurrency/_flood_client.py::flood": "only the perf flood tests run it",
    "tests/concurrency/_flood_client.py::one": "only the perf flood tests run it",
    "tests/concurrency/test_b09d_flood.py::_honest_bid_under": "only the two perf flood tests call it",
    "tests/concurrency/_ws_load_client.py::main": "only the perf fan-out test runs it",
    "tests/concurrency/_ws_load_client.py::run_socket": "only the perf fan-out test runs it",
    "tests/concurrency/test_bid_soak.py::_user_loop": "the soak's duration; not asserted",
    "tests/concurrency/test_bid_soak.py::test_500_users_random_bids_60s_invariants_hold": (
        "duration; not asserted"
    ),
    "tests/concurrency/test_engine_locks.py::test_start_is_not_held_by_a_join_on_a_busy_wallet": (
        "< 0.5 s against the 2 s lock timeout it rules out: 4x (the start waits ~50-80 ms)"
    ),
    "tests/integration/test_b09d_socket.py::_closed_after_answer": (
        "< 1 s against 5 s keep-alive (never while fed): 5x"
    ),
    "tests/integration/test_cancel_refunds.py::test_cancel_live_drop_50_bidders_refunds_everything": (
        "reported in the JSON; not asserted"
    ),
    "tests/integration/test_wallet_wait.py::_busy_within": (
        "coarse upper 150 / 300 ms against ~1-5 / 50-62 ms: 4.8x or more; the lower bounds prove the wait"
    ),
    "tests/integration/test_wallet_wait.py::_spend": "measures; `_busy_within` asserts",
    "tests/unit/test_shared_basics.py::test_engine_lock_check_that_hangs_counts_as_lost": (
        "< 1 s against 0.1 s: 10x"
    ),
}

PINNED: list[tuple[str, str, Any]] = [  # (module, constant, value at 4314c1d)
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


def _timed_functions() -> set[str]:
    timed: set[str] = set()
    for path in sorted(TESTS.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel.startswith(("tests/smoke/", "tests/meta/")):
            continue
        tree = ast.parse(path.read_text())
        module_perf = any(
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets)
            and "perf" in ast.unparse(node.value)
            for node in tree.body
        )
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            if module_perf or any("perf" in ast.unparse(d) for d in node.decorator_list):
                continue
            reads_clock = any(
                isinstance(sub, ast.Attribute)
                and sub.attr in ("monotonic", "perf_counter")
                and isinstance(sub.value, ast.Name)
                and sub.value.id == "time"
                for sub in ast.walk(node)
            )
            if reads_clock:
                timed.add(f"{rel}::{node.name}")
    return timed


def test_timing_outside_perf_is_listed() -> None:
    timed = _timed_functions()
    assert sorted(timed - set(TIMED_IN_VERIFY)) == [], "timed in make verify, not listed with a margin"
    assert sorted(set(TIMED_IN_VERIFY) - timed) == [], "listed, but no longer timed (or now perf)"


@pytest.mark.parametrize(("module", "name", "value"), PINNED)
def test_perf_thresholds_unchanged(module: str, name: str, value: Any) -> None:
    assert getattr(importlib.import_module(module), name) == value


@pytest.mark.parametrize("path", ["CLAUDE.md", ".claude/commands/task.md"])
def test_claude_md_names_make_perf(path: str) -> None:
    assert "make perf AB=main" in (ROOT / path).read_text()

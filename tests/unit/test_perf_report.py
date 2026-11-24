"""B13a (M4, L2): a perf test's numbers go to `build/<name>.json`, tagged with the test that wrote them, and a
file left by another pytest run is replaced, never merged into."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests import _perf

pytestmark = pytest.mark.xfail(strict=True, reason="B13a: not built yet")


def _read(build: Path, name: str) -> dict[str, object]:
    return json.loads((build / f"{name}.json").read_text())  # type: ignore[no-any-return]


def test_writes_the_figures_tagged_with_the_test(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/concurrency/test_x.py::test_a[1] (call)")
    _perf.report("wallet_wait", {"max_ms": 12.5}, build=tmp_path)
    assert _read(tmp_path, "wallet_wait") == {
        "max_ms": 12.5,
        "_tests": ["tests/concurrency/test_x.py::test_a[1] (call)"],
        "_run": _perf.RUN,
    }


def test_keys_from_one_run_are_merged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/x.py::test_replay (call)")
    _perf.report("b09d_flood", {"bid_ms": 31.6}, key="replay", build=tmp_path)
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/x.py::test_forged (call)")
    _perf.report("b09d_flood", {"bid_ms": 43.5}, key="forged", build=tmp_path)
    written = _read(tmp_path, "b09d_flood")
    assert written["replay"] == {"bid_ms": 31.6} and written["forged"] == {"bid_ms": 43.5}
    assert written["_tests"] == ["tests/x.py::test_replay (call)", "tests/x.py::test_forged (call)"]


def test_a_file_from_another_run_is_replaced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/x.py::test_replay (call)")
    stale = {"forged": {"bid_ms": 99.0}, "_tests": ["tests/x.py::test_forged (call)"], "_run": "an older run"}
    (tmp_path / "b09d_flood.json").write_text(json.dumps(stale))
    _perf.report("b09d_flood", {"bid_ms": 31.6}, key="replay", build=tmp_path)
    written = _read(tmp_path, "b09d_flood")
    assert "forged" not in written and written["_tests"] == ["tests/x.py::test_replay (call)"]


def test_an_old_file_without_a_run_is_replaced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/x.py::test_a (call)")
    (tmp_path / "bid_perf.json").write_text(json.dumps({"tx_ms": {"p95": 1.0}}))  # written before B13a
    _perf.report("bid_perf", {"hold_ms": {"p95": 2.0}}, build=tmp_path)
    assert "tx_ms" not in _read(tmp_path, "bid_perf")

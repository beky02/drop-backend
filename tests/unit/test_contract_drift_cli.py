"""The drift CLI (`make openapi`, `python -m tools.contract_drift`) exits non-zero on B17's two new drift
kinds, not only the report's `ok` (B17 contract-keeper, minor; BACKLOG §4 B18): a served operation still
marked `x-implemented: false`, and a declared unmarked one that isn't served. B18 removed the first real marks
(`GET /config`), so the real contract is the passing case.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest

import tools.contract_drift as drift

REAL = drift.load_contract()


def _run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, contract: dict[str, Any]) -> int:
    monkeypatch.setattr(drift, "ROOT", tmp_path)  # build/openapi.generated.json lands here
    monkeypatch.setattr(drift, "load_contract", lambda path=drift.CONTRACT_PATH: contract)
    return drift.main()


def test_cli_exit_codes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(monkeypatch, tmp_path, REAL) == 0
    assert "contract drift: OK" in capsys.readouterr().out
    assert (tmp_path / "build" / "openapi.generated.json").is_file()

    marked = copy.deepcopy(REAL)
    marked["paths"]["/config"]["get"].update({"x-implemented": False, "x-task": "B18"})
    assert _run(monkeypatch, tmp_path, marked) == 1
    assert "DRIFT: GET /v1/config is served but still marked x-implemented: false" in capsys.readouterr().out

    unmarked = copy.deepcopy(REAL)
    # an operation still marked (B22b serves /me/drops, once the example), unmarked: the first one there is
    path, method = next(
        (path, method)
        for path, ops in unmarked["paths"].items()
        for method, op in ops.items()
        if isinstance(op, dict) and op.get("x-implemented") is False
    )
    pending = unmarked["paths"][path][method]
    assert pending.pop("x-implemented") is False and pending.pop("x-task")
    assert _run(monkeypatch, tmp_path, unmarked) == 1
    drift = f"DRIFT: {method.upper()} /v1{path} is declared, not served and not marked"
    assert drift in capsys.readouterr().out

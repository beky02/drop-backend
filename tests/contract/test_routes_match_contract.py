"""Routes ⇄ contracts/openapi.yaml (ADR-005, B01 spec).

- Every route served under /v1 must be in the contract → hard failure.
- Contract operations not implemented yet → one xfail each (visible in the summary, never a pass).
  They turn into passes automatically when their task implements them.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.entrypoints.api import create_app
from tools.contract_drift import check, contract_operations, load_contract

_APP = create_app()
_REPORT = check(_APP)
_OPS = sorted(contract_operations(load_contract()))


def test_implemented_routes_exist_in_contract() -> None:
    assert _REPORT.not_in_contract == [], "routes served but missing from contracts/openapi.yaml"


def test_no_unexpected_routes_outside_v1() -> None:
    assert _REPORT.unexpected_outside_v1 == [], "non-/v1 routes must be listed in INFRA_PATHS"


def test_contract_has_operations(contract: dict[str, Any]) -> None:
    assert len(_OPS) == len(contract_operations(contract)) > 0


@pytest.mark.parametrize(("method", "path"), _OPS, ids=[f"{m} {p}" for m, p in _OPS])
def test_contract_route_implemented(method: str, path: str) -> None:
    if (method, path) in _REPORT.not_implemented:
        pytest.xfail("not implemented yet — allowed until its task")

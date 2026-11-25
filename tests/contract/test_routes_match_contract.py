"""Routes ⇄ contracts/openapi.yaml (ADR-005, B01 spec).

- Every route served under /v1 must be in the contract → hard failure.
- Contract operations not implemented yet carry `x-implemented: false` (B17) → one xfail each (visible in the
  summary, never a pass). Their task removes the mark when it serves them; a served route still marked, or an
  unmarked one that isn't served, is a hard failure.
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
    assert _REPORT.unexpected_outside_v1 == [], "non-/v1 routes must be listed in INFRA_OPS"


def test_every_route_is_marked_or_served() -> None:
    assert _REPORT.marked_but_served == [], (
        "served routes still marked x-implemented: false: remove the marks"
    )
    assert _REPORT.unmarked_not_served == [], "contract routes neither served nor marked x-implemented: false"


def test_contract_has_operations(contract_full: dict[str, Any]) -> None:
    assert len(_OPS) == len(contract_operations(contract_full)) > 0


@pytest.mark.parametrize(("method", "path"), _OPS, ids=[f"{m} {p}" for m, p in _OPS])
def test_contract_route_implemented(method: str, path: str) -> None:
    if (method, path) in _REPORT.not_implemented:
        pytest.xfail("x-implemented: false — allowed until its task")
    assert (method, path) not in _REPORT.unmarked_not_served

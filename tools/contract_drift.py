"""Contract drift: implemented FastAPI routes vs `contracts/openapi.yaml`.

Rules (docs/tasks/B01/spec.md):
- Every route the app serves under `/v1` (path + method) must exist in the contract. The contract's
  server URL already ends in `/v1`, so `/v1/drops/{dropId}` matches contract path `/drops/{dropId}`.
- Routes outside `/v1` are allowed only if their (method, path) is listed in INFRA_OPS.
- Routes hidden from the schema (`include_in_schema=False`) and mounted sub-apps are still checked.
- Contract operations not built yet carry `x-implemented: false` (`tools/contract_marks.py`, B17): they
  are reported separately (tests xfail them). A marked operation that is served is drift (remove its mark),
  and so is an unmarked one that isn't served (mark it, or serve it).

CLI (used by `make openapi`): dumps the generated schema to build/openapi.generated.json and exits
non-zero on drift.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from fastapi import FastAPI
from fastapi.routing import APIRoute, APIWebSocketRoute, iter_route_contexts
from starlette.routing import Mount

from tools.contract_marks import all_marks, marked_operations

ROOT = Path(__file__).resolve().parent.parent
CONTRACT_PATH = ROOT / "contracts" / "openapi.yaml"
API_PREFIX = "/v1"
# Infra endpoints allowed outside /v1, as (METHOD, path). HEAD is allowed wherever GET is.
INFRA_OPS: frozenset[tuple[str, str]] = frozenset(
    {("GET", "/healthz"), ("GET", "/docs"), ("GET", "/docs/oauth2-redirect"), ("GET", "/openapi.json")}
)
HTTP_METHODS = frozenset({"get", "put", "post", "delete", "patch", "head", "options", "trace"})

Operation = tuple[str, str]  # (METHOD, contract path)


@dataclass(frozen=True)
class DriftReport:
    not_in_contract: list[Operation] = field(default_factory=list)
    unexpected_outside_v1: list[str] = field(default_factory=list)
    not_implemented: list[Operation] = field(default_factory=list)  # marked and not served: their tests xfail
    marked_but_served: list[Operation] = field(default_factory=list)
    unmarked_not_served: list[Operation] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not (
            self.not_in_contract
            or self.unexpected_outside_v1
            or self.marked_but_served
            or self.unmarked_not_served
        )


def load_contract(path: Path = CONTRACT_PATH) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data


def contract_operations(contract: dict[str, Any]) -> set[Operation]:
    ops: set[Operation] = set()
    for path, item in (contract.get("paths") or {}).items():
        for method in item:
            if method in HTTP_METHODS:
                ops.add((method.upper(), path))
    return ops


def _is_infra(method: str, path: str, methods: set[str]) -> bool:
    if method == "HEAD" and "GET" in methods:
        return ("GET", path) in INFRA_OPS
    return (method, path) in INFRA_OPS


def app_operations(app: FastAPI) -> tuple[set[Operation], list[str]]:
    """(operations under /v1 with the prefix stripped, "METHOD path" served outside /v1 that isn't infra).

    Every method is compared, HEAD/OPTIONS included: FastAPI's APIRoute adds none implicitly, so an
    explicit one is a real endpoint and must be in the contract.
    """
    ops: set[Operation] = set()
    outside: list[str] = []
    # iter_route_contexts flattens included routers (FastAPI keeps them lazily) and yields the
    # effective path incl. prefixes — the same walk FastAPI's own OpenAPI generator does.
    for ctx in iter_route_contexts(app.routes):
        route = ctx.original_route
        path = str(ctx.path or getattr(route, "path", "") or "")
        if isinstance(route, APIWebSocketRoute | Mount):
            # The API process serves no websockets/sub-apps; the gateway is a separate process.
            outside.append(f"{type(route).__name__} {path}")
            continue
        methods = set(ctx.methods or set())
        if isinstance(route, APIRoute) and (path == API_PREFIX or path.startswith(API_PREFIX + "/")):
            stripped = path[len(API_PREFIX) :] or "/"
            ops.update((m, stripped) for m in methods)
            continue
        # Anything else (incl. Starlette routes FastAPI adds for docs) must be an allowlisted infra op.
        if not methods:
            outside.append(f"{type(route).__name__} {path}")
        outside.extend(f"{m} {path}" for m in sorted(methods) if not _is_infra(m, path, methods))
    return ops, sorted(outside)


def check(app: FastAPI, contract: dict[str, Any] | None = None) -> DriftReport:
    contract = contract if contract is not None else load_contract()
    implemented, outside = app_operations(app)
    declared = contract_operations(contract)
    marked = marked_operations(contract)
    return DriftReport(
        not_in_contract=sorted(implemented - declared),
        unexpected_outside_v1=outside,
        not_implemented=sorted(marked - implemented),
        marked_but_served=sorted(marked & implemented),
        unmarked_not_served=sorted(declared - marked - implemented),
    )


def main() -> int:
    from app.entrypoints.api import create_app

    app = create_app()
    out = ROOT / "build" / "openapi.generated.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n", encoding="utf-8")

    report = check(app)
    print(f"wrote {out.relative_to(ROOT)}")
    print(f"contract operations not implemented yet (x-implemented: false): {len(report.not_implemented)}")
    by_task: dict[str, int] = {}
    for mark in all_marks():
        by_task[mark.task] = by_task.get(mark.task, 0) + 1
    print("contract marks per task: " + ", ".join(f"{t} {n}" for t, n in sorted(by_task.items())))
    for method, path in report.not_in_contract:
        print(f"DRIFT: {method} {API_PREFIX}{path} is served but not in contracts/openapi.yaml")
    for method, path in report.marked_but_served:
        print(f"DRIFT: {method} {API_PREFIX}{path} is served but still marked x-implemented: false")
    for method, path in report.unmarked_not_served:
        print(f"DRIFT: {method} {API_PREFIX}{path} is declared, not served and not marked")
    for op in report.unexpected_outside_v1:
        print(f"DRIFT: {op} is served outside {API_PREFIX} and is not an allowlisted infra route")
    if report.ok:
        print("contract drift: OK")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())

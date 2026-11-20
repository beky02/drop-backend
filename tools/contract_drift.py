"""Contract drift: implemented FastAPI routes vs `contracts/openapi.yaml`.

Rules (docs/tasks/B01/spec.md):
- Every route the app serves under `/v1` (path + method) must exist in the contract. The contract's
  server URL already ends in `/v1`, so `/v1/drops/{dropId}` matches contract path `/drops/{dropId}`.
- Routes outside `/v1` are allowed only if listed in INFRA_PATHS.
- Routes hidden from the schema (`include_in_schema=False`) and mounted sub-apps are still checked.
- Contract operations not yet implemented are reported separately (tests xfail them).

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

ROOT = Path(__file__).resolve().parent.parent
CONTRACT_PATH = ROOT / "contracts" / "openapi.yaml"
API_PREFIX = "/v1"
INFRA_PATHS: frozenset[str] = frozenset({"/healthz", "/docs", "/docs/oauth2-redirect", "/openapi.json"})
HTTP_METHODS = frozenset({"get", "put", "post", "delete", "patch"})

Operation = tuple[str, str]  # (METHOD, contract path)


@dataclass(frozen=True)
class DriftReport:
    not_in_contract: list[Operation] = field(default_factory=list)
    unexpected_outside_v1: list[str] = field(default_factory=list)
    not_implemented: list[Operation] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.not_in_contract and not self.unexpected_outside_v1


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


def app_operations(app: FastAPI) -> tuple[set[Operation], list[str]]:
    """(operations under /v1 with the prefix stripped, paths outside /v1 that aren't infra)."""
    ops: set[Operation] = set()
    outside: list[str] = []
    # iter_route_contexts flattens included routers (FastAPI keeps them lazily) and yields the
    # effective path incl. prefixes — the same walk FastAPI's own OpenAPI generator does.
    for ctx in iter_route_contexts(app.routes):
        route = ctx.original_route
        path = str(ctx.path or getattr(route, "path", "") or "")
        if isinstance(route, APIRoute):
            methods = (ctx.methods or set()) - {"HEAD", "OPTIONS"}
        elif isinstance(route, APIWebSocketRoute | Mount):
            # The API process serves no websockets/sub-apps; the gateway is a separate process.
            outside.append(path)
            continue
        else:
            # Starlette routes FastAPI adds itself (docs, openapi.json).
            if path not in INFRA_PATHS:
                outside.append(path)
            continue
        if path == API_PREFIX or path.startswith(API_PREFIX + "/"):
            stripped = path[len(API_PREFIX) :] or "/"
            ops.update((m, stripped) for m in methods)
        elif path not in INFRA_PATHS:
            outside.append(path)
    return ops, sorted(outside)


def check(app: FastAPI, contract: dict[str, Any] | None = None) -> DriftReport:
    contract = contract if contract is not None else load_contract()
    implemented, outside = app_operations(app)
    declared = contract_operations(contract)
    return DriftReport(
        not_in_contract=sorted(implemented - declared),
        unexpected_outside_v1=outside,
        not_implemented=sorted(declared - implemented),
    )


def main() -> int:
    from app.entrypoints.api import create_app

    app = create_app()
    out = ROOT / "build" / "openapi.generated.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n", encoding="utf-8")

    report = check(app)
    print(f"wrote {out.relative_to(ROOT)}")
    print(f"contract operations not implemented yet: {len(report.not_implemented)}")
    for method, path in report.not_in_contract:
        print(f"DRIFT: {method} {API_PREFIX}{path} is served but not in contracts/openapi.yaml")
    for path in report.unexpected_outside_v1:
        print(f"DRIFT: {path} is served outside {API_PREFIX} and is not an infra route")
    if report.ok:
        print("contract drift: OK")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())

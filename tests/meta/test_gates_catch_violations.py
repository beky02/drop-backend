"""Self-tests for the gates: prove they FAIL on violations (B01 acceptance criteria 3 and 4).

A gate that silently passes everything is worse than no gate, so these stay in the suite permanently.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import APIRouter

from app.entrypoints.api import create_app
from tools.contract_drift import check

ROOT = Path(__file__).resolve().parents[2]
LINT_IMPORTS = Path(sys.executable).parent / "lint-imports"


# ---------------------------------------------------------------- criterion 3: contract drift
def test_drift_check_rejects_unknown_route() -> None:
    app = create_app()
    extra = APIRouter(prefix="/v1")

    @extra.get("/not-in-contract")
    async def rogue() -> dict[str, str]:
        return {}

    app.include_router(extra)
    report = check(app)
    assert not report.ok
    assert ("GET", "/not-in-contract") in report.not_in_contract


def test_drift_check_rejects_wrong_method_on_contract_path() -> None:
    app = create_app()
    extra = APIRouter(prefix="/v1")

    @extra.delete("/drops")  # contract has GET /drops only
    async def rogue() -> None:
        return None

    app.include_router(extra)
    assert ("DELETE", "/drops") in check(app).not_in_contract


def test_drift_check_sees_hidden_routes() -> None:
    app = create_app()

    @app.get("/v1/secret", include_in_schema=False)
    async def hidden() -> None:
        return None

    assert ("GET", "/secret") in check(app).not_in_contract


def test_drift_check_rejects_non_infra_route_outside_v1() -> None:
    app = create_app()

    @app.get("/debug")
    async def debug() -> None:
        return None

    report = check(app)
    assert not report.ok
    assert "GET /debug" in report.unexpected_outside_v1


def test_drift_check_rejects_explicit_head_options_under_v1() -> None:
    app = create_app()
    app.add_api_route("/v1/secret", lambda: None, methods=["OPTIONS", "HEAD"])
    report = check(app)
    assert {("HEAD", "/secret"), ("OPTIONS", "/secret")} <= set(report.not_in_contract)


def test_drift_check_rejects_wrong_method_on_infra_path() -> None:
    app = create_app()

    @app.post("/healthz")
    async def post_health() -> None:
        return None

    @app.delete("/openapi.json")
    async def delete_openapi() -> None:
        return None

    report = check(app)
    assert {"POST /healthz", "DELETE /openapi.json"} <= set(report.unexpected_outside_v1)


def test_drift_check_rejects_websocket_on_api() -> None:
    from fastapi import WebSocket

    app = create_app()

    @app.websocket("/v1/live")
    async def ws(websocket: WebSocket) -> None:
        return None

    assert "APIWebSocketRoute /v1/live" in check(app).unexpected_outside_v1


def test_drift_check_accepts_contract_route() -> None:
    app = create_app()

    @app.get("/v1/drops")
    async def drops() -> list[str]:
        return []

    report = check(app)
    assert report.ok
    assert ("GET", "/drops") not in report.not_implemented


def _contract_with(path: str, op: dict[str, object]) -> dict[str, object]:
    """The real contract plus one operation (B17: the drift tool reads `x-implemented`)."""
    from tools.contract_drift import load_contract

    contract = load_contract()
    contract["paths"] = {
        **contract["paths"],
        path: {"get": {"responses": {"200": {"description": "ok"}}, **op}},
    }
    return contract


def test_drift_check_flags_a_served_route_still_marked() -> None:
    app = create_app()

    @app.get("/v1/b17-built")
    async def built() -> list[str]:
        return []

    report = check(app, _contract_with("/b17-built", {"x-implemented": False, "x-task": "B19"}))
    assert not report.ok
    assert report.marked_but_served == [("GET", "/b17-built")]
    assert ("GET", "/b17-built") not in report.not_implemented


def test_drift_check_flags_an_unmarked_route_not_served() -> None:
    report = check(create_app(), _contract_with("/b17-forgotten", {}))
    assert not report.ok
    assert report.unmarked_not_served == [("GET", "/b17-forgotten")]


def test_drift_check_xfails_a_marked_route_not_served() -> None:
    report = check(create_app(), _contract_with("/b17-later", {"x-implemented": False, "x-task": "B19"}))
    assert report.ok
    assert ("GET", "/b17-later") in report.not_implemented


# ---------------------------------------------------------------- criterion 4: import-linter
def _lint_with(tmp_path: Path, files: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run lint-imports on a copy of app/ plus `files` (path -> source). The real tree is untouched."""
    shutil.copytree(ROOT / "app", tmp_path / "app", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(ROOT / ".importlinter", tmp_path / ".importlinter")
    for rel, source in files.items():
        (tmp_path / rel).write_text(source)
    return subprocess.run(
        [str(LINT_IMPORTS), "--no-cache"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(tmp_path)},
        check=False,
    )


@pytest.mark.slow
def test_import_linter_rejects_core_importing_shared(tmp_path: Path) -> None:
    r = _lint_with(tmp_path, {"app/core/_bad.py": "import app.shared.config\n"})
    assert r.returncode != 0, r.stdout
    assert "app.core is pure: no app.* and no I/O libraries BROKEN" in r.stdout


@pytest.mark.slow
def test_import_linter_rejects_core_importing_io(tmp_path: Path) -> None:
    r = _lint_with(tmp_path, {"app/core/_bad.py": "import sqlalchemy\n"})
    assert r.returncode != 0, r.stdout
    assert "app.core is pure: no app.* and no I/O libraries BROKEN" in r.stdout


@pytest.mark.slow
def test_import_linter_rejects_module_reaching_into_another(tmp_path: Path) -> None:
    r = _lint_with(
        tmp_path,
        {
            "app/modules/wallet/service.py": "X = 1\n",
            "app/modules/bids/service.py": "from app.modules.wallet import service\n",
        },
    )
    assert r.returncode != 0, r.stdout
    assert "modules import each other only via interface / events BROKEN" in r.stdout


@pytest.mark.slow
def test_import_linter_allows_module_interface(tmp_path: Path) -> None:
    r = _lint_with(
        tmp_path,
        {
            "app/modules/wallet/service.py": "X = 1\n",
            "app/modules/wallet/interface.py": "from app.modules.wallet.service import X\n",
            "app/modules/bids/service.py": "from app.modules.wallet.interface import X\n",
        },
    )
    assert r.returncode == 0, r.stdout


@pytest.mark.slow
def test_import_linter_rejects_entrypoints_import(tmp_path: Path) -> None:
    r = _lint_with(tmp_path, {"app/modules/drops/service.py": "import app.entrypoints.api\n"})
    assert r.returncode != 0, r.stdout
    assert "nothing imports app.entrypoints BROKEN" in r.stdout

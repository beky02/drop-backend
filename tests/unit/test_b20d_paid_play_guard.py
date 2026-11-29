"""B20d: the production guard on paid play (ADR-021 §4; plan §2 C4 and C8). No database.

Production takes no paid join and no bid while `SAFER_PLAY_ENABLED` is off. "Production" fails closed: any
deployment not known to be dev, test or staging. The guard is the process's (plan D1 = b): the join's and the
bid's routers pass `Settings.paid_play_allowed` on each request, and a structural test keeps every paid path
in `app/` on it (plan D8).
"""

from __future__ import annotations

import ast

import pytest

from app.shared.config import NOT_PRODUCTION, Settings, paid_play_allowed
from tests.conftest import ROOT

APP = ROOT / "app"
PAID_PATHS = ["app/modules/bids/service.py", "app/modules/registrations/service.py"]


@pytest.mark.parametrize("env", NOT_PRODUCTION)
@pytest.mark.parametrize("safer_play", [False, True])
def test_dev_test_and_staging_take_paid_play_either_way(env: str, safer_play: bool) -> None:
    assert paid_play_allowed(env, safer_play_enabled=safer_play) is True  # the demo runs on staging


UNKNOWN = ["production", "prod", "", "Production", "staging ", "STAGING", "live", "local"]


@pytest.mark.parametrize("env", UNKNOWN)
def test_production_fails_closed(env: str) -> None:
    """Anything not known to be dev, test or staging is production (as 0001's `TEST_CREDIT` guard)."""
    assert paid_play_allowed(env, safer_play_enabled=False) is False
    assert paid_play_allowed(env, safer_play_enabled=True) is True  # safer play on: the flags decide


def test_not_production_is_0001s_list() -> None:
    """The three deployments 0001's `TEST_CREDIT` guard allows, and demo money with them."""
    assert NOT_PRODUCTION == ("dev", "test", "staging")
    migration = (ROOT / "migrations/versions/0001_initial.py").read_text(encoding="utf-8")
    assert "v_env NOT IN ('dev','test','staging')" in migration


def test_settings_property() -> None:
    """The process's own setting and deployment. A validated production `Settings` needs production keys and
    services, so the production cases are built unvalidated, as `GET /config`'s tests build them."""
    assert Settings(_env_file=None, drop_env="dev").paid_play_allowed is True  # safer play off by default
    assert Settings(_env_file=None, drop_env="test", safer_play_enabled=False).paid_play_allowed is True
    production = Settings.model_construct(drop_env="production", safer_play_enabled=False)
    assert production.paid_play_allowed is False and production.demo_money is False
    assert Settings.model_construct(drop_env="production", safer_play_enabled=True).paid_play_allowed is True
    assert Settings.model_construct(drop_env="staging", safer_play_enabled=False).paid_play_allowed is True


# ---------------------------------------------------------------- C8: no paid path skips the guard
def _sources() -> dict[str, ast.Module]:
    return {
        str(path.relative_to(ROOT)): ast.parse(path.read_text(encoding="utf-8"))
        for path in sorted(APP.rglob("*.py"))
    }


def _callee(call: ast.Call) -> str | None:
    func = call.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _calls(tree: ast.Module, name: str) -> list[ast.Call]:
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call) and _callee(n) == name]


def _keywords(call: ast.Call) -> set[str]:
    return {k.arg for k in call.keywords if k.arg is not None}


def _own_nodes(fn: ast.AST) -> list[ast.AST]:
    """The nodes of a function's own code: not those of a function or lambda defined inside it."""
    out: list[ast.AST] = []
    todo = list(ast.iter_child_nodes(fn))
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        out.append(node)
        todo.extend(ast.iter_child_nodes(node))
    return out


def _spend_names(tree: ast.Module) -> set[str]:
    """What the wallet's `spend` is called in a module: its imports of it, aliased or not."""
    return {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("app.modules.wallet")
        for alias in node.names
        if alias.name == "spend"
    }


def _spends(call: ast.Call, names: set[str]) -> bool:
    """A call of the wallet's `spend`: by an imported name, or as an attribute (`wallet.spend(…)`)."""
    func = call.func
    return (isinstance(func, ast.Name) and func.id in names) or (
        isinstance(func, ast.Attribute) and func.attr == "spend"
    )


def _refuses_unless_allowed(fn: ast.AST) -> bool:
    """`not paid_play_allowed` or `not <x>.paid_play_allowed` in the function's own code (a comment or a
    string doesn't count)."""
    for node in _own_nodes(fn):
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            operand = node.operand
            if isinstance(operand, ast.Name) and operand.id == "paid_play_allowed":
                return True
            if isinstance(operand, ast.Attribute) and operand.attr == "paid_play_allowed":
                return True
    return False


def _functions(tree: ast.Module) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def test_every_paid_call_in_app_passes_the_guard() -> None:
    """Plan D8: the services default to allowed (the tests call them directly), so every caller in `app/` must
    say it: each `BidCommand(…)` and each `registrations.join(…)` (the call that passes `may_retry=`, its
    required keyword) passes `paid_play_allowed=`, and only the routers build them, from the settings."""
    commands: list[str] = []
    joins: list[str] = []
    for path, tree in _sources().items():
        for call in _calls(tree, "BidCommand"):
            commands.append(path)
            assert "paid_play_allowed" in _keywords(call), path
        for call in _calls(tree, "join"):
            if "may_retry" in _keywords(call):
                joins.append(path)
                assert "paid_play_allowed" in _keywords(call), path
    assert commands == ["app/modules/bids/router.py"]
    assert joins == ["app/modules/registrations/router.py"]
    for path in (*commands, *joins):
        source = (ROOT / path).read_text(encoding="utf-8")
        assert "paid_play_allowed=settings_of(request).paid_play_allowed" in source, path


def test_every_spend_site_refuses_unless_allowed() -> None:
    """Security review MAJOR 1: the guard sits where the money moves, not only in the files that hold it.
    Every function in `app/` (outside the wallet) that calls `wallet.spend`, the only booking of
    `ENTRY_FEE_DEBIT` / `BID_DEBIT`, refuses unless paid play is allowed, and one that takes the guard as a
    parameter takes it keyword-only with no default. A new spend site, or a new caller of one, fails here or
    at its own required keyword until it takes the guard."""
    sites: dict[str, list[str]] = {}
    importers: list[str] = []
    for path, tree in _sources().items():
        if path.startswith("app/modules/wallet/"):
            continue
        names = _spend_names(tree)
        if names:
            importers.append(path)
        assert not any(  # a module-level spend would have no function to hold the guard
            isinstance(node, ast.Call) and _spends(node, names) for node in _own_nodes(tree)
        ), path
        for fn in _functions(tree):
            if not any(isinstance(node, ast.Call) and _spends(node, names) for node in _own_nodes(fn)):
                continue
            sites.setdefault(path, []).append(fn.name)
            assert _refuses_unless_allowed(fn), (path, fn.name)
            arguments = fn.args
            assert "paid_play_allowed" not in [a.arg for a in (*arguments.posonlyargs, *arguments.args)]
            for arg, default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True):
                if arg.arg == "paid_play_allowed":
                    assert default is None, (path, fn.name)  # required: a caller must say it
    assert sites == {
        "app/modules/bids/service.py": ["_accept"],
        "app/modules/registrations/service.py": ["_pay_entry"],
    }
    assert sorted(importers) == PAID_PATHS


def test_paid_readers_are_pinned() -> None:
    """The modules that read `PAID_BIDDING_ENABLED` (outside the flags themselves and `GET /config`, which
    reports the row, plan D2) are the join and the bid, and the function that reads it refuses unless paid
    play is allowed too: a new reader fails here until it takes the guard."""
    readers: dict[str, list[str]] = {}
    for path, tree in _sources().items():
        if path.startswith(("app/modules/flags/", "app/modules/client_config/")):
            continue
        for fn in _functions(tree):
            reads = any(
                isinstance(node, ast.Attribute) and node.attr == "PAID_BIDDING_ENABLED"
                for node in _own_nodes(fn)
            )
            if reads:
                readers.setdefault(path, []).append(fn.name)
                assert _refuses_unless_allowed(fn), (path, fn.name)
    assert readers == {
        "app/modules/bids/service.py": ["place_bid"],
        "app/modules/registrations/service.py": ["_join_once"],
    }

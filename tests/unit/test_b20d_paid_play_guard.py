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


def test_every_paid_call_in_app_passes_the_guard() -> None:
    """Plan D8: the services default to allowed (the tests call them directly), so every caller in `app/` must
    say it: each `BidCommand(…)` and each `registrations.join(…)` (the call that takes `may_retry=` and
    `acknowledge=`) passes `paid_play_allowed=`, and only the routers build them, from the settings."""
    commands: list[str] = []
    joins: list[str] = []
    for path, tree in _sources().items():
        for call in _calls(tree, "BidCommand"):
            commands.append(path)
            assert "paid_play_allowed" in _keywords(call), path
        for call in _calls(tree, "join"):
            if {"may_retry", "acknowledge"} <= _keywords(call):
                joins.append(path)
                assert "paid_play_allowed" in _keywords(call), path
    assert commands == ["app/modules/bids/router.py"]
    assert joins == ["app/modules/registrations/router.py"]
    for path in (*commands, *joins):
        source = (ROOT / path).read_text(encoding="utf-8")
        assert "paid_play_allowed=settings_of(request).paid_play_allowed" in source, path


def test_paid_readers_are_pinned() -> None:
    """A new paid path fails here until it takes the guard: the modules that read `PAID_BIDDING_ENABLED`
    (outside the flags themselves and `GET /config`, which reports the row, plan D2) and the ones that call
    `wallet.spend` (the only booking of `ENTRY_FEE_DEBIT` / `BID_DEBIT`) are the join and the bid, and both
    apply `paid_play_allowed`."""
    sources = _sources()
    readers = sorted(
        path
        for path in sources
        if "FlagKey.PAID_BIDDING_ENABLED" in (ROOT / path).read_text(encoding="utf-8")
        and not path.startswith(("app/modules/flags/", "app/modules/client_config/"))
    )
    spenders = sorted(
        path
        for path, tree in sources.items()
        if _calls(tree, "spend") and not path.startswith("app/modules/wallet/")
    )
    assert readers == PAID_PATHS
    assert spenders == PAID_PATHS
    for path in PAID_PATHS:
        source = (ROOT / path).read_text(encoding="utf-8")
        assert "not paid_play_allowed" in source or "not cmd.paid_play_allowed" in source, path

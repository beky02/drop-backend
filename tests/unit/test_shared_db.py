"""`app.shared.db` helpers that need no database: SQLSTATE extraction and the ADR-009 code pin."""

from __future__ import annotations

import importlib.util

from sqlalchemy.exc import DBAPIError

from app.shared.db import FLAG_OFF_SQLSTATE, sqlstate_of
from tests.conftest import ROOT


class _PgError(Exception):
    def __init__(self, sqlstate: str) -> None:
        super().__init__("pg")
        self.sqlstate = sqlstate


class _AdaptedError(Exception):
    """Like SQLAlchemy's asyncpg adapter error: no sqlstate of its own, the driver error as __cause__."""


def test_flag_off_sqlstate_pinned_to_migration() -> None:
    spec = importlib.util.spec_from_file_location(
        "m0002", ROOT / "migrations" / "versions" / "0002_auth_flags_tokens.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.FLAG_OFF_SQLSTATE == FLAG_OFF_SQLSTATE == "DRF01"
    assert f"ERRCODE = '{FLAG_OFF_SQLSTATE}'" in module.UPGRADE[0]


def test_sqlstate_of_walks_orig_and_cause() -> None:
    adapted = _AdaptedError("adapted")
    adapted.__cause__ = _PgError("DRF01")
    wrapped = DBAPIError("INSERT …", {}, adapted)
    assert sqlstate_of(wrapped) == "DRF01"
    assert sqlstate_of(_PgError("42501")) == "42501"


def test_sqlstate_of_none_and_cycles() -> None:
    assert sqlstate_of(ValueError("x")) is None
    a, b = Exception("a"), Exception("b")
    a.__cause__, b.__cause__ = b, a
    assert sqlstate_of(a) is None

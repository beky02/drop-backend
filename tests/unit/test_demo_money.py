"""B16a (plan §3.2–§3.3): where demo money is allowed, how much sign-up credits, and which database refusal is
demo money's (0001's TEST_CREDIT guard) and which isn't."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError

from app.core.money import BALANCE_CAP_SANTIM
from app.modules.wallet.repo import is_demo_money_refusal
from app.shared.config import Env, Settings


def _settings(**values: Any) -> Settings:
    return Settings(_env_file=None, **values)


@pytest.mark.parametrize(
    ("env", "allowed"), [("dev", True), ("test", True), ("staging", True), ("production", False)]
)
def test_demo_money_only_outside_production(env: Env, allowed: bool) -> None:
    settings = Settings.model_construct(drop_env=env, signup_test_credit_santim=100_000)
    assert settings.demo_money is allowed
    assert settings.signup_credit_santim == (100_000 if allowed else 0)


def test_signup_credit_defaults_to_the_cap_and_zero_turns_it_off() -> None:
    assert _settings().signup_test_credit_santim == BALANCE_CAP_SANTIM == 100_000
    assert _settings(signup_test_credit_santim=0).signup_credit_santim == 0


@pytest.mark.parametrize("amount", [-1, BALANCE_CAP_SANTIM + 1])
def test_signup_credit_bounded_by_the_cap(amount: int) -> None:
    """Above the cap every sign-up would be 409 BALANCE_CAP and make no account: refused at start-up."""
    with pytest.raises(ValidationError):
        _settings(signup_test_credit_santim=amount)


class _DriverError(Exception):
    def __init__(self, message: str, sqlstate: str) -> None:
        super().__init__(message)
        self.sqlstate = sqlstate


@pytest.mark.parametrize(
    ("message", "sqlstate", "refused"),
    [
        ("TEST_CREDIT is not allowed in env production", "23514", True),
        ("TEST_CREDIT is not allowed in env <unset>", "23514", True),
        ("a wallet starts at balance 0, version 0", "23514", False),  # another check_violation trigger
        ('new row violates check constraint "ledger_entries_amount_check"', "23514", False),
        ("TEST_CREDIT is not allowed in env production", "23505", False),  # not a check_violation
    ],
)
def test_only_the_guards_refusal_is_demo_moneys(message: str, sqlstate: str, refused: bool) -> None:
    exc = DBAPIError("INSERT INTO ledger_entries …", {}, _DriverError(message, sqlstate))
    assert is_demo_money_refusal(exc) is refused

"""core.limits: changing limits — lower now, raise after 24 h (B04 criterion 3, PRD §7.2, plan D2)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.core.limits import (
    DEFAULT_DAILY_LIMIT_SANTIM,
    DEFAULT_MONTHLY_LIMIT_SANTIM,
    MAX_DAILY_LIMIT_SANTIM,
    MAX_MONTHLY_LIMIT_SANTIM,
    RAISE_DELAY,
    LimitState,
    apply_limit_change,
    settle,
)
from app.core.money import Santim

S = Santim
T0 = datetime(2026, 11, 21, 8, 0, tzinfo=UTC)
MS = timedelta(milliseconds=1)


def state(daily: int = 30_000, monthly: int = 200_000, **pending: object) -> LimitState:
    return LimitState(S(daily), S(monthly), **pending)  # type: ignore[arg-type]


def test_defaults_are_the_maximums() -> None:
    assert (DEFAULT_DAILY_LIMIT_SANTIM, DEFAULT_MONTHLY_LIMIT_SANTIM) == (30_000, 200_000)
    assert (MAX_DAILY_LIMIT_SANTIM, MAX_MONTHLY_LIMIT_SANTIM) == (30_000, 200_000)
    assert timedelta(hours=24) == RAISE_DELAY


def test_lower_is_immediate() -> None:
    new = apply_limit_change(state(), T0, daily=S(10_000))
    assert new == state(10_000)


def test_equal_is_a_no_op_lower() -> None:
    assert apply_limit_change(state(), T0, daily=S(30_000)) == state()


def test_raise_is_pending_for_24h() -> None:
    new = apply_limit_change(state(10_000), T0, daily=S(20_000))
    assert new == state(10_000, pending_daily=S(20_000), pending_effective_at=T0 + RAISE_DELAY)
    assert settle(new, T0 + RAISE_DELAY - MS) == new  # not yet
    assert settle(new, T0 + RAISE_DELAY) == state(20_000)  # exactly 24 h later it applies


def test_lower_cancels_that_dimensions_pending_raise_only() -> None:
    pending = apply_limit_change(state(10_000, 100_000), T0, daily=S(20_000), monthly=S(150_000))
    new = apply_limit_change(pending, T0 + timedelta(hours=1), daily=S(5_000))
    assert new == state(5_000, 100_000, pending_monthly=S(150_000), pending_effective_at=T0 + RAISE_DELAY)


def test_lower_to_cancel_everything_clears_the_timer() -> None:
    pending = apply_limit_change(state(10_000), T0, daily=S(20_000))
    assert apply_limit_change(pending, T0 + timedelta(hours=1), daily=S(10_000)) == state(10_000)


def test_matured_raise_is_folded_in_first() -> None:
    pending = apply_limit_change(state(10_000), T0, daily=S(20_000))
    later = T0 + RAISE_DELAY + timedelta(hours=1)
    new = apply_limit_change(pending, later, monthly=S(100_000))
    assert new == state(20_000, 100_000)


def test_a_new_raise_restarts_the_shared_timer() -> None:
    pending = apply_limit_change(state(10_000, 100_000), T0, daily=S(20_000))
    t1 = T0 + timedelta(hours=10)
    new = apply_limit_change(pending, t1, monthly=S(150_000))
    assert new == state(
        10_000,
        100_000,
        pending_daily=S(20_000),
        pending_monthly=S(150_000),
        pending_effective_at=t1 + RAISE_DELAY,
    )


def test_raise_at_or_below_existing_pending_keeps_the_time() -> None:
    pending = apply_limit_change(state(10_000), T0, daily=S(25_000))
    t1 = T0 + timedelta(hours=10)
    smaller = apply_limit_change(pending, t1, daily=S(20_000))
    assert smaller == state(10_000, pending_daily=S(20_000), pending_effective_at=T0 + RAISE_DELAY)
    same = apply_limit_change(pending, t1, daily=S(25_000))
    assert same == pending
    bigger = apply_limit_change(pending, t1, daily=S(30_000))
    assert bigger.pending_effective_at == t1 + RAISE_DELAY


@pytest.mark.parametrize(
    ("kwargs", "exc"),
    [
        ({}, ValueError),  # nothing to change
        ({"daily": S(30_001)}, ValueError),  # above the maximum
        ({"monthly": S(200_001)}, ValueError),
        ({"daily": S(-1)}, ValueError),
        ({"daily": 100.0}, TypeError),
        ({"monthly": True}, TypeError),
    ],
)
def test_rejects(kwargs: dict[str, object], exc: type[Exception]) -> None:
    with pytest.raises(exc):
        apply_limit_change(state(), T0, **kwargs)  # type: ignore[arg-type]


def test_requires_aware_now() -> None:
    with pytest.raises(ValueError):
        apply_limit_change(state(), T0.replace(tzinfo=None), daily=S(1))
    with pytest.raises(ValueError):
        settle(state(), T0.replace(tzinfo=None))


def test_state_validates_itself() -> None:
    with pytest.raises(ValueError):
        state(10_000, pending_daily=S(20_000))  # pending without a time
    with pytest.raises(ValueError):
        state(10_000, pending_effective_at=T0)  # time without a pending value
    with pytest.raises(TypeError):
        LimitState(10_000.0, S(1))  # type: ignore[arg-type]

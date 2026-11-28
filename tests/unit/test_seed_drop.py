"""B27b: `make seed-drop`'s argument, its cost per call and its output (`tools/seed_drop.py`).

The drops themselves, the refusals on a real database and the invariants are in
`tests/integration/test_b27b_dev_data.py`."""

from __future__ import annotations

import argparse
import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from tools.seed import ENTRY_FEE, LADDER
from tools.seed_drop import (
    FreshDrop,
    SeedDropSummary,
    call_cost,
    minutes_arg,
    seed_drop,
    stop_hint,
    summary_lines,
)


@pytest.mark.parametrize(("value", "minutes"), [("1", 1), ("5", 5), ("90", 90)])
def test_minutes_is_a_positive_int(value: str, minutes: int) -> None:
    assert minutes_arg(value) == minutes


@pytest.mark.parametrize("value", ["0", "-3", "five", "1.5", "", " "])
def test_minutes_refuses_zero_and_non_numbers(value: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError, match="MINUTES"):
        minutes_arg(value)


def test_call_cost_is_the_entry_fee_and_a_first_bid() -> None:
    assert call_cost() == ENTRY_FEE + LADDER[0] == 1200


@pytest.mark.parametrize("env", ["staging", "production"])
async def test_seed_drop_refuses_outside_dev_test_before_connecting(env: str) -> None:
    engine = create_async_engine("postgresql+asyncpg://nobody:secret@203.0.113.1:1/none")
    with pytest.raises(RuntimeError, match="refuses"):
        await seed_drop(engine, env=env)
    await engine.dispose()


@pytest.mark.parametrize("minutes", [0, -1, True])
async def test_seed_drop_refuses_bad_minutes(minutes: int) -> None:
    engine = create_async_engine("postgresql+asyncpg://nobody:secret@203.0.113.1:1/none")
    with pytest.raises(ValueError, match="minutes"):
        await seed_drop(engine, env="test", minutes=minutes)
    await engine.dispose()


def test_summary_lines_hold_nothing_personal() -> None:
    now = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)
    summary = SeedDropSummary(
        now=now,
        seeded=True,
        scheduled=FreshDrop(uuid.uuid4(), "DR-7K2Q9", "SCHEDULED", now + timedelta(minutes=5), None),
        live=FreshDrop(
            uuid.uuid4(), "DR-3M8XA", "LIVE", now - timedelta(minutes=1), now + timedelta(seconds=280)
        ),
    )
    lines = summary_lines(summary)
    out = "\n".join(lines)
    assert "DR-7K2Q9" in out and "DR-3M8XA" in out
    assert str(summary.scheduled.id) in out and str(summary.live.id) in out
    assert (now + timedelta(seconds=280)).isoformat() in out
    assert not re.search(r"\+?251\s?9|Seed_|msisdn|token|key", out, re.IGNORECASE)


@pytest.mark.parametrize(
    ("code", "hint"),
    [
        ("LIMIT_REACHED_DAILY", "try tomorrow"),
        ("LIMIT_REACHED_MONTHLY", "next month"),
        ("BALANCE_CAP", "at the cap"),
        ("SOMETHING_ELSE", "see the error code"),
    ],
)
def test_stop_hint_follows_the_code(code: str, hint: str) -> None:
    """Ledger-money review: the hint matches why the call stopped, and says the flag stays ON."""
    line = stop_hint(code)
    assert hint in line and "no drops were written" in line and "PAID_BIDDING_ENABLED is ON" in line

"""contracts/golden/phase_cases.csv: phase index and reset length by elapsed ms (TDD §5.1)."""

from __future__ import annotations

import ast

import pytest

from app.core.clock import DEFAULT_PHASES, Phase, phase_index, reset_seconds
from tests.golden._golden import comment_value, params

NAME = "phase_cases.csv"


def test_declared_phases_are_the_core_defaults() -> None:
    raw: list[tuple[int, int]] = ast.literal_eval(comment_value(NAME, "phases"))
    assert tuple(Phase(int(f), int(r)) for f, r in raw) == DEFAULT_PHASES  # B26a: five, Last call last


@pytest.mark.parametrize("row", params(NAME, "elapsed_ms"))
def test_phase_case(row: dict[str, str]) -> None:
    elapsed = int(row["elapsed_ms"])
    assert phase_index(elapsed, DEFAULT_PHASES) == int(row["expected_phase_index"])
    assert reset_seconds(elapsed, DEFAULT_PHASES) == int(row["expected_reset_s"])

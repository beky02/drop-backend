"""contracts/golden/clock_cases.csv: deadline after an accepted bid (TDD §5.1)."""

from __future__ import annotations

import ast

import pytest

from app.core.clock import DEFAULT_MAX_DURATION_S, DEFAULT_PHASES, Phase, new_deadline
from tests.golden._golden import comment_value, params

NAME = "clock_cases.csv"


def _declared_phases() -> tuple[Phase, ...]:
    raw: list[tuple[int, int]] = ast.literal_eval(comment_value(NAME, "phases"))
    return tuple(Phase(int(f), int(r)) for f, r in raw)


PHASES = _declared_phases()
MAX_DURATION_S = int(comment_value(NAME, "max_duration_s"))


def test_declared_parameters_are_the_core_defaults() -> None:
    assert PHASES == DEFAULT_PHASES
    assert MAX_DURATION_S == DEFAULT_MAX_DURATION_S


@pytest.mark.parametrize("row", params(NAME, "case"))
def test_clock_case(row: dict[str, str]) -> None:
    reset_s, deadline = new_deadline(
        int(row["started_at_ms"]),
        int(row["paused_total_ms"]),
        int(row["current_deadline_ms"]),
        int(row["now_ms"]),
        PHASES,
        MAX_DURATION_S,
    )
    assert reset_s == int(row["expected_reset_s"])
    assert deadline == int(row["expected_new_deadline_ms"])

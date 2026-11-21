"""contracts/golden/resume_cases.csv: the deadline and pause total when a paused drop resumes (TDD §5.3, B07)."""

from __future__ import annotations

import ast

import pytest

from app.core.clock import DEFAULT_MAX_DURATION_S, DEFAULT_PHASES, Phase, resume_deadline
from tests.golden._golden import comment_value, params

NAME = "resume_cases.csv"


def _declared_phases() -> tuple[Phase, ...]:
    raw: list[tuple[int, int]] = ast.literal_eval(comment_value(NAME, "phases"))
    return tuple(Phase(int(f), int(r)) for f, r in raw)


PHASES = _declared_phases()
MAX_DURATION_S = int(comment_value(NAME, "max_duration_s").rstrip(";"))


def test_declared_parameters_are_the_core_defaults() -> None:
    assert PHASES == DEFAULT_PHASES
    assert MAX_DURATION_S == DEFAULT_MAX_DURATION_S


@pytest.mark.parametrize("row", params(NAME, "case"))
def test_resume_case(row: dict[str, str]) -> None:
    total, deadline = resume_deadline(
        int(row["started_at_ms"]),
        int(row["paused_total_ms"]),
        int(row["paused_at_ms"]),
        int(row["deadline_at_ms"]),
        int(row["now_ms"]),
        PHASES,
        MAX_DURATION_S,
    )
    assert total == int(row["expected_paused_total_ms"])
    assert deadline == int(row["expected_deadline_ms"])

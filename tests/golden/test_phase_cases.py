"""contracts/golden/phase_cases.csv: phase index and reset length by elapsed ms (TDD §5.1)."""

from __future__ import annotations

import pytest

from app.core.clock import DEFAULT_PHASES, phase_index, reset_seconds
from tests.golden._golden import params


@pytest.mark.parametrize("row", params("phase_cases.csv", "elapsed_ms"))
def test_phase_case(row: dict[str, str]) -> None:
    elapsed = int(row["elapsed_ms"])
    assert phase_index(elapsed, DEFAULT_PHASES) == int(row["expected_phase_index"])
    assert reset_seconds(elapsed, DEFAULT_PHASES) == int(row["expected_reset_s"])

"""Every golden CSV has a parametrized test module, and none is empty.

An empty `parametrize` makes pytest *skip*, which would let a truncated CSV pass silently.
"""

from __future__ import annotations

from pathlib import Path

from tests.golden._golden import GOLDEN, rows

HERE = Path(__file__).resolve().parent
CSVS = sorted(GOLDEN.glob("*.csv"))


def test_all_eight_golden_files_present() -> None:
    # B07 added resume_cases.csv; B09g removed refund_alloc; B11 added daily_root_cases.csv
    assert len(CSVS) == 8, [p.name for p in CSVS]


def test_every_golden_csv_has_a_test_module() -> None:
    missing = [p.name for p in CSVS if not (HERE / f"test_{p.stem}.py").is_file()]
    assert missing == []


def test_every_golden_csv_has_rows() -> None:
    empty = [p.name for p in CSVS if not rows(p.name)]
    assert empty == []

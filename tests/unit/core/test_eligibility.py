"""core.eligibility: 18+ only (PRD §7.2, plan D1)."""

from __future__ import annotations

from datetime import date

import pytest

from app.core.eligibility import MIN_AGE, age_gate, age_on, is_adult


def test_age_on_birthday_boundaries() -> None:
    dob = date(2008, 11, 21)
    assert age_on(dob, date(2026, 11, 20)) == 17
    assert age_on(dob, date(2026, 11, 21)) == 18
    assert is_adult(dob, date(2026, 11, 21))
    assert not is_adult(dob, date(2026, 11, 20))


def test_feb_29_birthday_turns_18_on_march_1_in_common_years() -> None:
    dob = date(2008, 2, 29)
    assert not is_adult(dob, date(2026, 2, 28))
    assert is_adult(dob, date(2026, 3, 1))
    assert is_adult(date(2004, 2, 29), date(2022, 3, 1))


def test_age_gate() -> None:
    today = date(2026, 11, 21)
    assert MIN_AGE == 18
    assert age_gate(date(1990, 1, 1), 1, today) == "OK"  # DOB decides when present, whatever the level
    assert age_gate(date(2010, 1, 1), 3, today) == "UNDERAGE"
    assert age_gate(None, 2, today) == "OK"  # self-declaration + Level 2
    assert age_gate(None, 3, today) == "OK"
    assert age_gate(None, 1, today) == "NEEDS_LEVEL_2"
    assert age_gate(None, 0, today) == "NEEDS_LEVEL_2"


def test_future_dob_is_underage() -> None:
    assert age_gate(date(2030, 1, 1), 2, date(2026, 11, 21)) == "UNDERAGE"


@pytest.mark.parametrize("level", [True, 2.0, "2"])
def test_kyc_level_must_be_int(level: object) -> None:
    with pytest.raises(TypeError):
        age_gate(None, level, date(2026, 11, 21))  # type: ignore[arg-type]


def test_kyc_level_non_negative() -> None:
    with pytest.raises(ValueError):
        age_gate(None, -1, date(2026, 11, 21))

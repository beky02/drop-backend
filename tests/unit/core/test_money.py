from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.money import SANTIM_PER_ETB, Santim, etb, format_etb


def test_etb_converts_to_santim() -> None:
    assert SANTIM_PER_ETB == 100
    assert etb(10) == 1000
    assert etb(0) == 0
    assert etb(-5) == -500


@pytest.mark.parametrize("bad", [1.5, True, Decimal("1"), "1"])
def test_etb_rejects_non_int(bad: object) -> None:
    with pytest.raises(TypeError):
        etb(bad)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("santim", "text"),
    [
        (125_000, "ETB 1,250"),
        (1_250, "ETB 12.50"),
        (5, "ETB 0.05"),
        (0, "ETB 0"),
        (200, "ETB 2"),
        (16_800, "ETB 168"),
        (123_456_789, "ETB 1,234,567.89"),
        (-500, "-ETB 5"),
        (-1, "-ETB 0.01"),
    ],
)
def test_format_etb(santim: int, text: str) -> None:
    assert format_etb(Santim(santim)) == text


@pytest.mark.parametrize("bad", [12.5, False, Decimal("12.50")])
def test_format_etb_rejects_non_int(bad: object) -> None:
    with pytest.raises(TypeError):
        format_etb(bad)  # type: ignore[arg-type]


def test_balance_cap_constants() -> None:
    from app.core.money import BALANCE_CAP_SANTIM, BALANCE_HARD_CEILING_SANTIM

    assert etb(1000) == BALANCE_CAP_SANTIM
    assert etb(2000) == BALANCE_HARD_CEILING_SANTIM

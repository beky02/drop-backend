"""`core.reports` (B11): report ratios from integers (no float or Decimal on money)."""

from __future__ import annotations

import pytest

from app.core.reports import funding_ratio_x10000, share_bp, top_share_bp


@pytest.mark.parametrize(
    ("part", "whole", "expected"),
    [
        (0, 0, 0),
        (5, 0, 0),
        (0, 7, 0),
        (1, 3, 3333),
        (2, 3, 6667),
        (1, 8, 1250),
        (1, 20_000, 1),
        (1, 20_001, 0),
    ],
)
def test_share_bp_rounds_half_up(part: int, whole: int, expected: int) -> None:
    assert share_bp(part, whole) == expected


def test_share_bp_refuses_negatives_and_non_ints() -> None:
    with pytest.raises(ValueError):
        share_bp(-1, 3)
    with pytest.raises(ValueError):
        share_bp(4, 3)
    with pytest.raises(TypeError):
        share_bp(1.0, 3)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        share_bp(True, 3)


@pytest.mark.parametrize(
    ("fees", "cost", "expected"),
    [(0, 100, 0), (109_995, 100_000, 11_000), (109_994, 100_000, 10_999), (1, 3, 3333), (2, 3, 6667)],
)
def test_funding_ratio_half_up(fees: int, cost: int, expected: int) -> None:
    assert funding_ratio_x10000(fees, cost) == expected


def test_funding_ratio_needs_a_cost() -> None:
    with pytest.raises(ValueError):
        funding_ratio_x10000(1, 0)
    with pytest.raises(ValueError):
        funding_ratio_x10000(-1, 10)


def test_top_share_empty() -> None:
    assert top_share_bp([], 5) == (0, 0)


def test_top_share_one_spender_is_everything() -> None:
    assert top_share_bp([700], 1) == (1, 10_000)


def test_top_share_ceil_of_the_count() -> None:
    spends = [100] * 99 + [10_000]  # 100 spenders: top 1 % = 1, top 5 % = 5
    assert top_share_bp(spends, 1) == (1, share_bp(10_000, 19_900))
    assert top_share_bp(spends, 5) == (5, share_bp(10_400, 19_900))
    assert top_share_bp([1, 1, 1], 5) == (1, 3333)  # ceil(3 × 5 %) = 1


def test_top_share_order_does_not_matter() -> None:
    assert top_share_bp([3, 1, 2, 9, 4], 20) == top_share_bp([9, 4, 3, 2, 1], 20) == (1, share_bp(9, 19))


@pytest.mark.parametrize("bad", [[0], [-5], [1.5], [True]], ids=["zero", "negative", "float", "bool"])
def test_top_share_spends_are_positive_ints(bad: list[object]) -> None:
    with pytest.raises((TypeError, ValueError)):
        top_share_bp(bad, 5)  # type: ignore[arg-type]


@pytest.mark.parametrize("percent", [0, 101, -1])
def test_top_share_percent_range(percent: int) -> None:
    with pytest.raises(ValueError):
        top_share_bp([1], percent)

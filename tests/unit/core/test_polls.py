"""B34: the poll rules in `app.core.polls` (spec criterion 1: percentages that add to 100; B34a plan D3, D5;
B34b plan D5: why a vote is refused)."""

from __future__ import annotations

import pytest

from app.core.polls import (
    MAX_OPTIONS,
    MIN_OPTIONS,
    is_current,
    percents,
    status_at,
    vote_refusal,
)

T0 = 1_764_608_400_000
HOUR = 3_600_000


@pytest.mark.parametrize(
    ("counts", "expected"),
    [
        ((0, 0), (0, 0)),  # no votes: every share 0
        ((0, 0, 0, 0, 0, 0), (0, 0, 0, 0, 0, 0)),
        ((1, 0), (100, 0)),
        ((1, 1), (50, 50)),
        ((1, 1, 1), (34, 33, 33)),  # equal remainders: the earlier option first
        ((1, 2), (33, 67)),  # 33.33 / 66.67: the larger remainder gets the point
        ((2, 1), (67, 33)),
        ((1, 1, 1, 1, 1, 1), (17, 17, 17, 17, 16, 16)),
        ((949, 31, 20), (95, 3, 2)),  # 94.9 / 3.1 / 2.0
        ((2318, 0, 0), (100, 0, 0)),
        ((5, 5, 0), (50, 50, 0)),
        ((1, 0, 1, 0, 1), (34, 0, 33, 0, 33)),  # a zero never takes a point
    ],
)
def test_percents_add_to_100_by_largest_remainder(counts: tuple[int, ...], expected: tuple[int, ...]) -> None:
    assert percents(counts) == expected


def test_a_tie_on_the_remainder_goes_to_the_larger_count_then_the_earlier_option() -> None:
    # 7 / 3 / 3 of 13: 53.85, 23.08, 23.08 → floors 53, 23, 23 (99); the largest remainder (.85) gets the
    # point
    assert percents((7, 3, 3)) == (54, 23, 23)
    # 1 / 3 / 196 of 200: 0.5, 1.5, 98 → floors 0, 1, 98 (99); remainders .5 and .5: the larger count wins
    assert percents((1, 3, 196)) == (0, 2, 98)
    # 1 / 1 / 1 / 0: remainders and counts equal among the three ones: the earliest gets the point
    assert percents((1, 1, 1, 0)) == (34, 33, 33, 0)


@pytest.mark.parametrize("counts", [(), (1,)])
def test_percents_needs_two_to_six_options(counts: tuple[int, ...]) -> None:
    with pytest.raises(ValueError, match="options"):
        percents(counts)


def test_percents_takes_at_most_six_options() -> None:
    assert MIN_OPTIONS == 2 and MAX_OPTIONS == 6
    with pytest.raises(ValueError, match="options"):
        percents((1,) * (MAX_OPTIONS + 1))


@pytest.mark.parametrize("bad", [-1, 1.0, True, None])
def test_percents_takes_whole_non_negative_counts(bad: object) -> None:
    with pytest.raises((TypeError, ValueError)):
        percents((1, bad))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("status", "now", "expected"),
    [
        ("DRAFT", T0, "DRAFT"),
        ("DRAFT", T0 + 2 * HOUR, "DRAFT"),  # a DRAFT past its end stays a DRAFT (it can't be opened)
        ("OPEN", T0, "OPEN"),
        ("OPEN", T0 + HOUR - 1, "OPEN"),
        ("OPEN", T0 + HOUR, "CLOSED"),  # at `ends_at` it is closed (D5: no job)
        ("OPEN", T0 + 2 * HOUR, "CLOSED"),
        ("CLOSED", T0, "CLOSED"),
    ],
)
def test_status_at_closes_an_open_poll_at_its_end(status: str, now: int, expected: str) -> None:
    assert status_at(status, ends_at_ms=T0 + HOUR, now_ms=now) == expected  # type: ignore[arg-type]


def test_is_current_is_an_open_poll_inside_its_times() -> None:
    times = {"opens_at_ms": T0, "ends_at_ms": T0 + HOUR}
    assert is_current("OPEN", **times, now_ms=T0)  # from its opening
    assert is_current("OPEN", **times, now_ms=T0 + HOUR - 1)
    assert not is_current("OPEN", **times, now_ms=T0 - 1)  # opened ahead of its time: not shown yet
    assert not is_current("OPEN", **times, now_ms=T0 + HOUR)  # from its end
    assert not is_current("DRAFT", **times, now_ms=T0)
    assert not is_current("CLOSED", **times, now_ms=T0)
    with pytest.raises(TypeError):
        is_current("OPEN", opens_at_ms=float(T0), ends_at_ms=T0 + HOUR, now_ms=T0)  # type: ignore[arg-type]


def test_status_at_refuses_an_unknown_status() -> None:
    with pytest.raises(ValueError, match="status"):
        status_at("PAUSED", ends_at_ms=T0, now_ms=T0)  # type: ignore[arg-type]


# ------------------------------------------------------------------ B34b plan D5: why a vote is refused
TIMES = {"opens_at_ms": T0, "ends_at_ms": T0 + HOUR}


@pytest.mark.parametrize(
    ("status", "opened", "now", "expected"),
    [
        ("DRAFT", False, T0, "NOT_FOUND"),  # never shown to players
        ("DRAFT", False, T0 - HOUR, "NOT_FOUND"),
        ("DRAFT", False, T0 + 2 * HOUR, "NOT_FOUND"),  # a DRAFT past its end: still never shown
        ("CLOSED", False, T0, "NOT_FOUND"),  # a DRAFT set aside without opening: never shown
        ("CLOSED", False, T0 + 2 * HOUR, "NOT_FOUND"),
        ("CLOSED", True, T0, "POLL_CLOSED"),  # closed early by staff
        ("CLOSED", True, T0 - 1, "POLL_CLOSED"),  # opened ahead of its time, then closed: over
        ("CLOSED", True, T0 + 2 * HOUR, "POLL_CLOSED"),
        ("OPEN", True, T0 + HOUR, "POLL_CLOSED"),  # at `ends_at`: over (no job)
        ("OPEN", True, T0 + 2 * HOUR, "POLL_CLOSED"),
        ("OPEN", True, T0 - 1, "NOT_FOUND"),  # opened ahead of its `opens_at`: not shown yet
        ("OPEN", True, T0 - HOUR, "NOT_FOUND"),
        ("OPEN", True, T0, None),  # from its opening
        ("OPEN", True, T0 + HOUR - 1, None),  # until before its end
    ],
)
def test_vote_refusal(status: str, opened: bool, now: int, expected: str | None) -> None:
    assert vote_refusal(status, opened=opened, **TIMES, now_ms=now) == expected  # type: ignore[arg-type]


@pytest.mark.parametrize(("status", "opened"), [("DRAFT", True), ("OPEN", False)])
def test_vote_refusal_refuses_a_status_that_contradicts_its_opening(status: str, opened: bool) -> None:
    """0026's CHECKs pair a status with `opened_at`: a DRAFT never has it, an OPEN poll always does."""
    with pytest.raises(ValueError, match="opened"):
        vote_refusal(status, opened=opened, **TIMES, now_ms=T0)  # type: ignore[arg-type]


def test_vote_refusal_takes_exact_ints_and_known_statuses() -> None:
    with pytest.raises(ValueError, match="status"):
        vote_refusal("PAUSED", opened=True, **TIMES, now_ms=T0)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        vote_refusal("OPEN", opened=True, opens_at_ms=T0, ends_at_ms=T0 + HOUR, now_ms=float(T0))  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        vote_refusal("OPEN", opened=True, opens_at_ms=True, ends_at_ms=T0 + HOUR, now_ms=T0)
    with pytest.raises(TypeError):
        vote_refusal("OPEN", opened=1, **TIMES, now_ms=T0)  # type: ignore[arg-type]

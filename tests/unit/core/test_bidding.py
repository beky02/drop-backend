"""`app.core.bidding`: the bid decision order of TDD §5.2 (B06), pure."""

from __future__ import annotations

import itertools
from typing import Any

import pytest

from app.core.bidding import (
    FINAL_STATUSES,
    BidSlot,
    check_drop,
    check_member,
    is_final,
    late_by_ms,
)
from app.core.fees import DEFAULT_LADDER_SANTIM
from app.core.money import Santim

LADDER = DEFAULT_LADDER_SANTIM
T = 1_800_000_000_000  # a deadline, epoch ms

ALL_STATUSES = (
    "DRAFT",
    "SCHEDULED",
    "POSTPONED",
    "LIVE",
    "PAUSED",
    "CLOSED",
    "AWARDED",
    "NO_WINNER",
    "FULFILLED",
    "FORFEITED",
    "CANCELLED",
)


# ------------------------------------------------------------------ the drop (under its lock)
def test_live_before_deadline_not_leader_ok() -> None:
    assert check_drop("LIVE", T - 1, T, leader_is_me=False) == "OK"


@pytest.mark.parametrize("status", [s for s in ALL_STATUSES if s != "LIVE"])
def test_not_live(status: str) -> None:
    # status first: a closed drop is NOT_LIVE even when the clock and leader would also reject
    assert check_drop(status, T + 5, T, leader_is_me=True) == "NOT_LIVE"
    assert check_drop(status, T - 5, None, leader_is_me=False) == "NOT_LIVE"


@pytest.mark.parametrize("now", [T, T + 1, T + 60_000])
def test_too_late_at_or_after_the_deadline(now: int) -> None:
    assert check_drop("LIVE", now, T, leader_is_me=False) == "TOO_LATE"


def test_too_late_before_already_leading() -> None:
    assert check_drop("LIVE", T, T, leader_is_me=True) == "TOO_LATE"


def test_already_leading() -> None:
    assert check_drop("LIVE", T - 1, T, leader_is_me=True) == "ALREADY_LEADING"


def test_live_without_deadline_is_a_bug() -> None:
    with pytest.raises(ValueError, match="deadline"):
        check_drop("LIVE", T, None, leader_is_me=False)


def test_check_drop_requires_int_times() -> None:
    with pytest.raises(TypeError):
        check_drop("LIVE", float(T), T, leader_is_me=False)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        check_drop("LIVE", T, float(T), leader_is_me=False)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        check_drop("LIVE", T - 1, T, leader_is_me=1)  # type: ignore[arg-type]


# ------------------------------------------------------------------ late by
def test_late_by_ms() -> None:
    assert late_by_ms(T, T) == 0
    assert late_by_ms(T + 437, T) == 437


def test_late_by_ms_before_the_deadline_is_a_bug() -> None:
    with pytest.raises(ValueError, match="not late"):
        late_by_ms(T - 1, T)


# ------------------------------------------------------------------ the member (under the registration lock)
def test_first_bid_slot() -> None:
    assert check_member(True, 0, LADDER, 1) == BidSlot(1, Santim(200))


def test_slot_fee_is_the_ladder_fee() -> None:
    for used in range(len(LADDER)):
        assert check_member(True, used, LADDER, used + 1) == BidSlot(used + 1, LADDER[used])


def test_not_registered_first() -> None:
    assert check_member(False, 10, LADDER, 3) == "NOT_REGISTERED"
    assert check_member(False, 0, LADDER, 1) == "NOT_REGISTERED"


def test_no_bids_left_before_fee_changed() -> None:
    assert check_member(True, 10, LADDER, 10) == "NO_BIDS_LEFT"
    assert check_member(True, 10, LADDER, 1) == "NO_BIDS_LEFT"


def test_no_bids_left_on_a_short_ladder() -> None:
    short = (Santim(200), Santim(300), Santim(500))
    assert check_member(True, 3, short, 4) == "NO_BIDS_LEFT"
    assert check_member(True, 3, short, 3) == "NO_BIDS_LEFT"
    assert check_member(True, 2, short, 3) == BidSlot(3, Santim(500))


@pytest.mark.parametrize(("used", "expected"), [(0, 2), (2, 2), (2, 4), (5, 1), (9, 10 - 2)])
def test_fee_changed_when_the_ui_showed_another_number(used: int, expected: int) -> None:
    assert check_member(True, used, LADDER, expected) == "FEE_CHANGED"


def test_check_member_validates_inputs() -> None:
    with pytest.raises(TypeError):
        check_member(True, 0, LADDER, 1.0)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        check_member(1, 0, LADDER, 1)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="bids_used"):
        check_member(True, 11, LADDER, 1)
    with pytest.raises(ValueError, match="ladder"):
        check_member(True, 0, (), 1)


@pytest.mark.parametrize("expected", [0, 11, -1])
def test_expected_bid_number_out_of_range(expected: int) -> None:
    with pytest.raises(ValueError, match="expected_bid_number"):
        check_member(True, 0, LADDER, expected)


def test_every_pair_of_failures_answers_the_earlier_code() -> None:
    """The order of TDD §5.2: NOT_REGISTERED → NO_BIDS_LEFT → FEE_CHANGED."""
    cases: dict[str, dict[str, Any]] = {
        "NOT_REGISTERED": {"registered": False},
        "NO_BIDS_LEFT": {"bids_used": 10},
        "FEE_CHANGED": {"expected": 1},
    }
    order = list(cases)
    for a, b in itertools.combinations(order, 2):
        args: dict[str, Any] = {"registered": True, "bids_used": 3, "expected": 4} | cases[a] | cases[b]
        got = check_member(args["registered"], args["bids_used"], LADDER, args["expected"])
        assert got == a, (a, b, got)


# ------------------------------------------------------------------ final statuses
def test_final_statuses_never_go_live_again() -> None:
    after_close = {"CLOSED", "AWARDED", "NO_WINNER", "FULFILLED", "FORFEITED", "CANCELLED"}
    assert frozenset(after_close) == FINAL_STATUSES
    for s in ALL_STATUSES:
        assert is_final(s) is (s in FINAL_STATUSES)
    # these can (still) become LIVE: start, resume. POSTPONED stays POSTPONED (B05 D14: a reschedule is a new
    # drop), but it is left out to be safe: the status cache only needs the statuses after a close
    assert not any(is_final(s) for s in ("DRAFT", "SCHEDULED", "POSTPONED", "LIVE", "PAUSED"))

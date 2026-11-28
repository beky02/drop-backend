"""B21d: the bid chain's deadline in force across a pause (`invariants.service`), without a database.

`_deadline_in_force` is the rule; `_pair_resumes` reads a drop's resumes from its pause and resume audit rows.
Random honest histories are in `tests/property/test_b21d_bid_chain_props.py`; the database runs in
`tests/integration/test_b15_clock_step.py` (B21d's section).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.core.hashchain import iso_ms
from app.modules.invariants.service import _deadline_in_force, _pair_resumes

T = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
S = timedelta(seconds=1)


def test_no_resume_keeps_the_previous_deadline() -> None:
    assert _deadline_in_force(T + 300 * S, T, T + 10 * S, ()) == T + 300 * S


def test_a_resume_between_the_bids_sets_the_deadline() -> None:
    assert _deadline_in_force(T + 300 * S, T, T + 601 * S, [(T + 600 * S, T + 900 * S)]) == T + 900 * S


def test_both_ends_are_inclusive() -> None:
    assert _deadline_in_force(T + 300 * S, T, T + 9 * S, [(T, T + 400 * S)]) == T + 400 * S
    assert _deadline_in_force(T + 300 * S, T, T + 9 * S, [(T + 9 * S, T + 500 * S)]) == T + 500 * S


def test_resumes_outside_the_gap_extend_nothing() -> None:
    resumes = [(T - S, T + 900 * S), (T + 10 * S, T + 900 * S)]
    assert _deadline_in_force(T + 300 * S, T, T + 9 * S, resumes) == T + 300 * S


def test_the_larger_deadline_wins() -> None:
    """Two pauses between the bids: the later resume's deadline; never below the previous bid's."""
    resumes = [(T + 100 * S, T + 700 * S), (T + 800 * S, T + 1200 * S)]
    assert _deadline_in_force(T + 300 * S, T, T + 801 * S, resumes) == T + 1200 * S
    assert _deadline_in_force(T + 300 * S, T, T + 9 * S, [(T + 5 * S, T + 200 * S)]) == T + 300 * S


def _paused(drop: str, at: object) -> tuple[Any, ...]:
    return (drop, "drop.paused", iso_ms(at) if isinstance(at, datetime) else at, None, None)


def _resumed(drop: str, paused_ms: object, deadline: object) -> tuple[Any, ...]:
    return (drop, "drop.resumed", None, paused_ms, deadline)


def test_a_resume_is_its_pause_plus_its_pause_length() -> None:
    found = _pair_resumes(
        [
            _paused("d1", T),
            _resumed("d1", "599000", iso_ms(T + 900 * S)),
            _paused("d1", T + 1000 * S),
            _resumed("d1", "2000", iso_ms(T + 1300 * S)),
            _paused("d2", T),  # still paused (or cancelled while paused): no resume
        ]
    )
    assert found == {"d1": [(T + 599 * S, T + 900 * S), (T + 1002 * S, T + 1300 * S)]}


@pytest.mark.parametrize(
    ("rows", "why"),
    [
        ([_resumed("d1", "1000", iso_ms(T))], "no pause before it"),
        ([_paused("d2", T), _resumed("d1", "1000", iso_ms(T))], "another drop's pause"),
        ([_paused("d1", T), _resumed("d1", None, iso_ms(T))], "no pausedMs"),
        ([_paused("d1", T), _resumed("d1", "1000", None)], "no deadlineAt"),
        ([_paused("d1", T), _resumed("d1", "1.5", iso_ms(T))], "a fractional pausedMs"),
        ([_paused("d1", T), _resumed("d1", "1000", "soon")], "a deadline that isn't a time"),
        ([_paused("d1", T), _resumed("d1", "1000", "2026-11-28T12:05:00")], "a naive deadline"),
        ([_paused("d1", None), _resumed("d1", "1000", iso_ms(T))], "a pause without a time"),
        ([_paused("d1", "2026-11-28T12:00:00"), _resumed("d1", "1000", iso_ms(T))], "a naive pause"),
        ([_paused("d1", T), _resumed("d1", "1" * 30, iso_ms(T))], "a pausedMs out of range"),
        ([_paused("d1", "9999-12-31T23:59:59.999Z"), _resumed("d1", "1000", iso_ms(T))], "past datetime.max"),
    ],
)
def test_an_unreadable_resume_extends_nothing(rows: list[tuple[Any, ...]], why: str) -> None:
    """Concurrency-clock MINOR 2: never an exception (the whole nightly report would be lost), never an
    extension."""
    assert _pair_resumes(rows).get("d1", []) == [], why

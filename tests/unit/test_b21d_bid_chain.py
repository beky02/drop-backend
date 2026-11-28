"""B21d: the bid chain's deadline in force across a pause (`invariants.service`), without a database.

`_deadline_in_force` is the rule; `_resumes` reads a drop's resumes from its pause and resume audit rows. The
database runs are in `tests/integration/test_b15_clock_step.py` (B21d's section).
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.hashchain import iso_ms
from app.modules.invariants.service import _deadline_in_force, _resumes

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


class _Rows:
    def __init__(self, rows: Sequence[tuple[Any, ...]]) -> None:
        self.rows = rows

    async def execute(self, _sql: object) -> Sequence[tuple[Any, ...]]:
        return self.rows


def _read(*rows: tuple[Any, ...]) -> dict[str, list[tuple[datetime, datetime]]]:
    return asyncio.run(_resumes(cast(AsyncConnection, _Rows(rows))))


def _paused(drop: str, at: datetime) -> tuple[Any, ...]:
    return (drop, "drop.paused", iso_ms(at), None, None)


def _resumed(drop: str, paused_ms: object, deadline: object) -> tuple[Any, ...]:
    return (drop, "drop.resumed", None, paused_ms, deadline)


def test_a_resume_is_its_pause_plus_its_pause_length() -> None:
    found = _read(
        _paused("d1", T),
        _resumed("d1", "599000", iso_ms(T + 900 * S)),
        _paused("d1", T + 1000 * S),
        _resumed("d1", "2000", iso_ms(T + 1300 * S)),
        _paused("d2", T),  # still paused: no resume
    )
    assert found == {
        "d1": [
            (T + 599 * S, T + 900 * S),
            (T + 1002 * S, T + 1300 * S),
        ]
    }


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
        (
            [("d1", "drop.paused", None, None, None), _resumed("d1", "1000", iso_ms(T))],
            "a pause without a time",
        ),
    ],
)
def test_an_unreadable_resume_extends_nothing(rows: list[tuple[Any, ...]], why: str) -> None:
    assert _read(*rows).get("d1", []) == [], why

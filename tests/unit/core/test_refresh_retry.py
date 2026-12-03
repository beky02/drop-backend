"""B16g: the lost-answer retry's pure rule (`app.core.refresh.retry_successor`).

A presented token P that already rotated at `rotated_at` may replace its successor only when the successor
is the one candidate (the session's other tokens that are unused or were used at `rotated_at`), it is
unused, it was issued at `rotated_at` (the link), and `now < rotated_at + window_s`. Every other case is
None: reuse, as before.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.refresh import MAX_RETRY_WINDOW_S, retry_successor

ROTATED = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
MS = timedelta(milliseconds=1)


@dataclass(frozen=True, slots=True)
class Token:  # the caller's row type: the rule reads issued_at and used_at, and hands the row back
    issued_at: datetime
    used_at: datetime | None
    id: uuid.UUID = field(default_factory=uuid.uuid4)


def _successor(issued_at: datetime = ROTATED, used_at: datetime | None = None) -> Token:
    return Token(issued_at=issued_at, used_at=used_at)


def _decide(others: list[Token], now: datetime, window_s: int = 30) -> Token | None:
    return retry_successor(rotated_at=ROTATED, others=others, now=now, window_s=window_s)


def test_inside_the_window_the_successor_is_replaced() -> None:
    successor = _successor()
    assert _decide([successor], ROTATED + timedelta(seconds=1)) is successor
    assert _decide([successor], ROTATED) is successor  # the same millisecond as the rotation


def test_the_window_is_strict() -> None:
    successor = _successor()
    assert _decide([successor], ROTATED + timedelta(seconds=30) - MS) is successor
    assert _decide([successor], ROTATED + timedelta(seconds=30)) is None
    assert _decide([successor], ROTATED + timedelta(days=1)) is None


def test_window_zero_is_todays_strict_rule() -> None:
    assert _decide([_successor()], ROTATED, window_s=0) is None


def test_the_window_bounds() -> None:
    successor = _successor()
    late = ROTATED + timedelta(seconds=MAX_RETRY_WINDOW_S) - MS
    assert _decide([successor], late, window_s=MAX_RETRY_WINDOW_S) is successor
    with pytest.raises(ValueError):
        _decide([successor], ROTATED, window_s=-1)
    with pytest.raises(ValueError):
        _decide([successor], ROTATED, window_s=MAX_RETRY_WINDOW_S + 1)


def test_no_candidate_is_reuse() -> None:
    assert _decide([], ROTATED) is None


def test_a_used_successor_is_reuse() -> None:
    assert _decide([_successor(used_at=ROTATED + MS)], ROTATED + MS) is None


def test_an_unlinked_unused_token_is_reuse() -> None:
    """The session's unused token was issued by another rotation: P isn't its previous token."""
    assert _decide([_successor(issued_at=ROTATED + MS)], ROTATED + 2 * MS) is None
    assert _decide([_successor(issued_at=ROTATED - MS)], ROTATED) is None


def test_a_second_candidate_is_reuse() -> None:
    """Two candidates: the successor was already replaced once (its mark `used_at = issued_at` equals P's
    `used_at`), or two rotations landed in one millisecond. Either way, reuse."""
    replaced = _successor(used_at=ROTATED)
    assert _decide([_successor(issued_at=ROTATED + MS), replaced], ROTATED + 2 * MS) is None
    assert _decide([replaced, _successor()], ROTATED + MS) is None  # the same millisecond: still reuse
    assert _decide([_successor(), _successor()], ROTATED + MS) is None  # two unused (broken invariant)


def test_a_clock_stepped_back_behind_the_rotation_is_reuse() -> None:
    """A DB clock stepped back behind the rotation falls back to the strict rule: a step never lengthens the
    window (concurrency-clock NIT 1, security-privacy NIT 4)."""
    successor = _successor()
    assert _decide([successor], ROTATED - MS) is None
    assert _decide([successor], ROTATED - timedelta(seconds=5)) is None


@pytest.mark.parametrize("window_s", [30.0, True, "30", None])
def test_window_must_be_an_int(window_s: object) -> None:
    with pytest.raises(TypeError):
        retry_successor(rotated_at=ROTATED, others=[], now=ROTATED, window_s=window_s)  # type: ignore[arg-type]


def test_times_must_be_aware() -> None:
    naive = datetime(2026, 12, 3, 9, 0)  # noqa: DTZ001 - naive on purpose
    with pytest.raises(ValueError):
        retry_successor(rotated_at=naive, others=[], now=ROTATED, window_s=30)
    with pytest.raises(ValueError):
        retry_successor(rotated_at=ROTATED, others=[], now=naive, window_s=30)


@given(
    elapsed_ms=st.integers(min_value=-120_000, max_value=120_000),
    window_s=st.integers(min_value=0, max_value=MAX_RETRY_WINDOW_S),
)
def test_one_linked_unused_successor_is_replaced_exactly_inside_the_window(
    elapsed_ms: int, window_s: int
) -> None:
    successor = _successor()
    now = ROTATED + timedelta(milliseconds=elapsed_ms)
    expected = successor if 0 <= elapsed_ms < window_s * 1000 else None
    assert _decide([successor], now, window_s) is expected

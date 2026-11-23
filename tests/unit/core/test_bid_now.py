"""B15 (D1 = A): a bid's time is the later of the database clock and the drop's floor (its last bid's time, or
`started_at` before the first bid), and by how many ms the clock was behind it."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.property._settings import PROPERTY

B15 = pytest.mark.xfail(strict=True, raises=ImportError, reason="B15: core.clock.bid_now not written yet")
MS = st.integers(0, 4_000_000_000_000)


@B15
@pytest.mark.parametrize(
    ("clock", "floor", "expected"),
    [
        (1_000, 900, (1_000, 0)),  # the clock is ahead: the clock
        (1_000, 1_000, (1_000, 0)),  # the same millisecond: allowed, nothing behind
        (700, 1_000, (1_000, 300)),  # stepped back 300 ms: the floor, 300 behind
        (1_000, None, (1_000, 0)),  # no floor (not started): the clock
    ],
)
def test_bid_now(clock: int, floor: int | None, expected: tuple[int, int]) -> None:
    from app.core.clock import bid_now

    assert bid_now(clock, floor) == expected


@B15
def test_bid_now_refuses_non_int() -> None:
    from app.core.clock import bid_now

    with pytest.raises(TypeError):
        bid_now(1.5, 1)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        bid_now(1, True)


@B15
@PROPERTY
@given(clock=MS, floor=st.none() | MS)
def test_bid_now_never_goes_back(clock: int, floor: int | None) -> None:
    from app.core.clock import bid_now

    now, behind = bid_now(clock, floor)
    assert now >= clock
    assert floor is None or now >= floor
    assert now in (clock, floor)
    assert behind == now - clock >= 0

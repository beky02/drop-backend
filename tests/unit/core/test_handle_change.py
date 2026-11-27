"""B16e: the rename's 30-day rule (`core.handles.next_handle_change`, `handle_changeable_at`), integer ms."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.handles import HANDLE_CHANGE_INTERVAL_MS, handle_changeable_at, next_handle_change

DAY_MS = 86_400_000
NOW = 1_795_000_000_000  # a fixed instant (ms); the rule only compares


def test_the_interval_is_30_days() -> None:
    assert HANDLE_CHANGE_INTERVAL_MS == 30 * DAY_MS


def test_never_renamed_is_allowed_at_once() -> None:
    assert next_handle_change(None, NOW) is None  # sign-up leaves `handle_changed_at` NULL (B16c D2)


@pytest.mark.parametrize(
    ("changed_ago_ms", "expected"),
    [
        (0, NOW + 30 * DAY_MS),  # just renamed
        (1, NOW - 1 + 30 * DAY_MS),
        (30 * DAY_MS - 1, NOW + 1),  # one ms short
        (30 * DAY_MS, None),  # exactly 30 days: allowed
        (30 * DAY_MS + 1, None),
        (365 * DAY_MS, None),
    ],
)
def test_once_per_30_days(changed_ago_ms: int, expected: int | None) -> None:
    assert next_handle_change(NOW - changed_ago_ms, NOW) == expected


def test_a_rename_stamped_after_now_waits_its_30_days() -> None:
    """A `changed_at` after `now` (a clock stepped back) still waits 30 days from it, never less."""
    assert next_handle_change(NOW + 5_000, NOW) == NOW + 5_000 + 30 * DAY_MS


def test_handle_changeable_at() -> None:
    assert handle_changeable_at(NOW) == NOW + 30 * DAY_MS
    assert next_handle_change(NOW, handle_changeable_at(NOW)) is None
    assert next_handle_change(NOW, handle_changeable_at(NOW) - 1) == handle_changeable_at(NOW)


@pytest.mark.parametrize(
    "call",
    [
        lambda: next_handle_change(1.5, NOW),  # type: ignore[arg-type]
        lambda: next_handle_change(True, NOW),
        lambda: next_handle_change(None, "1"),  # type: ignore[arg-type]
        lambda: next_handle_change(None, False),
        lambda: handle_changeable_at(1.0),  # type: ignore[arg-type]
    ],
)
def test_ms_must_be_int(call: object) -> None:
    with pytest.raises(TypeError):
        call()  # type: ignore[operator]


@given(
    changed=st.one_of(st.none(), st.integers(min_value=0, max_value=4_000_000_000_000)),
    now=st.integers(min_value=0, max_value=4_000_000_000_000),
)
def test_allowed_exactly_when_30_days_have_passed(changed: int | None, now: int) -> None:
    nxt = next_handle_change(changed, now)
    if changed is None or now >= changed + HANDLE_CHANGE_INTERVAL_MS:
        assert nxt is None
    else:
        assert nxt == changed + HANDLE_CHANGE_INTERVAL_MS > now

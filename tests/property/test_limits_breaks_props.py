"""Properties of limit changes and breaks (B04; concurrency review #10) over random request sequences.

- A value at or below the effective limit applies at once and leaves nothing pending for that limit.
- A raise is never effective before 24 h: at any time before `pending_effective_at` the effective limit is
  the one that was effective when the raise was asked for, and `pending_effective_at` is ≥ 24 h after the
  latest raise above what was already pending.
- A break never ends earlier than before, and never earlier than the requested duration.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from hypothesis import given
from hypothesis import strategies as st

from app.core.breaks import BREAK_DURATIONS, break_end, extend_break
from app.core.limits import (
    MAX_DAILY_LIMIT_SANTIM,
    MAX_MONTHLY_LIMIT_SANTIM,
    RAISE_DELAY,
    LimitState,
    apply_limit_change,
    settle,
)
from app.core.money import Santim
from tests.property._settings import PROPERTY

T0 = datetime(2026, 11, 21, 6, 0, tzinfo=UTC)
steps = st.lists(
    st.tuples(
        st.integers(min_value=0, max_value=72 * 3600 * 1000),  # ms after the previous step
        st.one_of(st.none(), st.integers(min_value=0, max_value=MAX_DAILY_LIMIT_SANTIM)),
        st.one_of(st.none(), st.integers(min_value=0, max_value=MAX_MONTHLY_LIMIT_SANTIM)),
    ).filter(lambda t: t[1] is not None or t[2] is not None),
    min_size=1,
    max_size=12,
)


@PROPERTY
@given(steps)
def test_lower_applies_now_and_raises_wait_24h(seq: list[tuple[int, int | None, int | None]]) -> None:
    state = LimitState(Santim(MAX_DAILY_LIMIT_SANTIM), Santim(MAX_MONTHLY_LIMIT_SANTIM))
    now = T0
    for gap_ms, daily, monthly in seq:
        now += timedelta(milliseconds=gap_ms)
        before = settle(state, now)
        new = apply_limit_change(state, now, daily=Santim(daily) if daily is not None else None,
                                 monthly=Santim(monthly) if monthly is not None else None)  # fmt: skip
        for asked, live_before, live_after, pending_after in (
            (daily, before.daily, new.daily, new.pending_daily),
            (monthly, before.monthly, new.monthly, new.pending_monthly),
        ):
            if asked is None:
                continue
            if asked <= live_before:  # lower (or equal): now, nothing pending for it
                assert (live_after, pending_after) == (asked, None)
            else:  # raise: the live limit doesn't move yet
                assert live_after == live_before and pending_after == asked
        if new.pending_effective_at is not None:
            assert new.pending_effective_at > now
            assert new.pending_effective_at <= now + RAISE_DELAY
            just_before = settle(new, new.pending_effective_at - timedelta(milliseconds=1))
            assert (just_before.daily, just_before.monthly) == (new.daily, new.monthly)
        raised_above_pending = any(
            asked is not None and asked > live and (pending is None or asked > pending)
            for asked, live, pending in (
                (daily, before.daily, before.pending_daily),
                (monthly, before.monthly, before.pending_monthly),
            )
        )
        if raised_above_pending:
            assert new.pending_effective_at == now + RAISE_DELAY
        state = new


@PROPERTY
@given(
    st.lists(
        st.tuples(st.integers(min_value=0, max_value=200 * 24 * 3600), st.sampled_from(BREAK_DURATIONS)),
        min_size=1,
        max_size=10,
    )
)
def test_breaks_never_shorten(seq: list[tuple[int, str]]) -> None:
    until: datetime | None = None
    now = T0
    for gap_s, duration in seq:
        now += timedelta(seconds=gap_s)
        new = extend_break(until, now, duration)  # type: ignore[arg-type]
        assert new >= break_end(now, duration)  # type: ignore[arg-type]
        if until is not None:
            assert new >= until
        until = new

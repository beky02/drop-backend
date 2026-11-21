"""app/core gives the same answers as tools/gen_golden.py (the reference that writes the golden CSVs).

The golden rows pin a handful of points; these properties pin the whole valid input domain, so a core
change that still passes the CSVs but drifts from the reference (which the frontend also ports) fails here.
"""

from __future__ import annotations

from datetime import UTC, datetime

from hypothesis import given
from hypothesis import strategies as st

from app.core.clock import (
    DEFAULT_MAX_DURATION_S,
    DEFAULT_PHASES,
    Phase,
    hard_stop,
    new_deadline,
    phase_index,
    reset_seconds,
    resume_deadline,
)
from app.core.fees import DEFAULT_ENTRY_FEE_SANTIM, DEFAULT_LADDER_SANTIM, validate_ladder
from app.core.hashchain import h0, hn, iso_ms
from app.core.limits import limit_check
from app.core.money import Santim
from app.core.refunds import InsufficientRefundable, RefundableTopup, allocate_return
from tests.property._settings import PROPERTY
from tests.property._strategies import (
    any_phases,
    broken_ladder_etb,
    canonical_handles,
    room,
    step_down_phases,
    topups,
    valid_ladder_etb,
    valid_phases,
)
from tools import gen_golden as ref

santim = st.integers(0, 1_000_000).map(Santim)
# Hypothesis wants naive bounds; the drawn values get UTC attached.
_LO, _HI = datetime(2000, 1, 1), datetime(2100, 1, 1)  # noqa: DTZ001
iso_times = st.datetimes(_LO, _HI, timezones=st.just(UTC)).map(iso_ms)
drop_ids = st.uuids().map(str)


def test_core_defaults_match_reference() -> None:
    assert tuple(Phase(*p) for p in ref.DEFAULT_PHASES) == DEFAULT_PHASES
    assert list(DEFAULT_LADDER_SANTIM) == [f * 100 for f in ref.DEFAULT_LADDER_ETB]
    assert DEFAULT_ENTRY_FEE_SANTIM == ref.DEFAULT_ENTRY_ETB * 100
    assert DEFAULT_MAX_DURATION_S == ref.MAX_DURATION_S


@PROPERTY
@given(st.integers(-10_000_000, 100_000_000), any_phases())
def test_parity_reset_seconds(elapsed: int, phases: list[Phase]) -> None:
    assert reset_seconds(elapsed, phases) == ref.reset_seconds(elapsed, phases)


@PROPERTY
@given(st.integers(-10_000_000, 100_000_000), any_phases())
def test_parity_phase_index(elapsed: int, phases: list[Phase]) -> None:
    assert phase_index(elapsed, phases) == ref.phase_index(elapsed, phases)


@st.composite
def bid_moments(draw: st.DrawFn) -> tuple[int, int, int, int, list[Phase], int]:
    """The valid domain of new_deadline: now < current_deadline <= hard_stop (else it raises)."""
    started = draw(st.integers(0, 2_000_000_000_000))
    paused = draw(st.integers(0, 10_000_000))
    max_s = draw(st.integers(1, 20_000))
    phases = list(draw(st.one_of(valid_phases(), step_down_phases(), any_phases())))
    stop = hard_stop(started, paused, max_s)
    cur = draw(st.integers(started - 1_000_000, stop))
    now = draw(st.integers(cur - 2_000_000, cur - 1))
    return started, paused, cur, now, phases, max_s


@PROPERTY
@given(bid_moments())
def test_parity_new_deadline(case: tuple[int, int, int, int, list[Phase], int]) -> None:
    assert new_deadline(*case) == ref.new_deadline(*case)


@st.composite
def resume_moments(draw: st.DrawFn) -> tuple[int, int, int, int, int, list[Phase], int]:
    """The valid domain of resume_deadline (B07): started_at <= paused_at <= now, deadline <= hard stop."""
    started = draw(st.integers(0, 2_000_000_000_000))
    paused = draw(st.integers(0, 10_000_000))
    max_s = draw(st.integers(1, 20_000))
    phases = list(draw(st.one_of(valid_phases(), step_down_phases(), any_phases())))
    stop = hard_stop(started, paused, max_s)
    paused_at = draw(st.integers(started, stop + 1_000_000))
    deadline = draw(st.integers(started - 1_000_000, stop))
    now = draw(st.integers(paused_at, paused_at + 20_000_000))
    return started, paused, paused_at, deadline, now, phases, max_s


@PROPERTY
@given(resume_moments())
def test_parity_resume_deadline(case: tuple[int, int, int, int, int, list[Phase], int]) -> None:
    assert resume_deadline(*case) == ref.resume_deadline(*case)


@PROPERTY
@given(
    st.one_of(
        valid_ladder_etb(),
        broken_ladder_etb(),
        st.tuples(st.lists(st.integers(-5, 120), max_size=12), st.integers(-5, 80)),
    )
)
def test_parity_validate_ladder(case: tuple[list[int], int]) -> None:
    ladder, entry = case
    assert validate_ladder(ladder, entry) == ref.validate_ladder(ladder, entry)


@PROPERTY
@given(santim, santim, santim, santim, st.integers(0, 100_000).map(Santim))
def test_parity_limit_check(
    daily: Santim, today: Santim, monthly: Santim, month: Santim, charge: Santim
) -> None:
    assert limit_check(daily, today, monthly, month, charge) == ref.limit_check(
        daily, today, monthly, month, charge
    )


@PROPERTY
@given(topups(), st.integers(1, 1_000))
def test_parity_allocate_return(ts: list[RefundableTopup], slack: int) -> None:
    amount = Santim(max(1, room(ts) - 500 + slack))  # straddles "just enough" and "not enough"
    try:
        got = ";".join(f"{o}:{a}" for o, a in allocate_return(ts, amount))
    except InsufficientRefundable:
        got = "INSUFFICIENT_REFUNDABLE"
    assert got == ref.allocate_return([(t.order_id, t.paid_santim, t.refunded_santim) for t in ts], amount)


@PROPERTY
@given(
    drop_ids,
    iso_times,
    st.lists(st.integers(1, 1_000_000).map(Santim), min_size=1, max_size=10),
    st.one_of(valid_phases(), any_phases()),
)
def test_parity_h0(drop_id: str, start_at: str, ladder: list[Santim], phases: list[Phase]) -> None:
    assert h0(drop_id, start_at, ladder, phases) == ref.h0(
        drop_id, start_at, [int(f) for f in ladder], phases
    )


@PROPERTY
@given(
    st.binary(min_size=32, max_size=32).map(bytes.hex),
    drop_ids,
    st.integers(1, 10_000_000),
    canonical_handles(),
    st.integers(1, 10),
    iso_times,
)
def test_parity_hn(prev: str, drop_id: str, seq: int, handle: str, bid_number: int, at: str) -> None:
    assert hn(prev, drop_id, seq, handle, bid_number, at) == ref.hn(
        prev, drop_id, seq, handle, bid_number, at
    )

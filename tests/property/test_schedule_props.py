"""Properties of the phase guardrails (B05 plan D6): what passes is safe for the clock maths in core."""

from __future__ import annotations

from hypothesis import event, given
from hypothesis import strategies as st

from app.core.clock import (
    MS_PER_S,
    Phase,
    new_deadline,
    phase_index,
    require_phases,
    start_deadline,
)
from app.core.schedule import (
    MAX_DURATION_S,
    MAX_PHASES,
    MIN_RESET_S,
    MIN_START_LEAD_MS,
    PHASE_KINDS,
    join_exclusive,
    join_open,
    phase_kinds,
    validate_phase_kinds,
    validate_phases,
    validate_postpone,
    validate_schedule,
)
from tests.property._settings import PROPERTY
from tests.property._strategies import any_phases, step_down_phases, valid_phases


@st.composite
def accepted_phases(draw: st.DrawFn) -> tuple[tuple[Phase, ...], int]:
    """Phase lists built to pass, with a safety stop between the first reset and the maximum."""
    n = draw(st.integers(1, MAX_PHASES))
    resets = sorted(draw(st.lists(st.integers(MIN_RESET_S, 900), min_size=n, max_size=n)), reverse=True)
    max_duration_s = draw(st.integers(max(resets[0], n), MAX_DURATION_S))
    starts = draw(st.lists(st.integers(1, max_duration_s - 1), unique=True, min_size=n - 1, max_size=n - 1))
    return tuple(Phase(f, r) for f, r in zip([0, *sorted(starts)], resets, strict=True)), max_duration_s


@PROPERTY
@given(accepted_phases())
def test_built_to_pass_lists_pass(case: tuple[tuple[Phase, ...], int]) -> None:
    phases, max_duration_s = case
    assert validate_phases(phases, max_duration_s) == ("OK", None)


@PROPERTY
@given(
    st.one_of(any_phases(), valid_phases(), step_down_phases(), accepted_phases().map(lambda c: c[0])),
    st.integers(-10, MAX_DURATION_S + 10),
)
def test_accepted_lists_are_safe_for_the_clock(phases: tuple[Phase, ...], max_duration_s: int) -> None:
    """Anything the guardrail accepts: core accepts it, the reset never grows as the drop goes on (also past
    `maxDurationS`, which the clock no longer enforces: B26a), every phase starts before admin create's
    `maxDurationS`, and the first deadline is a full first reset."""
    code, index = validate_phases(tuple(phases), max_duration_s)
    event(code)
    if code != "OK":
        assert index is None or 0 <= index < len(phases)
        return
    require_phases(phases)
    stop = max_duration_s * MS_PER_S
    assert all(p.from_s * MS_PER_S < stop for p in phases)
    assert start_deadline(0, phases) == phases[0].reset_s * MS_PER_S
    span = 2 * stop  # past the stored maxDurationS too
    resets = [phases[phase_index(t, phases)].reset_s for t in range(0, span, max(1, span // 200))]
    assert resets == sorted(resets, reverse=True)
    assert min(resets) >= MIN_RESET_S


@PROPERTY
@given(accepted_phases(), st.lists(st.floats(0.0, 0.999), min_size=1, max_size=40))
def test_bids_on_accepted_phases_never_shorten_the_clock(
    case: tuple[tuple[Phase, ...], int], fractions: list[float]
) -> None:
    phases, _ = case
    deadline = start_deadline(0, phases)
    now = 0
    for f in fractions:
        now = now + int((deadline - now) * f)
        if now >= deadline:
            break
        _, after = new_deadline(0, 0, deadline, now, phases)
        assert after >= deadline
        assert after - now <= phases[0].reset_s * MS_PER_S  # never more than the longest reset ahead
        deadline = after


SAFETY_STOP_RULES = frozenset({"MAX_DURATION_OUT_OF_RANGE", "PHASE_AFTER_SAFETY_STOP"})


@PROPERTY
@given(
    st.one_of(any_phases(), valid_phases(), step_down_phases(), accepted_phases().map(lambda c: c[0])),
    st.integers(1, MAX_DURATION_S),
)
def test_no_safety_stop_is_the_same_rules_without_it(phases: tuple[Phase, ...], max_duration_s: int) -> None:
    """B18 (concurrency review 9): `max_duration_s=None` drops the safety-stop rules and nothing else. Any
    other verdict with a stop is the verdict without one, and what passes without a stop fails with one only
    on a safety-stop rule."""
    with_stop = validate_phases(tuple(phases), max_duration_s)
    without = validate_phases(tuple(phases), None)
    event(with_stop[0])
    if with_stop[0] not in SAFETY_STOP_RULES:
        assert without == with_stop
    if without == ("OK", None):
        assert with_stop == ("OK", None) or with_stop[0] in SAFETY_STOP_RULES


# ---------------------------------------------------------------- B20a: the join window
_STATUSES = st.sampled_from(
    ["DRAFT", "SCHEDULED", "POSTPONED", "LIVE", "PAUSED", "AWARDED", "NO_WINNER", "CANCELLED"]
)
_MS = st.integers(0, 10**13)


@PROPERTY
@given(_STATUSES, _MS, st.none() | _MS, _MS, st.integers(0, 10**9))
def test_a_closed_window_stays_closed_while_nothing_changes(
    status: str, opens: int, deadline: int | None, now: int, later: int
) -> None:
    """With the row unchanged, time only closes a LIVE window and only opens a SCHEDULED one: so a LIVE join
    refused by the unlocked peek is right to be refused (only a bid or a resume, under the lock, moves the
    deadline), and a SCHEDULED one accepted by it can only be closed by a status change."""
    before, after = join_open(status, opens, deadline, now), join_open(status, opens, deadline, now + later)
    if status == "LIVE":
        assert after <= before
    if status == "SCHEDULED":
        assert after >= before
    if status not in ("SCHEDULED", "LIVE"):
        assert not before and not after


@PROPERTY
@given(_MS, _MS, _MS)
def test_live_open_is_the_bid_window(opens: int, deadline: int, now: int) -> None:
    """A LIVE join is open exactly when a bid at the same `now` would not be TOO_LATE (`now < deadline`)."""
    assert join_open("LIVE", opens, deadline, now) is (now < deadline)


@PROPERTY
@given(_STATUSES, _MS, _MS, st.integers(0, 10**9))
def test_exclusive_once_never_shared_again(status: str, start: int, now: int, later: int) -> None:
    """For a given status the lock mode only goes from shared to exclusive as time passes, and a LIVE drop is
    always locked exclusively."""
    assert join_exclusive(status, start, now) <= join_exclusive(status, start, now + later)
    assert join_exclusive("LIVE", start, now)


@PROPERTY
@given(_MS, _MS, _MS)
def test_schedule_rules_are_the_start_lead_and_the_order(opens: int, start: int, now: int) -> None:
    """B25a (no funding gate): a schedule passes exactly when the start is at least `MIN_START_LEAD_MS` away
    and registration opens before it; no rule ties registration to a point before the start any more."""
    ok = start - now >= MIN_START_LEAD_MS and opens < start
    assert (validate_schedule(opens, start, now) == "OK") is ok


@PROPERTY
@given(_MS, st.integers(1, 10**12), _MS)
def test_a_later_start_keeps_a_valid_schedule(start: int, later: int, now: int) -> None:
    """A postpone only moves the start later: a schedule valid at `now` stays valid for any later start, so
    the approval re-checks only the lead (which the database clock can have used up)."""
    opens = start - 1
    if validate_schedule(opens, start, now) == "OK":
        assert validate_postpone(start, start + later, opens, now) == "OK"


_STORED_KIND = st.one_of(st.none(), st.sampled_from(PHASE_KINDS), st.text(max_size=8), st.integers())


@PROPERTY
@given(st.lists(_STORED_KIND, max_size=MAX_PHASES))
def test_served_kinds_are_valid_or_none(stored: list[object]) -> None:
    """B26b: whatever a drop's phases hold, it is served a valid naming of exactly its phases (the stored one
    when that is whole and valid), or none at all: only for no phase or more than five."""
    kinds = phase_kinds(stored)
    if kinds is None:
        event("none")
        assert not 1 <= len(stored) <= len(PHASE_KINDS)
        return
    event("stored" if list(kinds) == stored else "the rule")
    assert len(kinds) == len(stored) and validate_phase_kinds(kinds) == "OK"
    if all(isinstance(k, str) for k in stored) and validate_phase_kinds([str(k) for k in stored]) == "OK":
        assert list(kinds) == stored

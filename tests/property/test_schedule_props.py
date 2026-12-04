"""Properties of the phase guardrails (B05 plan D6): what passes is safe for the clock maths in core."""

from __future__ import annotations

from itertools import pairwise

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
    MAX_FROM_S,
    MAX_PHASES,
    MAX_RESET_S,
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
    validate_stored_kinds,
)
from tests.property._settings import PROPERTY
from tests.property._strategies import any_phases, step_down_phases, valid_phases


@st.composite
def accepted_phases(draw: st.DrawFn) -> tuple[Phase, ...]:
    """Built to pass (B26c): 1–5 phases, resets from 10 s to an hour stepping down, starts within 3 h."""
    n = draw(st.integers(1, MAX_PHASES))
    resets = draw(st.lists(st.integers(MIN_RESET_S, MAX_RESET_S), min_size=n, max_size=n))
    resets.sort(reverse=True)
    starts = draw(st.lists(st.integers(1, MAX_FROM_S), unique=True, min_size=n - 1, max_size=n - 1))
    return tuple(Phase(f, r) for f, r in zip([0, *sorted(starts)], resets, strict=True))


def wide_phases() -> st.SearchStrategy[list[Phase]]:
    """Around every bound: up to 7 phases, starts past three hours, resets from 0 to past an hour."""
    pair = st.builds(Phase, st.integers(-10, MAX_FROM_S + 10), st.integers(0, MAX_RESET_S + 10))
    return st.lists(pair, max_size=MAX_PHASES + 2)


ANY_PHASES = st.one_of(any_phases(), valid_phases(), step_down_phases(), accepted_phases(), wide_phases())


@PROPERTY
@given(accepted_phases())
def test_built_to_pass_lists_pass(phases: tuple[Phase, ...]) -> None:
    assert validate_phases(phases) == ("OK", None)


@PROPERTY
@given(ANY_PHASES)
def test_the_verdict_is_the_rules(phases: list[Phase]) -> None:
    """B26c: a list passes exactly when it has 1–5 phases, the first at 0 s, starts strictly increasing and
    within three hours, and resets from 10 s to an hour that never grow; a refusal names a phase in it."""
    code, index = validate_phases(tuple(phases))
    event(code)
    ok = (
        1 <= len(phases) <= MAX_PHASES
        and phases[0].from_s == 0
        and all(MIN_RESET_S <= p.reset_s <= MAX_RESET_S for p in phases)
        and all(b.from_s > a.from_s and b.reset_s <= a.reset_s for a, b in pairwise(phases))
        and all(p.from_s <= MAX_FROM_S for p in phases)
    )
    assert (code == "OK") is ok
    if code in ("OK", "PHASES_LENGTH"):
        assert index is None
    else:
        assert index is not None and 0 <= index < len(phases)


@PROPERTY
@given(ANY_PHASES)
def test_accepted_lists_are_safe_for_the_clock(phases: list[Phase]) -> None:
    """Anything the guardrail accepts: core accepts it, the first deadline is a full first reset of at most an
    hour, and the reset never grows as the drop goes on (also long past the last phase's start: no hard stop
    since B26a), never below 10 s."""
    if validate_phases(tuple(phases)) != ("OK", None):
        return
    require_phases(phases)
    assert start_deadline(0, phases) == phases[0].reset_s * MS_PER_S <= MAX_RESET_S * MS_PER_S
    span = 2 * MAX_FROM_S * MS_PER_S
    resets = [phases[phase_index(t, phases)].reset_s for t in range(0, span, span // 200)]
    assert resets == sorted(resets, reverse=True)
    assert min(resets) >= MIN_RESET_S


@PROPERTY
@given(accepted_phases(), st.lists(st.floats(0.0, 0.999), min_size=1, max_size=40))
def test_bids_on_accepted_phases_never_shorten_the_clock(
    phases: tuple[Phase, ...], fractions: list[float]
) -> None:
    deadline = start_deadline(0, phases)
    now = 0
    for f in fractions:
        now = now + int((deadline - now) * f)
        if now >= deadline:
            break
        _, after = new_deadline(0, 0, deadline, now, phases)
        assert after >= deadline
        assert after - now <= MAX_RESET_S * MS_PER_S  # never more than an hour ahead (B26c's cap)
        deadline = after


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
@given(_MS, _MS, _MS, st.integers(0, 10**9))
def test_schedule_passes_exactly_at_the_lead(opens: int, start: int, now: int, lead: int) -> None:
    """B25e: with any lead (the server's setting), a schedule passes exactly when the start is in the
    future, at least `lead` away, and registration opens before it; a later start (a postpone) keeps it
    valid."""
    ok = start > now and start - now >= lead and opens < start
    assert (validate_schedule(opens, start, now, lead_ms=lead) == "OK") is ok
    if ok:
        assert validate_postpone(start, start + 1, start - 1, now, lead_ms=lead) == "OK"


@PROPERTY
@given(_MS, st.integers(1, 10**12), _MS)
def test_a_later_start_keeps_a_valid_schedule(start: int, later: int, now: int) -> None:
    """A postpone only moves the start later: a schedule valid at `now` stays valid for any later start, so
    the approval re-checks only the lead (which the database clock can have used up)."""
    opens = start - 1
    if validate_schedule(opens, start, now) == "OK":
        assert validate_postpone(start, start + later, opens, now) == "OK"


_STORED_KIND = st.one_of(st.none(), st.sampled_from(PHASE_KINDS), st.text(max_size=8), st.integers())
_OLD_MAX_PHASES = 8  # drops made before B26c can have up to 8 phases


@PROPERTY
@given(st.lists(_STORED_KIND, max_size=_OLD_MAX_PHASES))
def test_served_kinds_are_valid_or_none(stored: list[object]) -> None:
    """B26b: whatever a drop's phases hold, it is served a valid naming of exactly its phases (the stored one
    when that is whole and valid), or none at all: only for no phase or more than five."""
    kinds = phase_kinds(stored)
    if kinds is None:
        event("none")
        assert not 1 <= len(stored) <= len(PHASE_KINDS)
        return
    event("stored" if list(kinds) == stored else "the rule")
    assert len(kinds) == len(stored) and validate_phase_kinds(kinds) == ("OK", None)
    if validate_phase_kinds(stored) == ("OK", None):
        assert list(kinds) == stored


@PROPERTY
@given(st.lists(_STORED_KIND, max_size=_OLD_MAX_PHASES))
def test_what_publish_takes_is_served_as_stored(stored: list[object]) -> None:
    """B26c plan D1: a DRAFT whose stored kinds publish takes, with a count the phase rules take, is served
    with a naming (its stored kinds when it has any); one it refuses is pointed at a phase."""
    code, index = validate_stored_kinds(stored)
    event(code)
    if code != "OK":
        assert index is None or 0 <= index < len(stored)
        assert any(k is not None for k in stored)
        return
    if not 1 <= len(stored) <= MAX_PHASES:
        return  # PHASES_LENGTH refuses it first
    kinds = phase_kinds(stored)
    assert kinds is not None
    if any(k is not None for k in stored):
        assert list(kinds) == stored

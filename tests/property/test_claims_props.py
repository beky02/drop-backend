"""Properties of the B10 claim state machine (`app.core.claims`): any sequence of events stays in the
graph."""

from __future__ import annotations

from hypothesis import event, given
from hypothesis import strategies as st

from app.core.claims import (
    ADMIN_TARGETS,
    ALLOWED_TRANSITIONS,
    FINAL_STATUSES,
    OUTCOMES,
    Attempt,
    Refusal,
    Step,
    admin_set,
    after_attempt,
    callback,
    confirm,
    unreachable,
)
from tests.property._settings import PROPERTY

T0 = 1_764_608_400_000
DEADLINE = T0 + 14 * 24 * 3600 * 1000
EVENTS = ("confirm", "callback", *OUTCOMES, *ADMIN_TARGETS)


@given(
    st.lists(
        st.tuples(st.sampled_from(EVENTS), st.integers(0, 6 * 3600 * 1000)),  # the event, then time passing
        min_size=1,
        max_size=40,
    )
)
@PROPERTY
def test_random_event_sequences_stay_in_the_graph(events: list[tuple[str, int]]) -> None:
    status, now = "UNCLAIMED", T0
    round_: list[Attempt] = []
    entered = 0
    for name, gap in events:
        now += gap
        before = status
        if name == "confirm":
            result: Step | Refusal = confirm(status, now_ms=now, deadline_ms=DEADLINE)
        elif name == "callback":
            result = callback(status, now_ms=now, deadline_ms=DEADLINE)
        elif name in OUTCOMES:
            candidate = [*round_, Attempt(now, name)]  # type: ignore[arg-type]
            result = after_attempt(status, candidate)
            if isinstance(result, Step):
                round_ = candidate
                if result.status == "UNREACHABLE" and before != "UNREACHABLE":
                    # only the 2 h rule or a wrong number makes a claim UNREACHABLE
                    assert name == "WRONG_NUMBER" or unreachable(round_)
        else:
            result = admin_set(status, name, round_)  # type: ignore[arg-type]
        if isinstance(result, Refusal):
            if before in FINAL_STATUSES:
                event("refused: final")
            continue
        assert before not in FINAL_STATUSES  # DELIVERED / FORFEITED never change
        if name in ("confirm", "callback") and now >= DEADLINE:
            raise AssertionError("a winner event passed the deadline")
        if result.changed:
            if before == "UNCLAIMED":
                assert result.status in ("DETAILS_CONFIRMED", "FORFEITED")
            else:
                assert result.status in ALLOWED_TRANSITIONS[before], (before, result.status)
        assert result.unreachable_entered == (result.status == "UNREACHABLE" and before != "UNREACHABLE")
        entered += result.unreachable_entered
        if result.new_round:
            round_ = []
        status = result.status
    event(f"final status {status}")
    if entered:
        event("became unreachable")

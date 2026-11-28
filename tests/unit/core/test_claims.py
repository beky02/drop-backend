"""`app.core.claims`: the prize-claim state machine of TDD §4.1 / B10 plan §2.1, pure and on epoch ms.

`test_transition_table` is criterion 2's core evidence: every (status × event) pair against the plan's table.
"""

from __future__ import annotations

import pytest

from app.core.claims import (
    ADMIN_TARGETS,
    ALLOWED_TRANSITIONS,
    AWARD_TRANSITIONS,
    CLAIM_STATUSES,
    CONTACT_RETENTION_MS,
    FINAL_STATUSES,
    NO_ANSWER_GAP_MS,
    OUTCOMES,
    ROW_STATUSES,
    Attempt,
    NameRefusal,
    Refusal,
    Step,
    admin_set,
    after_attempt,
    award_status_for,
    callback,
    claim_name,
    confirm,
    contact_purge_due,
    details_editable,
    drop_status_for,
    forfeits_at_deadline,
    is_overdue,
    name_editable,
    queue_rank,
    unreachable,
)

T0 = 1_764_608_400_000  # 2025-12-01T17:00:00Z
MIN = 60_000
HOUR = 60 * MIN
DEADLINE = T0 + 14 * 24 * HOUR
BEFORE = DEADLINE - 1
PRE_DELIVERY = ("DETAILS_CONFIRMED", "CALLING", "CALLBACK_REQUESTED", "UNREACHABLE")


def _na(at: int) -> Attempt:
    return Attempt(at, "NO_ANSWER")


def test_constants_follow_the_docs() -> None:
    assert NO_ANSWER_GAP_MS == 2 * HOUR  # TDD §4.1: two unanswered calls at least 2 h apart
    assert CONTACT_RETENTION_MS == 90 * 24 * HOUR  # TDD §8.2: contact phones deleted 90 days after delivery
    assert set(ROW_STATUSES) == set(CLAIM_STATUSES) - {"UNCLAIMED"}  # 0001's prize_claims CHECK
    assert frozenset({"DELIVERED", "FORFEITED"}) == FINAL_STATUSES
    assert OUTCOMES == ("REACHED", "NO_ANSWER", "BUSY", "WRONG_NUMBER")
    assert ADMIN_TARGETS == ("DELIVERY_AGREED", "OUT_FOR_DELIVERY", "DELIVERED", "FORFEITED")


# ---------------------------------------------------------------- the whole table (plan §2.1)
# Expected result per (status, event): a status (the step's new status) or None (refused).
# Attempts are judged with a round that holds only this attempt (so NO_ANSWER alone never makes UNREACHABLE),
# DELIVERY_AGREED with a REACHED attempt in the round.
_EXPECTED: dict[str, dict[str, str | None]] = {
    "UNCLAIMED": {
        "confirm": "DETAILS_CONFIRMED",
        "callback": None,
        "REACHED": None,
        "NO_ANSWER": None,
        "BUSY": None,
        "WRONG_NUMBER": None,
        "DELIVERY_AGREED": None,
        "OUT_FOR_DELIVERY": None,
        "DELIVERED": None,
        "FORFEITED": "FORFEITED",
    },
    "DETAILS_CONFIRMED": {
        "confirm": "DETAILS_CONFIRMED",
        "callback": "DETAILS_CONFIRMED",
        "REACHED": "CALLING",
        "NO_ANSWER": "CALLING",
        "BUSY": "CALLING",
        "WRONG_NUMBER": "UNREACHABLE",
        "DELIVERY_AGREED": None,
        "OUT_FOR_DELIVERY": None,
        "DELIVERED": None,
        "FORFEITED": "FORFEITED",
    },
    "CALLING": {
        "confirm": "CALLING",
        "callback": "CALLBACK_REQUESTED",
        "REACHED": "CALLING",
        "NO_ANSWER": "CALLING",
        "BUSY": "CALLING",
        "WRONG_NUMBER": "UNREACHABLE",
        "DELIVERY_AGREED": "DELIVERY_AGREED",
        "OUT_FOR_DELIVERY": None,
        "DELIVERED": None,
        "FORFEITED": "FORFEITED",
    },
    "CALLBACK_REQUESTED": {
        "confirm": "CALLBACK_REQUESTED",
        "callback": "CALLBACK_REQUESTED",
        "REACHED": "CALLING",
        "NO_ANSWER": "CALLING",
        "BUSY": "CALLING",
        "WRONG_NUMBER": "UNREACHABLE",
        "DELIVERY_AGREED": None,
        "OUT_FOR_DELIVERY": None,
        "DELIVERED": None,
        "FORFEITED": "FORFEITED",
    },
    "UNREACHABLE": {
        "confirm": "CALLBACK_REQUESTED",
        "callback": "CALLBACK_REQUESTED",
        "REACHED": "CALLING",
        "NO_ANSWER": "UNREACHABLE",
        "BUSY": "CALLING",
        "WRONG_NUMBER": "UNREACHABLE",
        "DELIVERY_AGREED": None,
        "OUT_FOR_DELIVERY": None,
        "DELIVERED": None,
        "FORFEITED": "FORFEITED",
    },
    "DELIVERY_AGREED": {
        "confirm": None,
        "callback": None,
        "REACHED": "DELIVERY_AGREED",
        "NO_ANSWER": "DELIVERY_AGREED",
        "BUSY": "DELIVERY_AGREED",
        "WRONG_NUMBER": "DELIVERY_AGREED",
        "DELIVERY_AGREED": "DELIVERY_AGREED",
        "OUT_FOR_DELIVERY": "OUT_FOR_DELIVERY",
        "DELIVERED": None,
        "FORFEITED": "FORFEITED",
    },
    "OUT_FOR_DELIVERY": {
        "confirm": None,
        "callback": None,
        "REACHED": "OUT_FOR_DELIVERY",
        "NO_ANSWER": "OUT_FOR_DELIVERY",
        "BUSY": "OUT_FOR_DELIVERY",
        "WRONG_NUMBER": "OUT_FOR_DELIVERY",
        "DELIVERY_AGREED": "DELIVERY_AGREED",
        "OUT_FOR_DELIVERY": None,
        "DELIVERED": "DELIVERED",
        "FORFEITED": "FORFEITED",
    },
    "DELIVERED": dict.fromkeys(("confirm", "callback", *OUTCOMES, *ADMIN_TARGETS), None),
    "FORFEITED": dict.fromkeys(("confirm", "callback", *OUTCOMES, *ADMIN_TARGETS), None),
}


def _run(status: str, event: str) -> Step | Refusal:
    if event == "confirm":
        return confirm(status, now_ms=BEFORE, deadline_ms=DEADLINE)
    if event == "callback":
        return callback(status, now_ms=BEFORE, deadline_ms=DEADLINE)
    if event in OUTCOMES:
        return after_attempt(status, (Attempt(T0, event),))  # type: ignore[arg-type]
    return admin_set(status, event, (Attempt(T0, "REACHED"),))  # type: ignore[arg-type]


def test_table_covers_every_pair() -> None:
    assert set(_EXPECTED) == set(CLAIM_STATUSES)
    events = {"confirm", "callback", *OUTCOMES, *ADMIN_TARGETS}
    assert all(set(row) == events for row in _EXPECTED.values())


@pytest.mark.parametrize(("status", "event"), [(s, e) for s, row in _EXPECTED.items() for e in row])
def test_transition_table(status: str, event: str) -> None:
    expected = _EXPECTED[status][event]
    result = _run(status, event)
    if expected is None:
        assert isinstance(result, Refusal), (status, event, result)
        assert result.reason == "STATUS"
    else:
        assert isinstance(result, Step), (status, event, result)
        assert result.status == expected
        assert result.changed == (expected != status)
        if result.changed and status != "UNCLAIMED":
            assert expected in ALLOWED_TRANSITIONS[status]  # the DB guard (0011) allows every step taken


def test_allowed_transitions_are_exactly_the_steps() -> None:
    """ALLOWED_TRANSITIONS (mirrored by 0011's trigger) holds every change some event makes, and nothing else.
    The 2 h rule adds NO_ANSWER → UNREACHABLE from the three pre-delivery statuses."""
    taken: dict[str, set[str]] = {s: set() for s in ROW_STATUSES}
    for status, row in _EXPECTED.items():
        if status == "UNCLAIMED":
            continue
        for target in row.values():
            if target is not None and target != status:
                taken[status].add(target)
    for status in ("DETAILS_CONFIRMED", "CALLING", "CALLBACK_REQUESTED"):
        taken[status].add("UNREACHABLE")
    assert {s: set(t) for s, t in ALLOWED_TRANSITIONS.items()} == taken


# ---------------------------------------------------------------- the winner's events
def test_confirm_from_unclaimed_starts_a_round() -> None:
    assert confirm("UNCLAIMED", now_ms=BEFORE, deadline_ms=DEADLINE) == Step("DETAILS_CONFIRMED", True, True)


def test_new_phone_when_unreachable_requests_a_callback() -> None:
    assert confirm("UNREACHABLE", now_ms=BEFORE, deadline_ms=DEADLINE) == Step(
        "CALLBACK_REQUESTED", True, True
    )


@pytest.mark.parametrize("status", ["DETAILS_CONFIRMED", "CALLING", "CALLBACK_REQUESTED"])
def test_confirm_again_only_updates_the_phone(status: str) -> None:
    assert confirm(status, now_ms=BEFORE, deadline_ms=DEADLINE) == Step(status, False, False)


@pytest.mark.parametrize("status", ["UNREACHABLE", "CALLING"])
def test_callback_starts_a_new_round(status: str) -> None:
    assert callback(status, now_ms=BEFORE, deadline_ms=DEADLINE) == Step("CALLBACK_REQUESTED", True, True)


@pytest.mark.parametrize("status", ["DETAILS_CONFIRMED", "CALLBACK_REQUESTED"])
def test_callback_when_a_call_is_due_is_a_no_op(status: str) -> None:
    assert callback(status, now_ms=BEFORE, deadline_ms=DEADLINE) == Step(status, False, False)


@pytest.mark.parametrize("event", [confirm, callback])
@pytest.mark.parametrize("status", ["UNCLAIMED", *PRE_DELIVERY])
def test_winner_actions_refused_at_and_after_the_deadline(event: object, status: str) -> None:
    for now in (DEADLINE, DEADLINE + 1):
        assert event(status, now_ms=now, deadline_ms=DEADLINE) == Refusal("DEADLINE_PASSED")  # type: ignore[operator]


def test_a_refused_status_beats_the_deadline() -> None:
    assert confirm("DELIVERED", now_ms=DEADLINE, deadline_ms=DEADLINE) == Refusal("STATUS")


# ---------------------------------------------------------------- attempts and the 2 h rule
def test_unreachable_after_two_no_answers_2h_apart() -> None:
    round_ = (_na(T0), _na(T0 + 2 * HOUR))
    assert unreachable(round_)
    assert after_attempt("CALLING", round_) == Step("UNREACHABLE", False, True, unreachable_entered=True)


def test_two_no_answers_under_2h_stay_calling() -> None:
    round_ = (_na(T0), _na(T0 + 2 * HOUR - 1))
    assert not unreachable(round_)
    assert after_attempt("CALLING", round_) == Step("CALLING", False, False)


def test_first_and_last_count_not_neighbours() -> None:
    """Three calls an hour apart: the first and the last are 2 h apart."""
    round_ = (_na(T0), _na(T0 + HOUR), _na(T0 + 2 * HOUR))
    assert after_attempt("CALLING", round_).status == "UNREACHABLE"  # type: ignore[union-attr]


def test_one_no_answer_is_never_enough() -> None:
    assert not unreachable((_na(T0),))
    assert not unreachable(())


def test_busy_does_not_count() -> None:
    round_ = (_na(T0), Attempt(T0 + 3 * HOUR, "BUSY"))
    assert not unreachable(round_)
    assert after_attempt("CALLING", round_) == Step("CALLING", False, False)


def test_reached_resets_the_count() -> None:
    round_ = (_na(T0), Attempt(T0 + HOUR, "REACHED"), _na(T0 + 3 * HOUR))
    assert not unreachable(round_)
    assert after_attempt("CALLING", round_).status == "CALLING"  # type: ignore[union-attr]
    later = (*round_, _na(T0 + 5 * HOUR))
    assert after_attempt("CALLING", later).status == "UNREACHABLE"  # type: ignore[union-attr]


def test_attempts_order_does_not_matter() -> None:
    assert unreachable((_na(T0 + 2 * HOUR), _na(T0)))
    assert not unreachable((_na(T0 + 3 * HOUR), Attempt(T0 + 2 * HOUR, "REACHED"), _na(T0)))


def test_wrong_number_is_unreachable_at_once() -> None:
    assert after_attempt("DETAILS_CONFIRMED", (Attempt(T0, "WRONG_NUMBER"),)) == Step(
        "UNREACHABLE", False, True, unreachable_entered=True
    )


def test_staying_unreachable_is_not_a_new_entry() -> None:
    step = after_attempt("UNREACHABLE", (_na(T0), _na(T0 + 3 * HOUR)))
    assert step == Step("UNREACHABLE", False, False, unreachable_entered=False)


@pytest.mark.parametrize("status", ["DELIVERY_AGREED", "OUT_FOR_DELIVERY"])
def test_attempts_during_delivery_are_only_logged(status: str) -> None:
    for outcome in OUTCOMES:
        last = Attempt(T0 + 3 * HOUR, outcome)  # type: ignore[arg-type]
        assert after_attempt(status, (_na(T0), last)) == Step(status, False, False)


def test_after_attempt_needs_the_new_attempt() -> None:
    with pytest.raises(ValueError, match="at least the new attempt"):
        after_attempt("CALLING", ())


def test_attempt_validates_its_outcome() -> None:
    with pytest.raises(ValueError, match="outcome"):
        Attempt(T0, "HUNG_UP")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        Attempt(float(T0), "BUSY")  # type: ignore[arg-type]


# ---------------------------------------------------------------- admin targets
def test_delivery_agreed_needs_a_reached_attempt() -> None:
    assert admin_set("CALLING", "DELIVERY_AGREED", (Attempt(T0, "BUSY"),)) == Refusal("NOT_REACHED")
    assert admin_set("CALLING", "DELIVERY_AGREED", ()) == Refusal("NOT_REACHED")
    assert admin_set("CALLING", "DELIVERY_AGREED", (Attempt(T0, "REACHED"),)) == Step(
        "DELIVERY_AGREED", False, True
    )


def test_a_new_slot_needs_no_new_call() -> None:
    assert admin_set("DELIVERY_AGREED", "DELIVERY_AGREED", ()) == Step("DELIVERY_AGREED", False, False)
    assert admin_set("OUT_FOR_DELIVERY", "DELIVERY_AGREED", ()) == Step("DELIVERY_AGREED", False, True)


@pytest.mark.parametrize("status", [s for s in CLAIM_STATUSES if s not in FINAL_STATUSES])
def test_forfeit_from_any_open_status(status: str) -> None:
    assert admin_set(status, "FORFEITED", ()) == Step("FORFEITED", False, True)


def test_unknown_inputs_raise() -> None:
    with pytest.raises(ValueError, match="status"):
        confirm("LOST", now_ms=BEFORE, deadline_ms=DEADLINE)
    with pytest.raises(ValueError, match="target"):
        admin_set("CALLING", "CALLING", ())  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        callback("CALLING", now_ms=float(BEFORE), deadline_ms=DEADLINE)  # type: ignore[arg-type]


@pytest.mark.parametrize("status", sorted(FINAL_STATUSES))
def test_final_statuses_absorb(status: str) -> None:
    assert ALLOWED_TRANSITIONS[status] == frozenset()
    for event in _EXPECTED[status]:
        assert isinstance(_run(status, event), Refusal)


# ---------------------------------------------------------------- deadline, purge, the queue
@pytest.mark.parametrize(
    ("status", "forfeits"),
    [("UNCLAIMED", True), ("UNREACHABLE", True)]
    + [(s, False) for s in CLAIM_STATUSES if s not in ("UNCLAIMED", "UNREACHABLE")],
)
def test_deadline_forfeits_unclaimed_and_unreachable_only(status: str, forfeits: bool) -> None:
    assert forfeits_at_deadline(status) is forfeits  # plan D1


def test_overdue() -> None:
    assert not is_overdue("CALLING", now_ms=BEFORE, deadline_ms=DEADLINE)
    assert is_overdue("CALLING", now_ms=DEADLINE, deadline_ms=DEADLINE)
    assert not is_overdue("DELIVERED", now_ms=DEADLINE + 1, deadline_ms=DEADLINE)
    assert not is_overdue("FORFEITED", now_ms=DEADLINE + 1, deadline_ms=DEADLINE)


def test_contact_purge_due_90_days_after_the_end() -> None:
    finished = T0
    assert not contact_purge_due(finished, finished + CONTACT_RETENTION_MS - 1)
    assert contact_purge_due(finished, finished + CONTACT_RETENTION_MS)
    assert not contact_purge_due(None, finished + 10 * CONTACT_RETENTION_MS)


def test_queue_rank_order() -> None:
    order = [
        "CALLBACK_REQUESTED",
        "DETAILS_CONFIRMED",
        "CALLING",
        "UNREACHABLE",
        "DELIVERY_AGREED",
        "OUT_FOR_DELIVERY",
    ]
    assert sorted(order, key=queue_rank) == order
    with pytest.raises(ValueError, match="not in the queue"):
        queue_rank("DELIVERED")


# ---------------------------------------------------------------- the award and the drop follow the claim
@pytest.mark.parametrize(
    ("claim", "award", "drop"),
    [
        ("UNCLAIMED", "UNCLAIMED", "AWARDED"),
        ("DELIVERED", "FULFILLED", "FULFILLED"),
        ("FORFEITED", "FORFEITED", "FORFEITED"),
    ]
    + [(s, "CLAIMED", "AWARDED") for s in ROW_STATUSES if s not in FINAL_STATUSES],
)
def test_award_and_drop_status_follow_the_claim(claim: str, award: str, drop: str) -> None:
    assert award_status_for(claim) == award
    assert drop_status_for(claim) == drop


def test_award_transitions() -> None:
    assert {
        "UNCLAIMED": frozenset({"CLAIMED", "FORFEITED"}),
        "CLAIMED": frozenset({"FULFILLED", "FORFEITED"}),
        "FULFILLED": frozenset(),
        "FORFEITED": frozenset(),
    } == AWARD_TRANSITIONS


# ---------------------------------------------------------------- B23d: the typed name and the editable flags
@pytest.mark.parametrize("status", CLAIM_STATUSES)
def test_details_editable(status: str) -> None:
    """`Claim.detailsEditable`: the winner may still post the claim (UNCLAIMED or before a delivery is
    agreed), before the deadline. Exactly when `confirm` wouldn't refuse."""
    open_now = status == "UNCLAIMED" or status in PRE_DELIVERY
    assert details_editable(status, now_ms=BEFORE, deadline_ms=DEADLINE) is open_now
    assert details_editable(status, now_ms=DEADLINE, deadline_ms=DEADLINE) is False
    for now in (BEFORE, DEADLINE):
        confirmed = not isinstance(confirm(status, now_ms=now, deadline_ms=DEADLINE), Refusal)
        assert details_editable(status, now_ms=now, deadline_ms=DEADLINE) is confirmed


@pytest.mark.parametrize("status", CLAIM_STATUSES)
def test_name_editable(status: str) -> None:
    """`Claim.nameEditable` (plan D11): only a typed name, and only while the details are editable."""
    editable = details_editable(status, now_ms=BEFORE, deadline_ms=DEADLINE)
    assert name_editable(status, typed=True, now_ms=BEFORE, deadline_ms=DEADLINE) is editable
    assert name_editable(status, typed=False, now_ms=BEFORE, deadline_ms=DEADLINE) is False
    assert name_editable(status, typed=True, now_ms=DEADLINE, deadline_ms=DEADLINE) is False


def test_details_editable_checks_its_inputs() -> None:
    with pytest.raises(ValueError):
        details_editable("NOPE", now_ms=BEFORE, deadline_ms=DEADLINE)
    with pytest.raises(TypeError):
        details_editable("CALLING", now_ms=1.5, deadline_ms=DEADLINE)  # type: ignore[arg-type]


def test_a_kyc_name_is_copied_and_locked() -> None:
    """D2: an account with a KYC name never sends one (NAME_LOCKED), also the same name."""
    assert claim_name(typed=False, current="Abebe Kebede", sent=None) == "Abebe Kebede"
    assert claim_name(typed=False, current="Abebe Kebede", sent="Abebe Kebede") == NameRefusal("NAME_LOCKED")
    assert claim_name(typed=False, current="Abebe Kebede", sent="Someone") == NameRefusal("NAME_LOCKED")
    with pytest.raises(ValueError, match="KYC name"):
        claim_name(typed=False, current=None, sent=None)


def test_a_typed_name_is_needed_once_then_kept_or_changed() -> None:
    """O16, D1: the first call of an account with no KYC name needs one; later calls keep it or change it."""
    assert claim_name(typed=True, current=None, sent=None) == NameRefusal("NAME_REQUIRED")
    assert claim_name(typed=True, current=None, sent="ሰላም ገብሬ") == "ሰላም ገብሬ"
    assert claim_name(typed=True, current="ሰላም ገብሬ", sent=None) == "ሰላም ገብሬ"
    assert claim_name(typed=True, current="ሰላም ገብሬ", sent="Selam G.") == "Selam G."


def test_a_name_refusal_names_only_its_reason() -> None:
    """A refusal is passed around and maybe printed: it never holds the name (rule 11)."""
    refusal = NameRefusal("NAME_REQUIRED")
    assert repr(refusal) == "NameRefusal(reason='NAME_REQUIRED')"
    with pytest.raises(ValueError):
        NameRefusal("SOMETHING")  # type: ignore[arg-type]

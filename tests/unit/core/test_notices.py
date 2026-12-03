"""`app.core.notices`: when reminders are due, which channels a notice uses, quiet hours and the copy (B10
§2.3); B22c: one reminder (T−15, O21), and the nudges a player on a break or excluded never gets."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.core.clock import to_ms
from app.core.limits import ADDIS_ABABA
from app.core.notices import (
    KINDS,
    LOCALES,
    MARKETING_WEEKLY_CAP,
    MARKETING_WINDOW_MS,
    REMINDER_KINDS,
    Prefs,
    channels,
    copy_locale,
    due_reminders,
    is_marketing,
    is_nudge,
    quiet_release_ms,
    reminder_expires_ms,
    render,
)

MIN = 60_000
START = to_ms(datetime(2026, 12, 1, 17, 0, tzinfo=UTC))  # 20:00 Addis
ALL_ON = Prefs(reminders_enabled=True, sms_reminders=True, new_drop_alerts=True)
ALL_OFF = Prefs(reminders_enabled=False, sms_reminders=False, new_drop_alerts=False)


def test_constants_follow_the_docs() -> None:
    assert MARKETING_WEEKLY_CAP == 3  # PRD §5.4: never more than 3 marketing messages a week
    assert MARKETING_WINDOW_MS == 7 * 24 * 60 * MIN  # plan D15: a rolling 7 days
    assert LOCALES == ("am", "en", "om")
    assert REMINDER_KINDS == ("REMINDER_15M", "REMINDER_1M")
    assert [k for k in KINDS if is_marketing(k)] == ["NEW_DROP"]


def test_nudges_are_reminders_and_alerts() -> None:
    """B22c: what a player on a break or excluded never gets; results, refunds and the claim still go."""
    assert [k for k in KINDS if is_nudge(k)] == ["REMINDER_15M", "REMINDER_1M", "NEW_DROP"]
    with pytest.raises(ValueError, match="kind"):
        is_nudge("OUTBID")


# ---------------------------------------------------------------- reminder windows (plan D11)
@pytest.mark.parametrize(
    ("offset_ms", "due"),
    [
        (-16 * MIN, ()),
        (-15 * MIN - 1, ()),
        (-15 * MIN, ("REMINDER_15M",)),
        (-12 * MIN, ("REMINDER_15M",)),
        (-10 * MIN - 1, ("REMINDER_15M",)),
        (-10 * MIN, ()),  # too late for "starts in 15 min": skipped, never sent late
        (-2 * MIN, ()),
        (-MIN, ()),  # B22c D1: no 1-minute reminder (O21: one, 15 minutes before)
        (-1, ()),
        (0, ()),
        (5 * MIN, ()),
    ],
)
def test_due_reminders_boundaries(offset_ms: int, due: tuple[str, ...]) -> None:
    assert due_reminders(START, START + offset_ms) == due


def test_reminders_expire_when_their_window_closes() -> None:
    assert reminder_expires_ms("REMINDER_15M", START) == START - 10 * MIN
    for kind in ("REMINDER_1M", "NEW_DROP"):  # B22c D1: the 1-minute reminder has no window any more
        with pytest.raises(ValueError, match="reminder"):
            reminder_expires_ms(kind, START)


def test_due_reminders_needs_ints() -> None:
    with pytest.raises(TypeError):
        due_reminders(float(START), START)  # type: ignore[arg-type]


# ---------------------------------------------------------------- channels (plan §2.3, D7)
@pytest.mark.parametrize(
    ("kind", "prefs", "refund", "expected"),
    [
        ("REMINDER_15M", ALL_ON, 0, ("PUSH", "SMS")),
        ("REMINDER_15M", Prefs(True, False, False), 0, ("PUSH",)),
        ("REMINDER_15M", Prefs(False, True, False), 0, ("SMS",)),
        ("REMINDER_15M", ALL_OFF, 0, ()),
        ("REMINDER_1M", ALL_ON, 0, ("PUSH",)),  # push only
        ("REMINDER_1M", ALL_OFF, 0, ()),
        ("RESULT_WON", ALL_OFF, 0, ("PUSH", "SMS")),  # always
        ("RESULT_LOST", ALL_ON, 0, ("PUSH", "SMS")),
        ("RESULT_LOST", ALL_OFF, 0, ()),
        ("NO_WINNER", Prefs(True, False, False), 0, ("PUSH",)),
        ("POSTPONED", ALL_OFF, 1000, ("PUSH", "SMS")),  # money moved: always
        ("CANCELLED", ALL_OFF, 1, ("PUSH", "SMS")),
        ("POSTPONED", ALL_OFF, 0, ()),  # a free drop: by the switches
        ("CANCELLED", Prefs(False, True, False), 0, ("SMS",)),
        ("NEW_DROP", ALL_ON, 0, ("PUSH",)),
        ("NEW_DROP", Prefs(True, True, False), 0, ()),
        ("CLAIM_UNREACHABLE", ALL_OFF, 0, ("PUSH", "SMS")),
    ],
)
def test_channels_with_push(kind: str, prefs: Prefs, refund: int, expected: tuple[str, ...]) -> None:
    assert channels(kind, prefs, push_available=True, refund_santim=refund) == expected


@pytest.mark.parametrize(
    ("kind", "prefs", "expected"),
    [
        ("REMINDER_15M", ALL_ON, ("SMS",)),
        ("REMINDER_1M", ALL_ON, ()),
        ("RESULT_WON", ALL_OFF, ("SMS",)),
        ("NEW_DROP", ALL_ON, ("SMS",)),  # push when available, else SMS
        ("NEW_DROP", ALL_OFF, ()),
    ],
)
def test_channels_without_push(kind: str, prefs: Prefs, expected: tuple[str, ...]) -> None:
    assert channels(kind, prefs, push_available=False) == expected


def test_channels_refuse_bad_input() -> None:
    with pytest.raises(ValueError, match="kind"):
        channels("OUTBID", ALL_ON, push_available=True)
    with pytest.raises(ValueError, match="refund"):
        channels("CANCELLED", ALL_ON, push_available=True, refund_santim=-1)
    with pytest.raises(TypeError):
        channels("CANCELLED", ALL_ON, push_available=True, refund_santim=1.0)  # type: ignore[arg-type]


# ---------------------------------------------------------------- quiet hours, Addis 23:00–07:00
def _addis(day: int, hour: int, minute: int = 0) -> int:
    return to_ms(datetime(2026, 12, day, hour, minute, tzinfo=ADDIS_ABABA))


@pytest.mark.parametrize(
    ("addis", "release"),
    [
        ((1, 22, 59), (1, 22, 59)),
        ((1, 23, 0), (2, 7, 0)),
        ((1, 23, 30), (2, 7, 0)),
        ((2, 0, 0), (2, 7, 0)),
        ((2, 3, 0), (2, 7, 0)),
        ((2, 6, 59), (2, 7, 0)),
        ((2, 7, 0), (2, 7, 0)),
        ((2, 12, 0), (2, 12, 0)),
    ],
)
def test_quiet_hours_release(addis: tuple[int, int, int], release: tuple[int, int, int]) -> None:
    assert quiet_release_ms(_addis(*addis)) == _addis(*release)


def test_addis_helper_is_right() -> None:
    assert _addis(1, 20) == START
    assert _addis(2, 0) == to_ms(datetime(2026, 12, 1, 21, 0, tzinfo=UTC))


# ---------------------------------------------------------------- copy
_PARAMS: dict[str, dict[str, object]] = {
    "REMINDER_15M": {"product": "Galaxy A17"},
    "REMINDER_1M": {"product": "Galaxy A17"},
    "RESULT_WON": {"product": "Galaxy A17"},
    "RESULT_LOST": {"product": "Galaxy A17", "winnerHandle": "Abel_77"},
    "NO_WINNER": {"product": "Galaxy A17"},
    "POSTPONED": {"product": "Galaxy A17", "refundSantim": 1000},
    "CANCELLED": {"product": "Galaxy A17", "refundSantim": 4300},
    "NEW_DROP": {"product": "Galaxy A17", "startAt": START, "entryFeeSantim": 1000},
    "CLAIM_UNREACHABLE": {"product": "Galaxy A17"},
}


def test_params_cover_every_kind() -> None:
    assert set(_PARAMS) == set(KINDS)


@pytest.mark.parametrize("locale", LOCALES)
@pytest.mark.parametrize("kind", KINDS)
def test_render_every_kind_every_locale(kind: str, locale: str) -> None:
    text = render(kind, locale, _PARAMS[kind], support_phone="+251 11 000 0000")
    assert "Galaxy A17" in text
    assert "{" not in text and "}" not in text
    assert len(text) <= 300  # two SMS segments at most
    if locale == "om":  # no Oromo copy yet: English (TDD §9)
        assert text == render(kind, "en", _PARAMS[kind], support_phone="+251 11 000 0000")


def test_render_en_copy() -> None:
    assert render("REMINDER_15M", "en", _PARAMS["REMINDER_15M"]) == (
        "Galaxy A17 drop starts in 15 min. Open DROP to be ready."  # B22c D3: no top-up in phase 1
    )
    assert render("REMINDER_15M", "am", _PARAMS["REMINDER_15M"]) == (
        "Galaxy A17 DROP በ15 ደቂቃ ውስጥ ይጀምራል። ዝግጁ ለመሆን DROPን ይክፈቱ።"
    )
    assert render("RESULT_LOST", "en", _PARAMS["RESULT_LOST"]) == "Galaxy A17 was won by Abel_77."
    assert render("CANCELLED", "en", _PARAMS["CANCELLED"]) == (
        "Galaxy A17 drop was cancelled. ETB 43 is back in your DROP balance."
    )
    assert render("POSTPONED", "en", {"product": "X", "refundSantim": 0}) == (
        "X drop is postponed. Join again for the new time."
    )
    assert render("NEW_DROP", "en", _PARAMS["NEW_DROP"]) == (
        "New on DROP: Galaxy A17, 01/12 20:00 (Addis time). Entry ETB 10."
    )
    assert render("NEW_DROP", "am", {**_PARAMS["NEW_DROP"], "entryFeeSantim": 0}).endswith("መግቢያ ነጻ።")


MOVED = {"product": "Galaxy A17", "refundSantim": 0, "startAt": START}  # B25: an admin moved the start


def test_postpone_copy_says_the_new_date_and_that_the_entry_carries_over() -> None:
    """B25 (O6, O28; the owner approved the English line, 1 Dec 2026): the new start in Addis time, the entry
    carried over and not refunded. The old funding gate's POSTPONED (no `startAt`) keeps its copy for rows
    queued before B25a removed the gate."""
    assert render("POSTPONED", "en", MOVED) == (
        "Galaxy A17 drop moved to 01/12 20:00 (Addis time). "
        "Your entry carries over to the new time; it isn't refunded."
    )
    assert render("POSTPONED", "am", MOVED) == (
        "Galaxy A17 DROP ወደ 01/12 20:00 (በአዲስ አበባ ሰዓት) ተዛውሯል። የመግቢያ ክፍያዎ ለአዲሱ ሰዓት ይቆያል፤ ተመላሽ አይደረግም።"
    )
    assert render("POSTPONED", "om", MOVED) == render("POSTPONED", "en", MOVED)
    for locale in LOCALES:
        assert len(render("POSTPONED", locale, MOVED)) <= 300  # two SMS segments at most
    # a refund wins (the funding gate never sends a start): its money line, never "carries over"
    assert "back in your DROP balance" in render("POSTPONED", "en", {**MOVED, "refundSantim": 1000})


def test_postpone_copy_needs_an_integer_start() -> None:
    with pytest.raises(TypeError):
        render("POSTPONED", "en", {**MOVED, "startAt": "2026-12-01T17:00:00.000Z"})


def test_postpone_channels_follow_the_switches() -> None:
    """Nothing refunded: the SMS by `smsReminders`, push by `remindersEnabled` (D13); not a nudge."""
    assert channels("POSTPONED", ALL_OFF, push_available=True, refund_santim=0) == ()
    assert not is_nudge("POSTPONED")


def test_unreachable_copy_with_and_without_a_support_line() -> None:
    with_line = render(
        "CLAIM_UNREACHABLE", "en", _PARAMS["CLAIM_UNREACHABLE"], support_phone="+251 11 000 0000"
    )
    assert with_line.endswith("or call +251 11 000 0000.")
    without = render("CLAIM_UNREACHABLE", "en", _PARAMS["CLAIM_UNREACHABLE"])
    assert "call +" not in without and without.endswith("'Call me again'.")


def test_render_refuses_bad_params() -> None:
    with pytest.raises(ValueError, match="winnerHandle"):
        render("RESULT_LOST", "en", {"product": "X"})
    with pytest.raises(TypeError):
        render("CANCELLED", "en", {"product": "X", "refundSantim": "10"})
    with pytest.raises(ValueError, match="refundSantim"):
        render("CANCELLED", "en", {"product": "X"})
    with pytest.raises(TypeError):
        render("REMINDER_1M", "en", {"product": 5})
    with pytest.raises(ValueError, match="kind"):
        render("OUTBID", "en", {"product": "X"})


def test_copy_locale() -> None:
    assert copy_locale("am") == "am"
    assert copy_locale("en") == "en"
    assert copy_locale("om") == "en"
    assert copy_locale("fr") == "en"

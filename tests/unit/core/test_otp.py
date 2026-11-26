"""B16: the phone login's pure rules (`app.core.otp`): the code, the SMS text, the caps and the lock.

The caps are the spec's 5 an hour and 10 a day **per number and client network**, rolling, plus a ceiling per
number whatever the network (plan §3.3: a stranger elsewhere can't spend the owner's codes).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.otp import (
    CODE_LENGTH,
    SMS_LOCALES,
    SMS_MAX_CHARS,
    CapLimits,
    Send,
    cap_retry_at,
    format_code,
    max_web_host_length,
    sms_text,
    wrong_try,
)

NOW = datetime(2026, 11, 26, 9, 0, tzinfo=UTC)
LIMITS = CapLimits(per_network_hour=5, per_network_day=10, per_number_day=20)


def _sends(*minutes_ago: float, same: bool = True) -> list[Send]:
    return [Send(NOW - timedelta(minutes=m), same_network=same) for m in minutes_ago]


# ---------------------------------------------------------------- the code
def test_code_is_six_ascii_digits() -> None:
    assert CODE_LENGTH == 6
    assert format_code(0) == "000000"
    assert format_code(42) == "000042"
    assert format_code(999_999) == "999999"


@pytest.mark.parametrize("bad", [-1, 1_000_000, True, 1.0, "12"])
def test_code_out_of_range_or_not_int(bad: object) -> None:
    with pytest.raises((ValueError, TypeError)):
        format_code(bad)  # type: ignore[arg-type]


# ---------------------------------------------------------------- the SMS
@pytest.mark.parametrize("locale", SMS_LOCALES)
def test_sms_ends_with_the_webotp_line(locale: str) -> None:
    text = sms_text("123456", locale, "app.drop.et")
    body, blank, webotp = text.rpartition("\n\n")
    assert blank == "\n\n" and webotp == "@app.drop.et #123456"
    assert "123456" in body and "\n" not in body
    assert len(text) <= SMS_MAX_CHARS


def test_sms_locales_are_the_contracts() -> None:
    assert set(SMS_LOCALES) == {"am", "en", "om"}


def test_sms_refuses_an_unknown_locale_or_a_bad_code() -> None:
    with pytest.raises(ValueError, match="locale"):
        sms_text("123456", "fr", "app.drop.et")
    with pytest.raises(ValueError, match="code"):
        sms_text("12345", "en", "app.drop.et")
    with pytest.raises(ValueError, match="code"):
        sms_text("١٢٣٤٥٦", "en", "app.drop.et")  # Arabic-Indic digits are digits, but not ASCII


def test_sms_refuses_a_text_over_70() -> None:
    longest = max_web_host_length()
    assert longest >= 25  # room for a real host such as app.drop.et
    host = "a" * longest
    assert max(len(sms_text("123456", loc, host)) for loc in SMS_LOCALES) == SMS_MAX_CHARS
    with pytest.raises(ValueError, match="70"):
        sms_text("123456", "om", host + "a")


def test_sms_never_carries_the_code_twice_in_the_first_line_only() -> None:
    # the code is in the message and in the WebOTP line, nowhere else
    assert sms_text("987654", "en", "app.drop.et").count("987654") == 2


# ---------------------------------------------------------------- the caps
def test_nothing_sent_is_allowed() -> None:
    assert cap_retry_at([], NOW, LIMITS) is None


def test_four_in_the_hour_allows_a_fifth() -> None:
    assert cap_retry_at(_sends(1, 2, 3, 4), NOW, LIMITS) is None


def test_five_in_the_hour_waits_for_the_oldest_to_leave() -> None:
    assert cap_retry_at(_sends(1, 2, 3, 4, 50), NOW, LIMITS) == NOW + timedelta(minutes=10)


def test_the_hour_is_rolling() -> None:
    assert cap_retry_at(_sends(1, 2, 3, 4, 60), NOW, LIMITS) is None  # exactly an hour ago has left


def test_ten_in_a_day_waits_for_the_oldest_of_the_day() -> None:
    day = _sends(*(90 + 60 * i for i in range(10)))  # 1.5 h … 10.5 h ago
    assert cap_retry_at(day, NOW, LIMITS) == NOW + timedelta(hours=24) - timedelta(minutes=90 + 60 * 9)


def test_other_networks_dont_count_toward_this_ones() -> None:
    others = _sends(*range(1, 11), same=False)  # a stranger elsewhere spent ten in ten minutes
    assert cap_retry_at(others, NOW, LIMITS) is None


def test_the_number_ceiling_counts_every_network() -> None:
    """This network had one code in the last hour, and other networks filled the ceiling: it waits for the
    earlier of the ceiling freeing up and its own hour passing (the floor)."""
    mine = _sends(30, 200, same=True)
    others = _sends(*(1 + i for i in range(18)), same=False)
    assert cap_retry_at([*mine, *others], NOW, LIMITS) == NOW + timedelta(minutes=30)


def test_the_ceiling_frees_up_before_the_floor() -> None:
    mine = _sends(59, same=True)  # this network's hour ends in 1 min…
    others = _sends(*(24 * 60 - 0.5, *(1 + i for i in range(18))), same=False)  # …the ceiling in 30 s
    assert cap_retry_at([*mine, *others], NOW, LIMITS) == NOW + timedelta(seconds=30)


def test_a_network_under_its_floor_passes_the_ceiling() -> None:
    """Security review MAJOR 1: a stranger who filled the number's 20 from other networks can't keep the
    owner's network (no code in the last hour) out."""
    others = _sends(*(1 + 3 * i for i in range(20)), same=False)
    assert cap_retry_at(others, NOW, LIMITS) is None
    mine_earlier = _sends(61, 120, same=True)  # older than an hour: still under the floor
    assert cap_retry_at([*mine_earlier, *others], NOW, LIMITS) is None


def test_the_floor_never_lifts_the_networks_own_caps() -> None:
    day = _sends(*(90 + 60 * i for i in range(10)))  # this network spent its 10 a day, none in the last hour
    assert cap_retry_at(day, NOW, LIMITS) is not None


def test_older_than_a_day_never_counts() -> None:
    assert cap_retry_at(_sends(*(24 * 60 + i for i in range(30))), NOW, LIMITS) is None


def test_limits_must_be_positive_and_ordered() -> None:
    with pytest.raises(ValueError):
        CapLimits(per_network_hour=0, per_network_day=10, per_number_day=20)
    with pytest.raises(ValueError):
        CapLimits(per_network_hour=5, per_network_day=4, per_number_day=20)
    with pytest.raises(ValueError):
        CapLimits(per_network_hour=5, per_network_day=10, per_number_day=9)
    with pytest.raises(ValueError):
        CapLimits(per_network_hour=2, per_network_day=10, per_number_day=20, network_floor_hour=3)
    with pytest.raises(ValueError):
        CapLimits(per_network_hour=2, per_network_day=10, per_number_day=20, network_floor_hour=0)


@given(
    ages=st.lists(st.integers(min_value=0, max_value=2 * 24 * 3600), max_size=40),
    same=st.lists(st.booleans(), min_size=40, max_size=40),
)
def test_retry_at_is_in_the_future_and_then_allowed(ages: list[int], same: list[bool]) -> None:
    sends = [Send(NOW - timedelta(seconds=a), same_network=s) for a, s in zip(ages, same, strict=False)]
    retry = cap_retry_at(sends, NOW, LIMITS)
    if retry is None:
        return
    assert retry > NOW
    assert cap_retry_at(sends, retry, LIMITS) is None  # nothing new sent meanwhile: allowed again then


# ---------------------------------------------------------------- the lock
def test_wrong_tries_count_down_then_lock() -> None:
    assert wrong_try(0, max_tries=3) == (1, 2, False)
    assert wrong_try(1, max_tries=3) == (2, 1, False)
    assert wrong_try(2, max_tries=3) == (0, 0, True)  # the 3rd in a row locks; the count starts again


def test_wrong_try_refuses_nonsense() -> None:
    with pytest.raises(ValueError):
        wrong_try(-1, max_tries=3)
    with pytest.raises(ValueError):
        wrong_try(0, max_tries=0)
    with pytest.raises(ValueError):
        wrong_try(3, max_tries=3)  # a count at the max would have locked already

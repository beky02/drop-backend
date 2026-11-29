"""Phone masking never reveals more than the first national digit and the last two (TDD §8.2); the owner's own
mask (B22d, O15) the first and the last three."""

from __future__ import annotations

import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.phone import mask_msisdn, own_phone_mask, public_phone_mask
from tests.property._settings import PROPERTY

VALID = r"\+251[79][0-9]{8}"
msisdns = st.from_regex(VALID, fullmatch=True)


def _error(text: str) -> str:
    with pytest.raises(ValueError) as exc:
        mask_msisdn(text)
    return str(exc.value)


FIXED_MESSAGE = _error("x")


@PROPERTY
@given(msisdns)
def test_mask_reveals_only_first_and_last_two(msisdn: str) -> None:
    national = msisdn[4:]
    masked = mask_msisdn(msisdn)
    assert masked == f"+251 {national[0]}•• ••• •{national[-2:]}"
    assert [c for c in masked[4:] if c.isdigit()] == [national[0], *national[-2:]]


@PROPERTY
@given(st.one_of(st.text(max_size=20), st.from_regex(r"\+?(251|0)?[0-9]{6,11}", fullmatch=True)))
def test_mask_rejects_and_never_echoes(text: str) -> None:
    if re.fullmatch(VALID, text):
        return
    # the message is the same constant for every input, so nothing of the input can leak into logs
    assert _error(text) == FIXED_MESSAGE


@PROPERTY
@given(msisdns, st.one_of(st.booleans(), st.none(), st.integers(), st.text(max_size=6)))
def test_public_mask_only_for_the_bool_true(msisdn: str, flag: object) -> None:
    shown = public_phone_mask(msisdn, show_masked_phone=flag)  # type: ignore[arg-type]
    assert (shown is not None) == (flag is True)


@PROPERTY
@given(msisdns)
def test_own_mask_reveals_only_first_and_last_three(msisdn: str) -> None:
    national = msisdn[4:]
    masked = own_phone_mask(msisdn)
    assert masked == f"+251 {national[0]}•• ••• {national[-3:]}"
    assert [c for c in masked[4:] if c.isdigit()] == [national[0], *national[-3:]]


@PROPERTY
@given(st.one_of(st.text(max_size=20), st.from_regex(r"\+?(251|0)?[0-9]{6,11}", fullmatch=True)))
def test_own_mask_rejects_with_the_same_message(text: str) -> None:
    if re.fullmatch(VALID, text):
        return
    with pytest.raises(ValueError) as exc:
        own_phone_mask(text)
    assert str(exc.value) == FIXED_MESSAGE

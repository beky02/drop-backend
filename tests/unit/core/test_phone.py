from __future__ import annotations

import pytest

from app.core.phone import mask_msisdn, public_phone_mask


def test_mask_matches_spec_example() -> None:
    assert mask_msisdn("+251912345142") == "+251 9•• ••• •42"


def test_mask_keeps_real_first_digit() -> None:
    assert mask_msisdn("+251712345107") == "+251 7•• ••• •07"


@pytest.mark.parametrize(
    "bad",
    [
        "0912345142",  # national format
        "251912345142",  # no plus
        "+25191234514",  # too short
        "+2519123451422",  # too long
        "+251812345142",  # not a mobile prefix
        "+251 912 345 142",  # spaced
        "+25191234514x",
        "+251٩١٢٣٤٥١٤٢",  # non-ASCII digits
        "",
    ],
)
def test_mask_rejects_non_e164_without_echoing_input(bad: str) -> None:
    with pytest.raises(ValueError) as exc:
        mask_msisdn(bad)
    if bad:
        assert bad not in str(exc.value)
    assert "142" not in str(exc.value)


def test_public_mask_is_opt_in() -> None:
    assert public_phone_mask("+251912345142", show_masked_phone=True) == "+251 9•• ••• •42"
    assert public_phone_mask("+251912345142", show_masked_phone=False) is None


def test_public_mask_hidden_never_parses() -> None:
    # a malformed stored number must not break the feed for a user who keeps their number hidden
    assert public_phone_mask("garbage", show_masked_phone=False) is None

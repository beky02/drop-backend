from __future__ import annotations

import re

import pytest

from app.core.phone import mask_msisdn, normalize_msisdn, own_phone_mask, public_phone_mask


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
        "+251９１２３４５１４２",  # fullwidth digits
        "+251912345142\n",  # guards against a regression from fullmatch to match/$
        "\n+251912345142",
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


def test_mask_rejects_non_str() -> None:
    with pytest.raises(ValueError, match=r"E\.164"):
        mask_msisdn(251912345142)  # type: ignore[arg-type]


@pytest.mark.parametrize("flag", ["false", "False", "0", "true", 1, [0], None])
def test_public_mask_needs_the_bool_true(flag: object) -> None:
    # a pref read back from a cache or an Any-typed row must not opt anyone in
    assert public_phone_mask("+251912345142", show_masked_phone=flag) is None  # type: ignore[arg-type]


@pytest.mark.parametrize("stored", ["251912345142", "0912345142", "garbage"])
def test_public_mask_fails_closed_on_malformed_number(stored: str) -> None:
    # one badly stored number must not break the snapshot for every viewer, nor leak anything
    assert public_phone_mask(stored, show_masked_phone=True) is None


def test_public_mask_hidden_never_parses() -> None:
    # a malformed stored number must not break the feed for a user who keeps their number hidden
    assert public_phone_mask("garbage", show_masked_phone=False) is None


# ---------------------------------------------------------------- own_phone_mask (B22d, O15)
def test_own_mask_shows_the_last_three() -> None:
    assert own_phone_mask("+251912345642") == "+251 9•• ••• 642"
    assert own_phone_mask("+251712345107") == "+251 7•• ••• 107"  # the real first digit (Safaricom)


def test_own_mask_matches_the_contract_pattern() -> None:
    assert re.fullmatch(r"\+251 [0-9]•• ••• [0-9]{3}", own_phone_mask("+251900000001"))


@pytest.mark.parametrize(
    "bad",
    [
        "0912345642",
        "251912345642",
        "+25191234564",
        "+2519123456422",
        "+251812345642",
        "+251 912 345 642",
        "+251٩١٢٣٤٥٦٤٢",
        "+251912345642\n",
        "",
    ],
)
def test_own_mask_rejects_non_e164_without_echoing_input(bad: str) -> None:
    with pytest.raises(ValueError) as exc:
        own_phone_mask(bad)
    if bad:
        assert bad not in str(exc.value)
    assert "642" not in str(exc.value)


def test_own_mask_rejects_non_str() -> None:
    with pytest.raises(ValueError, match=r"E\.164"):
        own_phone_mask(251912345642)  # type: ignore[arg-type]


# ---------------------------------------------------------------- normalize_msisdn (B04: telebirr → E.164)
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("251912345642", "+251912345642"),  # telebirr's usual form
        ("+251912345642", "+251912345642"),
        ("0912345642", "+251912345642"),  # national
        ("912345642", "+251912345642"),  # national without the trunk 0
        ("00251912345642", "+251912345642"),
        ("251712345607", "+251712345607"),  # Safaricom
        (" 251912345642 ", "+251912345642"),  # surrounding whitespace only
    ],
)
def test_normalize_msisdn(raw: str, expected: str) -> None:
    assert normalize_msisdn(raw) == expected
    assert mask_msisdn(normalize_msisdn(raw))  # always maskable


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "251812345642",  # not a mobile prefix
        "25191234564",  # too short
        "2519123456422",  # too long
        "+251 912 345 642",  # inner spaces are not normalised (telebirr never sends them)
        "251٩١٢٣٤٥٦٤٢",  # non-ASCII digits
        "+1912345642",
        "abc",
    ],
)
def test_normalize_msisdn_rejects_without_echo(bad: str) -> None:
    with pytest.raises(ValueError) as exc:
        normalize_msisdn(bad)
    if bad.strip():
        assert bad.strip() not in str(exc.value)


def test_normalize_msisdn_requires_str() -> None:
    with pytest.raises(ValueError, match="not an Ethiopian mobile"):
        normalize_msisdn(251912345642)  # type: ignore[arg-type]

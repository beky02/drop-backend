"""core/ledger_labels.py (B09): the wallet history in plain language, in the user's language; B24: its groups
and the search's reference prefix."""

from __future__ import annotations

import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core import drop_codes
from app.core.ledger_labels import (
    LEDGER_GROUPS,
    LEDGER_TYPES,
    Q_MAX_LEN,
    Q_PATTERN,
    REFERENCE_PATTERN,
    group_types,
    ledger_group,
    ledger_label,
    reference_prefix,
)
from app.modules.wallet.interface import LedgerType

ETHIOPIC = re.compile("[\\u1200-\\u137f]")


def test_every_ledger_type_has_a_label() -> None:
    assert set(LEDGER_TYPES) == {t.value for t in LedgerType}


@pytest.mark.parametrize("locale", ["am", "en", "om"])
@pytest.mark.parametrize("type_", sorted(LEDGER_TYPES))
def test_label_in_each_locale(type_: str, locale: str) -> None:
    label = ledger_label(type_, locale, bid_number=3, product="Galaxy A17")
    assert label
    assert "{" not in label
    assert "_" not in label
    words = label.replace("Galaxy A17", "")
    assert bool(ETHIOPIC.search(words)) is (locale == "am")


def test_contract_example() -> None:
    assert ledger_label("BID_DEBIT", "en", bid_number=3, product="Galaxy A17") == "Bid #3 · Galaxy A17"


def test_oromo_gets_english_for_now() -> None:
    assert ledger_label("TOPUP_CREDIT", "om") == ledger_label("TOPUP_CREDIT", "en")


def test_without_the_parts() -> None:
    assert ledger_label("BID_DEBIT", "en") == "Bid"
    assert ledger_label("ENTRY_FEE_DEBIT", "en") == "Entry fee"
    assert ledger_label("BID_DEBIT", "en", bid_number=2) == "Bid #2"
    assert ledger_label("TOPUP_CREDIT", "en", bid_number=2, product="x") == "Top-up from telebirr"


def test_test_credit_is_demo_money() -> None:
    """B16a: TEST_CREDIT is the demo money sign-up and admins credit (the spec's label)."""
    assert ledger_label("TEST_CREDIT", "en") == "Demo money"
    assert ledger_label("TEST_CREDIT", "om") == "Demo money"
    assert ledger_label("TEST_CREDIT", "en", bid_number=2, product="x") == "Demo money"


def test_unknown_type_refused() -> None:
    with pytest.raises(ValueError):
        ledger_label("MYSTERY", "en")


# ------------------------------------------------------------------ B24: groups and the search's prefix
GROUP_OF = {
    "TOPUP_CREDIT": "TOPUP",
    "TEST_CREDIT": "TOPUP",  # "Demo money"
    "ENTRY_FEE_DEBIT": "ENTRY",
    "BID_DEBIT": "BID",
    "ENTRY_FEE_REFUND": "REFUND",
    "DROP_CANCEL_REFUND": "REFUND",
    "DISPUTE_REFUND": "REFUND",
    "ADMIN_ADJUSTMENT": "OTHER",
}


@pytest.mark.parametrize(("type_", "group"), sorted(GROUP_OF.items()))
def test_every_type_has_its_group(type_: str, group: str) -> None:
    """The contract's `LedgerEntry.group` (A9): TEST_CREDIT under TOPUP, ADMIN_ADJUSTMENT under OTHER."""
    assert ledger_group(type_) == group


def test_groups_partition_the_types() -> None:
    assert set(GROUP_OF) == set(LEDGER_TYPES)
    assert LEDGER_GROUPS == ("TOPUP", "ENTRY", "BID", "REFUND", "OTHER")  # the contract's enum, in its order
    seen: list[str] = []
    for group in LEDGER_GROUPS:
        types = group_types(group)
        assert types and list(types) == sorted(types)
        assert all(ledger_group(t) == group for t in types)
        seen += types
    assert sorted(seen) == sorted(LEDGER_TYPES)


@pytest.mark.parametrize("bad", ["MYSTERY", "", "bid_debit"])
def test_unknown_type_or_group_refused(bad: str) -> None:
    with pytest.raises(ValueError):
        ledger_group(bad)
    with pytest.raises(ValueError):
        group_types(bad.upper() or "NONE")
    with pytest.raises(ValueError):
        group_types("bid")


@pytest.mark.parametrize(
    ("q", "prefix"),
    [
        ("drp-7k2q9-b04", "DRP-7K2Q9-B04"),  # ignoring case
        ("DRP-7K2Q9", "DRP-7K2Q9"),
        ("D", "D"),  # DRP-… and DEMO-…
        ("demo-9a", "DEMO-9A"),
        ("TB-", "TB-"),
        ("adj", "ADJ"),
        ("zzz", "ZZZ"),  # finds nothing, but it's a prefix like any other
        ("-", "-"),
        # a whole drop code as `GET /drops/by-code/{code}` reads it stands for its references (P2)
        ("DR-7K2Q9", "DRP-7K2Q9"),
        ("dr-7k2q9", "DRP-7K2Q9"),
        ("7k2q9", "DRP-7K2Q9"),
        ("DR7K2Q9", "DRP-7K2Q9"),
        ("dr-7k2qo", "DRP-7K2Q0"),  # Crockford's look-alikes, as the by-code route reads them
        ("7KLQI", "DRP-7K1Q1"),
        # nothing else (drop-frontend, 28 Nov 2026): a partial code or more after it is a plain prefix
        ("DR-", "DR-"),
        ("dr-7k", "DR-7K"),
        ("DR-7K2Q9-B04", "DR-7K2Q9-B04"),
        ("DR", "DR"),  # a prefix of DRP-
        ("DR7K", "DR7K"),  # not a code (4 characters): a plain prefix (finds nothing)
        ("drp-7k2qo-e", "DRP-7K2QO-E"),  # look-alikes only in a whole code: finds nothing
    ],
)
def test_reference_prefix_cases(q: str, prefix: str) -> None:
    assert reference_prefix(q) == prefix


@pytest.mark.parametrize(
    "bad", ["", " ", "DRP 7K", "%", "_", "DRP-%", "ß", "é", "a" * 33, "DRP-7K\n", 7, None]
)
def test_reference_prefix_refuses_what_the_contract_refuses(bad: object) -> None:
    """The router's pattern is the same `Q_PATTERN`; core refuses on its own too (no wildcard reaches SQL)."""
    with pytest.raises(ValueError):
        reference_prefix(bad)  # type: ignore[arg-type]


def test_q_pattern_is_the_contracts() -> None:
    assert Q_PATTERN == "^[A-Za-z0-9-]{1,32}$"
    assert Q_MAX_LEN == 32


_CODE = st.text(alphabet=drop_codes.ALPHABET, min_size=5, max_size=5)
_HEX6 = st.text(alphabet="0123456789ABCDEF", min_size=6, max_size=6)
_REFERENCE = st.one_of(
    st.builds(lambda c, n: f"DRP-{c}-B{n:02d}", _CODE, st.integers(1, 10)),
    st.builds(lambda c: f"DRP-{c}-E", _CODE),
    st.builds(lambda kind, tag: f"{kind}-{tag}", st.sampled_from(["TB", "DEMO", "ADJ"]), _HEX6),
)


@given(reference=_REFERENCE, data=st.data())
def test_no_prefix_of_a_reference_is_lost(reference: str, data: st.DataObject) -> None:
    """Reading codes never takes a match away: every prefix of a real reference, in any case, still finds it
    (no prefix of one reads as a drop code: each has a `-` at index 2 to 4)."""
    k = data.draw(st.integers(1, len(reference)))
    q = "".join(data.draw(st.sampled_from([ch.lower(), ch])) for ch in reference[:k])
    assert reference.startswith(reference_prefix(q))
    assert reference_prefix(q) == reference[:k]


@given(reference=_REFERENCE)
def test_references_fit_the_contracts_pattern(reference: str) -> None:
    assert re.fullmatch(REFERENCE_PATTERN.strip("^$"), reference)


@pytest.mark.parametrize(
    "bad", ["DRP-7K2Q9-B4", "DRP-7K2QU-E", "drp-7k2q9-e", "TB-9a27f1", "DEMO-9A27F", "ADJ-9A27F1-", "X-9A"]
)
def test_reference_pattern_refuses_near_misses(bad: str) -> None:
    assert not re.fullmatch(REFERENCE_PATTERN.strip("^$"), bad)


@given(code=_CODE, data=st.data())
def test_a_typed_code_finds_its_references(code: str, data: st.DataObject) -> None:
    typed = data.draw(st.sampled_from([f"DR-{code}", f"dr-{code.lower()}", code, code.lower(), f"DR{code}"]))
    prefix = reference_prefix(typed)
    assert prefix == f"DRP-{code}"
    assert f"DRP-{code}-B04".startswith(prefix) and f"DRP-{code}-E".startswith(prefix)


@given(q=st.from_regex(r"\A[A-Za-z0-9-]{1,32}\Z"))
def test_prefix_is_upper_case_ascii(q: str) -> None:
    prefix = reference_prefix(q)
    assert re.fullmatch("[A-Z0-9-]{1,32}", prefix), prefix

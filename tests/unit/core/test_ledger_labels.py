"""core/ledger_labels.py (B09): the wallet history in plain language, in the user's language."""

from __future__ import annotations

import re

import pytest

from app.core.ledger_labels import LEDGER_TYPES, ledger_label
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

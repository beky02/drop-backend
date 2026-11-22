"""Plain-language wallet history labels (PRD S6: "Bid #3 · Galaxy A17"; B09 plan D25).

The Amharic is a draft for the native-speaker copy review (TDD §11.3 M6). `om` gets English until there is
an Afaan Oromo copy, as Share does.
"""

from __future__ import annotations

from typing import Final

_EN: Final[dict[str, str]] = {
    "TOPUP_CREDIT": "Top-up from telebirr",
    "ENTRY_FEE_DEBIT": "Entry fee",
    "ENTRY_FEE_REFUND": "Entry fee back",
    "BID_DEBIT": "Bid",
    "DROP_CANCEL_REFUND": "Refund for bid",
    "DISPUTE_REFUND": "Refund after your report",
    "RETURN_TO_TELEBIRR_DEBIT": "Returned to telebirr",
    "RETURN_REVERSAL": "Return to telebirr failed: money is back",
    "ADMIN_ADJUSTMENT": "Balance correction",
    "TEST_CREDIT": "Test credit",
}
_AM: Final[dict[str, str]] = {
    "TOPUP_CREDIT": "ከቴሌብር የተሞላ",
    "ENTRY_FEE_DEBIT": "የመግቢያ ክፍያ",
    "ENTRY_FEE_REFUND": "የተመለሰ የመግቢያ ክፍያ",
    "BID_DEBIT": "ጨረታ",
    "DROP_CANCEL_REFUND": "የተመለሰ የጨረታ ክፍያ",
    "DISPUTE_REFUND": "ከቅሬታ በኋላ የተመለሰ",
    "RETURN_TO_TELEBIRR_DEBIT": "ወደ ቴሌብር የተመለሰ",
    "RETURN_REVERSAL": "ወደ ቴሌብር መመለስ አልተሳካም፤ ገንዘቡ ተመልሷል",
    "ADMIN_ADJUSTMENT": "የሂሳብ ማስተካከያ",
    "TEST_CREDIT": "የሙከራ ገንዘብ",
}
LEDGER_TYPES: Final = frozenset(_EN)
_WITH_BID_NUMBER: Final = frozenset({"BID_DEBIT", "DROP_CANCEL_REFUND"})
_WITH_PRODUCT: Final = _WITH_BID_NUMBER | {"ENTRY_FEE_DEBIT", "ENTRY_FEE_REFUND"}


def ledger_label(
    type_: str, locale: str, *, bid_number: int | None = None, product: str | None = None
) -> str:
    """The label of one ledger line. A missing bid number or product is simply left out."""
    if type_ not in LEDGER_TYPES:
        raise ValueError("unknown ledger type")
    text = (_AM if locale == "am" else _EN)[type_]
    if bid_number is not None and type_ in _WITH_BID_NUMBER:
        text = f"{text} #{bid_number}"
    if product and type_ in _WITH_PRODUCT:
        text = f"{text} · {product}"
    return text

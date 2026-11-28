"""Plain-language wallet history labels (PRD S6: "Bid #3 · Galaxy A17"; B09 plan D25), and B24's groups and
search (contract 0.13.12 `LedgerEntry.group`, `GET /wallet/ledger?group=&q=`).

The Amharic is a draft for the native-speaker copy review (TDD §11.3 M6). `om` gets English until there is
an Afaan Oromo copy, as Share does.

The references themselves (`DRP-7K2Q9-B04`, `DRP-7K2Q9-E`, `TB-`/`DEMO-`/`ADJ-` + 6 hex) are built by the
wallet's page statement, once, so the field and the `q` filter read the same column; `reference_prefix` only
turns what was typed into the prefix that column must start with.
"""

from __future__ import annotations

import re
from typing import Final, Literal, get_args

from app.core import drop_codes

_EN: Final[dict[str, str]] = {
    "TOPUP_CREDIT": "Top-up from telebirr",
    "ENTRY_FEE_DEBIT": "Entry fee",
    "ENTRY_FEE_REFUND": "Entry fee back",
    "BID_DEBIT": "Bid",
    "DROP_CANCEL_REFUND": "Refund for bid",
    "DISPUTE_REFUND": "Refund after your report",
    "ADMIN_ADJUSTMENT": "Balance correction",
    "TEST_CREDIT": "Demo money",  # B16a: the demo money of sign-up and the admin test credit
}
_AM: Final[dict[str, str]] = {
    "TOPUP_CREDIT": "ከቴሌብር የተሞላ",
    "ENTRY_FEE_DEBIT": "የመግቢያ ክፍያ",
    "ENTRY_FEE_REFUND": "የተመለሰ የመግቢያ ክፍያ",
    "BID_DEBIT": "ጨረታ",
    "DROP_CANCEL_REFUND": "የተመለሰ የጨረታ ክፍያ",
    "DISPUTE_REFUND": "ከቅሬታ በኋላ የተመለሰ",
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


# ------------------------------------------------------------------ B24: the history's tabs and its search
LedgerGroup = Literal["TOPUP", "ENTRY", "BID", "REFUND", "OTHER"]  # the contract's enum, in its order
LEDGER_GROUPS: Final[tuple[LedgerGroup, ...]] = get_args(LedgerGroup)
_GROUP_OF: Final[dict[str, LedgerGroup]] = {
    "TOPUP_CREDIT": "TOPUP",
    "TEST_CREDIT": "TOPUP",  # demo money sits with the top-ups (A9)
    "ENTRY_FEE_DEBIT": "ENTRY",
    "BID_DEBIT": "BID",
    "ENTRY_FEE_REFUND": "REFUND",
    "DROP_CANCEL_REFUND": "REFUND",
    "DISPUTE_REFUND": "REFUND",
    "ADMIN_ADJUSTMENT": "OTHER",
}


def ledger_group(type_: str) -> LedgerGroup:
    """The history tab a ledger type belongs to."""
    group = _GROUP_OF.get(type_)
    if group is None:
        raise ValueError("unknown ledger type")
    return group


def group_types(group: str) -> tuple[str, ...]:
    """The ledger types of one group, sorted (`?group=` keeps these)."""
    if group not in LEDGER_GROUPS:
        raise ValueError("unknown ledger group")
    return tuple(sorted(t for t, g in _GROUP_OF.items() if g == group))


# The contract's `LedgerEntry.reference` pattern: what the page statement builds (`wallet/repo._PAGE_HEAD`).
REFERENCE_PATTERN: Final = "^(DRP-[0-9A-HJKMNP-TV-Z]{5}-(E|B[0-9]{2})|(TB|DEMO|ADJ)-[0-9A-F]{6})$"
Q_MAX_LEN: Final = 32
Q_PATTERN: Final = f"^[A-Za-z0-9-]{{1,{Q_MAX_LEN}}}$"  # the contract's `q` pattern (the router's too)
_Q: Final = re.compile(f"[A-Za-z0-9-]{{1,{Q_MAX_LEN}}}")
DROP_REFERENCE: Final = "DRP-"


def reference_prefix(q: str) -> str:
    """What a `reference` must start with to match the search `q`, in upper case.

    A drop's code, read as `GET /drops/by-code/{code}` reads it (`DR-7K2Q9`, `dr-7k2q9`, `7K2Q9`,
    look-alikes), stands for that drop's references (`DRP-7K2Q9`), and a `DR-` prefix for `DRP-` (`DR-7K` →
    `DRP-7K`). Neither takes a match away: no prefix of a reference reads as a code or starts with `DR-` (each
    has a `-` at index 2 to 4). Anything else is a plain prefix. Only `Q_PATTERN`'s characters: no LIKE
    wildcard ever comes out."""
    if type(q) is not str or _Q.fullmatch(q) is None:
        raise ValueError(f"q must be 1-{Q_MAX_LEN} letters, digits or '-'")
    code = drop_codes.parse(q)
    if code is not None:
        return DROP_REFERENCE + code.removeprefix(drop_codes.PREFIX)
    text = q.upper()
    if text.startswith(drop_codes.PREFIX):
        return DROP_REFERENCE + text.removeprefix(drop_codes.PREFIX)
    return text

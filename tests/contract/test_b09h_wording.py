"""B09h: each sentence found false or imprecise is gone, and its correction is where it was.

This can't show that a sentence is true: `test_b09h_statements.py` pins the behaviour behind each one, and a
reader has to do the rest. It only stops the known wrong sentences from coming back.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import reduce
from typing import Any, Final

import pytest

from tests.conftest import CONTRACTS

Doc = dict[str, Any]


def _one_line(value: str) -> str:
    return " ".join(value.split())


def _changelog() -> str:
    return (CONTRACTS / "CHANGELOG.md").read_text(encoding="utf-8")


def _entry(version: str) -> str:
    found = re.search(rf"^## {re.escape(version)} .*?(?=^## |\Z)", _changelog(), re.MULTILINE | re.DOTALL)
    assert found is not None, version
    return found.group()


@dataclass(frozen=True)
class Fix:
    at: tuple[str, ...] | str  # a description's path in openapi.yaml, or a changelog entry's version
    gone: str
    says: str


TOPUPS: Final = ("paths", "/wallet/topups", "post")
WEBHOOK: Final = ("paths", "/webhooks/telebirr/payment", "post")
ORDER: Final = ("components", "schemas", "TopupOrder", "properties")
CANCEL_409: Final = ("paths", "/admin/drops/{dropId}/{action}", "post", "responses", "409")

FIXES: Final[dict[str, Fix]] = {
    "K1": Fix(
        TOPUPS,
        "After that only the daily settlement check",
        "It starts asking again at any age, also after it stopped",
    ),
    "K1-stops": Fix(
        TOPUPS,
        "by asking: from about 2 minutes after the order was created until it is about 24 hours old",
        "or an answer reports a pending order failed or expired with another amount",
    ),
    "K2-openapi": Fix(
        (*ORDER, "payableUntil"),
        "waits for room, and is flagged to finance",
        "flagged to finance as late only if the message that made the order PAID has a time after this",
    ),
    "K2-changelog": Fix(
        "0.9.0",
        "is still credited (or waits) and is now flagged to finance",
        "flagged to finance as late only if the message that made the order PAID is timed after it",
    ),
    "K3-openapi": Fix(
        WEBHOOK,
        "that answer decides: its amount isn't judged",
        "If the order is PAID, nothing is asked and the notify is compared with the payment",
    ),
    "K3-changelog": Fix(
        "0.9.0",
        "that an old notify's amount isn't judged,",
        "that an old notify's amount is judged only if the order is PAID",
    ),
    "K4": Fix(TOPUPS, "5 minutes longer than it can be paid", "5 minutes after `payableUntil`"),
    "K5-openapi": Fix(
        (*ORDER, "status"),
        "leaves the status as it is until finance settles it",
        "So FAILED or EXPIRED doesn't prove that no money was taken",
    ),
    "K5-changelog": Fix(
        "0.7.0",
        "stays as it is until finance settles it",
        "but a later valid notify or answer can",
    ),
    "I1": Fix(
        CANCEL_409,
        "No route or tool makes room",
        "No admin route or tool makes room yet (the user's own paid join or bid in another drop can)",
    ),
    "I2": Fix("0.7.0", "(not at all over the limit)", "or not at all over the rate limit"),
    "I3": Fix("0.7.0", "(all its causes: 0.9.0)", "(more of its causes: 0.9.0)"),
    "I4-openapi": Fix(
        ("info",),
        "the first attempt that passes the checks",
        "the first attempt that records an order",
    ),
    "I4-changelog": Fix(
        "0.7.0",
        "the first attempt that passes the checks",
        "the first attempt that records an order",
    ),
    "I5": Fix(
        WEBHOOK,
        "a trade number another order already has",
        "a fresh notify that would make the order PAID with a trade number another PAID order has",
    ),
    "N1-crediting": Fix(
        TOPUPS,
        "confirms a payment of the order's amount and it fits.",
        "unless telebirr reported the order refunded",
    ),
    "N1-cap": Fix(
        TOPUPS,
        "unless telebirr reported it refunded from its side: then",
        "waits too, also if it fits, and is never credited",
    ),
    "N2": Fix(WEBHOOK, "future-dated or undated one", "One without a `notifyTime` field is malformed"),
    "N3": Fix(
        (*WEBHOOK, "responses", "200"),
        "left for a query to telebirr, or a copy",
        "left for a query to telebirr, changing nothing, or a copy",
    ),
    "N4-502": Fix(
        (*TOPUPS, "responses", "502"),
        "No money moved and this answer",
        "This answer moved no money",
    ),
    "N4-503": Fix(
        (*TOPUPS, "responses", "503"),
        "and then holds its room. Retry",
        "and then holds its room as Cap says",
    ),
    "N4-changelog": Fix(
        "0.9.0",
        "which keeps its key and holds its room",
        "which keeps its key and, while open, holds its room",
    ),
    "N5": Fix("0.9.0", "its causes are listed, and", "more of its causes are listed, and"),
    # the review of B09h (R-1 is I1 above)
    "R-2": Fix(
        TOPUPS,
        "a well-formed payment notify comes with",
        "a payment notify that the server processes (not a later copy: see the webhook's Copies) comes with",
    ),
    "R-3": Fix(
        WEBHOOK,
        "only makes the server ask telebirr, if the order isn't PAID,",
        "only makes the server ask telebirr if it names an order of ours that isn't PAID",
    ),
    "R-4": Fix(
        "0.9.0", "is handled like any other (credited, or waits)", "is handled like any other payment."
    ),
    "R-5-0.9.1": Fix(
        "0.9.1",
        "don't explain every waiting payment by the limit",
        "it looks the same as one waiting for room",
    ),
    "R-5-0.8.0": Fix(
        "0.8.0",
        '"paid, waiting: added when your balance has room"',
        "unless telebirr reported it refunded: see the next item",
    ),
    "R-6-crediting": Fix(
        TOPUPS,
        "unless telebirr reported the order refunded (see Cap)",
        "unless telebirr reported the order refunded: a refund notify, whatever status it carries, or a",
    ),
    "R-7-crediting": Fix(TOPUPS, "another order's trade number", "a trade number another PAID order has"),
    "R-7-status": Fix(
        (*ORDER, "status"), "another order's trade number", "a trade number another PAID order has"
    ),
    "R-8": Fix(
        WEBHOOK, "size and hash if it was read whole", "size and hash if it was within the size limit"
    ),
    "R-9": Fix(
        (*ORDER, "status"),
        "answered pending or no such order. So",
        "answered pending or no such order, unless a message about the order came in meanwhile",
    ),
    "R-11": Fix(
        ("info",),
        "A body that isn't valid UTF-8 is answered 400",
        "A body that can't be read as JSON for another reason (bytes that aren't UTF-8, UTF-16 or UTF-32",
    ),
    "R-11-changelog": Fix(
        "0.9.1",
        "A request body that isn't valid UTF-8 is answered 400",
        "A request body that can't be read as JSON for another reason is answered 400",
    ),
    "R-10": Fix(
        (*TOPUPS, "responses", "409"),
        "it keeps the key and holds its room, so retry",
        "it keeps the key and holds its room as Cap says, so retry",
    ),
}


@pytest.mark.parametrize("fix", FIXES)
def test_sentence_corrected(contract: Doc, fix: str) -> None:
    case = FIXES[fix]
    if isinstance(case.at, str):
        raw = _entry(case.at)
    else:
        raw = str(reduce(lambda node, part: node[part], case.at, contract)["description"])
    here = _one_line(raw)
    # N5's true sentence contains the false one
    assert case.gone not in here.replace(case.says, "")
    assert case.says in here


FRONTEND_ITEMS: Final = {
    "dropId": "- **`LedgerEntry.dropId` is required**",
    "topup-409": "- `POST /wallet/topups` 409 `FLAG_OFF`",
    "topup-502-503": "- Declared answers:",
}


@pytest.mark.parametrize("item", FRONTEND_ITEMS)
def test_frontend_marked(item: str) -> None:
    items = re.split(r"\n(?=- )", _entry("0.7.0"))
    (found,) = [each for each in items if each.startswith(FRONTEND_ITEMS[item])]
    assert "**Frontend:**" in found

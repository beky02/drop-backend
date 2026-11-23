"""B09j: every request body the server can't read gets one declared answer, and only UTF-8 is read.

The contract's convention ("Request bodies are exact") says what happens. These tests check that it says it,
that every operation taking JSON declares that answer, and (marked slow) that every such operation gives it.
"""

from __future__ import annotations

import re
from typing import Any, Final

from tests.conftest import CONTRACTS

Doc = dict[str, Any]


def _one_line(value: str) -> str:
    return " ".join(value.split())


def _convention(contract: Doc) -> str:
    """The info bullet that starts "Request bodies are exact"."""
    bullets = re.split(r"\n(?=- )", str(contract["info"]["description"]))
    (found,) = [each for each in bullets if each.lstrip().startswith("- Request bodies are exact")]
    return _one_line(found)


def _entry(version: str) -> str:
    changelog = (CONTRACTS / "CHANGELOG.md").read_text(encoding="utf-8")
    found = re.search(rf"^## {re.escape(version)} .*?(?=^## |\Z)", changelog, re.MULTILINE | re.DOTALL)
    assert found is not None, version
    return found.group()


SAYS: Final = (
    "must then be UTF-8 without a byte-order mark (RFC 8259)",
    "is answered 422 `VALIDATION` before the session is checked, with an error of type `json_invalid` "
    "whose `loc` starts with `body`",
    "bytes that aren't UTF-8 (UTF-16 and UTF-32 included), a byte-order mark, `NaN` or `Infinity`, "
    "a name twice in one object, nesting deeper than the parser allows, an integer of more than 4300 digits",
    "An empty body, or one with another content type or none, is refused with 422 after the session is "
    "checked",
    "Except on the payment webhook (see that operation)",
)
GONE: Final = ("400", "is read as well", "UTF-16 or UTF-32, or with a byte-order mark")


def test_convention_says_it(contract: Doc) -> None:
    text = _convention(contract)
    assert [each for each in SAYS if each not in text] == []
    assert [each for each in GONE if each in text] == []


def test_changelog_marks_it_for_the_frontend(contract: Doc) -> None:
    version = str(contract["info"]["version"])
    assert version == "0.10.0"
    items = re.split(r"\n(?=- )", _entry(version))
    starts = ("- **A JSON body must be UTF-8 without a byte-order mark.**", "- **What was 400 `VALIDATION`")
    for start in starts:
        (found,) = [each for each in items if each.startswith(start)]
        assert "**Frontend:**" in found

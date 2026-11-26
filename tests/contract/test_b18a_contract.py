"""B18a criterion 5: contract 0.13.2, paid bids only (request 018). The eight B18a marks are gone, the token
fields are deprecated with the fixed values they always carry, and the CHANGELOG answers 018."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Final

from tools.contract_marks import PENDING

CONTRACTS: Final = Path(__file__).resolve().parents[2] / "contracts"
S: Final = ("components", "schemas")


def _schema(contract: dict[str, Any], name: str) -> dict[str, Any]:
    found: dict[str, Any] = contract["components"]["schemas"][name]
    return found


def _entry(version: str) -> str:
    text = (CONTRACTS / "CHANGELOG.md").read_text(encoding="utf-8")
    found = re.search(rf"^## {re.escape(version)} .*?(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    assert found is not None, version
    return found.group()


def test_b18as_marks_are_gone(contract_full: dict[str, Any], ws_schema_full: dict[str, Any]) -> None:
    text = str(contract_full) + str(ws_schema_full)
    assert "'B18a'" not in text and '"B18a"' not in text
    bids = contract_full["paths"]["/drops/{dropId}/bids"]["post"]
    assert "B18a" not in [e["task"] for e in bids.get(PENDING, [])]


def test_use_free_token_is_optional_and_deprecated(contract_full: dict[str, Any]) -> None:
    request = _schema(contract_full, "BidRequest")
    assert request["required"] == ["expectedBidNumber"]
    field = request["properties"]["useFreeToken"]
    assert (field["type"], field["deprecated"]) == ("boolean", True)
    assert "ignored since 0.13.2" in field["description"]


def test_token_fields_are_deprecated_and_always_zero(
    contract_full: dict[str, Any], ws_schema_full: dict[str, Any]
) -> None:
    for schema, field in (
        ("Me", "freeTokens"),
        ("Wallet", "freeTokens"),
        ("AdminDropReport", "tokenBids"),
        ("AdminDropReport", "tokenFaceValueSantim"),
    ):
        node = _schema(contract_full, schema)["properties"][field]
        assert node["deprecated"] is True and "always 0 (0.13.2)" in node["description"], (schema, field)
        assert PENDING not in node, (schema, field)
    you = ws_schema_full["$defs"]["you"]["properties"]["freeTokens"]
    assert you["deprecated"] is True and "Always 0" in you["description"] and PENDING not in you


def test_paid_with_is_always_balance(contract_full: dict[str, Any]) -> None:
    paid = _schema(contract_full, "BidAccepted")["properties"]["paidWith"]
    assert paid["enum"] == ["BALANCE", "FREE_TOKEN"]  # kept for generated types until a major version
    assert "Always BALANCE" in paid["description"] and "never sent" in paid["description"]


def test_no_token_give_back_is_promised(
    contract_full: dict[str, Any], ws_schema_full: dict[str, Any]
) -> None:
    cancelled = ws_schema_full["$defs"]["cancelled"]["description"]
    assert "token" not in cancelled
    action = contract_full["paths"]["/admin/drops/{dropId}/{action}"]["post"]["description"]
    assert "free token" not in action


def test_changelog_answers_018() -> None:
    entry = _entry("0.13.2")
    assert "**Contract requests answered:** 018" in entry
    for note in (
        "**Frontend (mini-app):**",
        "**Frontend (admin):**",
        "send `useFreeToken: false` or leave it out",
        "**Ignore `freeTokens`**",
        "**ignore the token report fields**",
        "the monthly compliance CSV's `free_tokens` rows",
        "**Marks removed** (B18a, all eight)",
    ):
        assert note in entry, note

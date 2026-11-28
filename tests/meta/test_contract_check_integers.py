"""B24 (BACKLOG "Integers in every contract check", B23a ledger-money MINOR 1's repo-wide half): the
contract tests' shared `check()` fails when a `*Santim` value isn't a JSON integer. JSON Schema reads `100.0`
as an integer, so the schema alone lets a float through; every contract test that calls `check()` now refuses
one."""

from __future__ import annotations

import json
import re
from typing import Any

import httpx
import pytest

from tests.contract.test_b05_responses_match_contract import _santim_are_integers, check

WALLET: dict[str, Any] = {
    "balanceSantim": 5000,
    "balanceCapSantim": 100_000,
    "freeTokens": 0,
    "todaySpentSantim": 0,
    "dailyLimitSantim": 30_000,
    "waitingTopupSantim": 0,
    "topupRoomSantim": 95_000,
}


def _response(raw: str) -> httpx.Response:
    return httpx.Response(200, content=raw.encode(), headers={"content-type": "application/json"})


def test_integers_pass(contract: dict[str, Any]) -> None:
    check(contract, "GET", "/wallet", _response(json.dumps(WALLET)), set())


@pytest.mark.parametrize("key", sorted(WALLET.keys() - {"freeTokens"}))
def test_a_float_santim_fails(contract: dict[str, Any], key: str) -> None:
    raw = json.dumps(WALLET).replace(f'"{key}": {WALLET[key]}', f'"{key}": {WALLET[key]}.0')
    assert f"{WALLET[key]}.0" in raw
    # the integer rule's own message (the schema's would name the whole body, every key in it)
    with pytest.raises(AssertionError, match=re.escape(repr((key, float(WALLET[key]))))):
        check(contract, "GET", "/wallet", _response(raw), set())


def test_nested_and_listed_santim_checked() -> None:
    """Lists (`ladderSantim`) and nested objects are walked; null stays allowed (`referencePriceSantim`)."""
    _santim_are_integers({"items": [{"ladderSantim": [200, 400], "referencePriceSantim": None}]})
    with pytest.raises(AssertionError, match="ladderSantim"):
        _santim_are_integers({"items": [{"ladderSantim": [200, 400.0]}]})
    with pytest.raises(AssertionError, match="spentSantim"):
        _santim_are_integers({"mine": {"spentSantim": True}})  # a bool is not an integer either
    _santim_are_integers({"fundingRatio": 0.5})  # the contract's one `number`

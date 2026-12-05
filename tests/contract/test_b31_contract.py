"""B31 (contract 0.13.35, plan AC11): the contract says what the server does with the shared reads, and the
bell's rule. The `Cache-Control` rule names every shared read with the N of `SHARED_READS`, and each read's
description gives the same N; the bell never polls; `isRegistered` points to `/me/drops`; a mask's opt-out
still hides it at once. B31a (0.13.38): a drop change ends the drop reads' copies (`drop_state`). Fast: the
contract file only."""

from __future__ import annotations

import re
from typing import Any

import pytest

from app.shared.shared_reads import SHARED_READS, SHARED_VARY, SharedRead

# the contract's path of each shared read, by the name the rule gives it
PATHS = {
    "`GET /drops`": "/drops",
    "`GET /drops/{dropId}`": "/drops/{dropId}",
    "`GET /drops/by-code/{code}`": "/drops/by-code/{code}",
    "`GET /drops/{dropId}/result`": "/drops/{dropId}/result",
    "`GET /winners`": "/winners",
    "`GET /polls/current`": "/polls/current",  # B34a (0.13.43)
}


def _flat(text: str) -> str:
    return " ".join(text.split())


def _rule(contract: dict[str, Any]) -> str:
    """The info bullet that starts "`Cache-Control: no-store` on every response except", up to the next
    top-level bullet."""
    text: str = contract["info"]["description"]
    start = text.index("- `Cache-Control: no-store` on every response except")
    end = text.index("\n- ", start + 1)  # the YAML block drops its own indent
    return _flat(text[start:end])


def _n(operation: str) -> int:
    (read,) = [r for r in SHARED_READS if r.operation == operation]
    return read.max_age_s


def test_every_shared_read_is_in_the_contract(contract: dict[str, Any]) -> None:
    """Each table row names a contract operation, and its regex is that path with each parameter as one
    segment (contract-keeper MINOR 4)."""
    assert sorted(r.operation for r in SHARED_READS) == sorted(PATHS)
    for read in SHARED_READS:
        path = PATHS[read.operation]
        assert "get" in contract["paths"][path], path
        assert read.pattern.pattern == "/v1" + re.sub(r"\{[^}]+\}", "[^/]+", path), path


def test_the_rule_names_every_shared_read_with_its_n(contract: dict[str, Any]) -> None:
    rule = _rule(contract)
    for read in SHARED_READS:
        assert read.operation in rule, read.operation
    header = SHARED_READS[0].cache_control[1].decode().replace(str(SHARED_READS[0].max_age_s), "N")
    assert f"`Cache-Control: {header}`" in rule
    drops = {_n("`GET /drops`"), _n("`GET /drops/{dropId}`"), _n("`GET /drops/by-code/{code}`")}
    assert len(drops) == 1
    (drop_n,) = drops
    winners, result = _n("`GET /winners`"), _n("`GET /drops/{dropId}/result`")
    assert (
        f"N is {drop_n} for the drop lists, a drop and by-code, {winners} for `GET /winners`, "
        f"{result} for a result"
    ) in rule
    assert f"and {_n('`GET /polls/current`')} for `GET /polls/current`." in rule  # B34a
    assert "never above 60" in rule and all(r.max_age_s <= 60 for r in SHARED_READS)
    assert "**without an Authorization header**" in rule
    assert f"`Vary: {SHARED_VARY[1].decode()}`" in rule
    assert "**An answer that shows a `winnerPhoneMask` or a `deliveryPhotoUrl` is never shared**" in rule
    assert "may carry `Age`" in rule


@pytest.mark.parametrize("read", SHARED_READS, ids=lambda r: r.operation)
def test_each_read_says_how_old_a_shared_answer_may_be(contract: dict[str, Any], read: SharedRead) -> None:
    description = _flat(contract["paths"][PATHS[read.operation]]["get"]["description"])
    assert f"may be up to {read.max_age_s} s old" in description


CHANGES = "(publish, postpone, cancel, pause, resume, start, close"


def test_a_drop_change_ends_the_drop_copies(contract: dict[str, Any]) -> None:
    """B31a (0.13.38): the rule names the seven changes and exactly the reads a change ends (`drop_state`),
    with the bound the server keeps: about a second, N while it can't hear changes."""
    rule = _rule(contract)
    start = rule.index("**An admin's or the engine's change to a drop**")
    sentence = rule[start : rule.index("An answer from a cache", start)]
    assert CHANGES in sentence
    named = {
        "`GET /drops/{dropId}`": "`GET /drops/{dropId}`" in sentence,
        "`GET /drops/by-code/{code}`": "`GET /drops/by-code/{code}`" in sentence,
        "`GET /drops`": "every `GET /drops` page" in sentence,
        "`GET /winners`": "`GET /winners`" in sentence,
        "`GET /drops/{dropId}/result`": "/result" in sentence,
    }
    assert {op for op, there in named.items() if there} == {r.operation for r in SHARED_READS if r.drop_state}
    assert "within about a second of the change" in sentence
    deaf = "can't hear these changes (its event channel down or behind) a copy may still be up to N seconds"
    assert deaf in sentence
    # B33 (0.13.41, contract-keeper MINOR 3): no shared cache stands in front of the API: none named here
    assert "a cache outside the server may serve one" not in sentence
    assert "no shared cache stands in front of the API today" in rule
    # what no change ends (contract-keeper MINOR 2): live state, time, and the writes with no `drops` row
    assert (
        "Counts, a LIVE drop's `deadlineAt`, a `joinOpen` that turns with time (at `registrationOpensAt`, at "
        "`deadlineAt`), a prize's end (AWARDED → FULFILLED or FORFEITED) and a winner's handle aren't such "
        "changes"
    ) in sentence


@pytest.mark.parametrize("read", [r for r in SHARED_READS if r.drop_state], ids=lambda r: r.operation)
def test_each_drop_read_says_a_change_ends_its_copy(contract: dict[str, Any], read: SharedRead) -> None:
    description = _flat(contract["paths"][PATHS[read.operation]]["get"]["description"])
    detail = "An admin's or the engine's change to the drop" in description
    assert "about a second after an admin's or the engine's change to" in description or (
        detail and "within about a second" in description
    )


@pytest.mark.parametrize("read", [r for r in SHARED_READS if not r.drop_state], ids=lambda r: r.operation)
def test_a_result_and_the_winners_keep_their_n(contract: dict[str, Any], read: SharedRead) -> None:
    """No drop change ends their copies (B31a), and their texts don't say one does."""
    description = _flat(contract["paths"][PATHS[read.operation]]["get"]["description"])
    assert "about a second" not in description and "engine's change" not in description


@pytest.mark.parametrize("path", ["/winners", "/drops/{dropId}/result"])
def test_a_mask_is_never_shared(contract: dict[str, Any], path: str) -> None:
    description = _flat(contract["paths"][path]["get"]["description"])
    assert "never shared: an opt-out hides" in description


def test_the_masks_still_hide_at_once(contract: dict[str, Any]) -> None:
    schemas = contract["components"]["schemas"]
    for name in ("DropResult", "Winner"):
        text = _flat(schemas[name]["properties"]["winnerPhoneMask"]["description"])
        assert "an opt-out hides it at once" in text and "never shared" in text, name


def test_the_bell_never_polls(contract: dict[str, Any]) -> None:
    description = _flat(contract["paths"]["/me/notifications"]["get"]["description"])
    assert "**never on an interval**" in description
    assert "every 60 s" not in description


def test_is_registered_points_to_my_drops(contract: dict[str, Any]) -> None:
    summary = contract["components"]["schemas"]["DropSummary"]
    text = _flat(summary["properties"]["isRegistered"]["description"])
    assert "Only when the request carried a valid bearer token" in text and "`GET /me/drops`" in text


def test_the_server_time_rule_names_the_shared_reads(contract: dict[str, Any]) -> None:
    """B33 (0.13.41, drop-frontend's ask): `/config` stays excluded (the browser may reuse it); a shared
    read's answer may be used, its header stamped as it goes out, replays included."""
    text = _flat(contract["info"]["description"])
    assert "**Never take the offset from `GET /config`**" in text
    assert "nor from a shared read's anonymous answer" not in text
    assert "also when the API replays it from its own copy" in text and "so it may be used" in text


# Security MINOR 2, contract-keeper NIT 7: the only personal fields a shared read's 200 may hold are the ones
# its routes check (`public_log.service.shareable`, `shared_reads.personal`): a new one fails here first.
_PERSONAL_NAME = re.compile(r"(?i)mask|phone|photo|msisdn")
_ALLOWED = {("DropResult", "winnerPhoneMask"), ("Winner", "winnerPhoneMask"), ("Winner", "deliveryPhotoUrl")}


def _personal_fields(
    contract: dict[str, Any], schema: Any, owner: str, seen: set[str]
) -> set[tuple[str, str]]:
    if not isinstance(schema, dict):
        return set()
    found: set[tuple[str, str]] = set()
    ref = schema.get("$ref")
    if isinstance(ref, str):
        name = ref.rsplit("/", 1)[-1]
        if name in seen:
            return set()
        return _personal_fields(contract, contract["components"]["schemas"][name], name, seen | {name})
    for name, sub in schema.get("properties", {}).items():
        if _PERSONAL_NAME.search(name):
            found.add((owner, name))
        found |= _personal_fields(contract, sub, owner, seen)
    for key in ("allOf", "anyOf", "oneOf"):
        for sub in schema.get(key, []):
            found |= _personal_fields(contract, sub, owner, seen)
    for key in ("items", "additionalProperties"):
        found |= _personal_fields(contract, schema.get(key), owner, seen)
    return found


@pytest.mark.parametrize("read", SHARED_READS, ids=lambda r: r.operation)
def test_a_shared_read_holds_no_unchecked_personal_field(contract: dict[str, Any], read: SharedRead) -> None:
    ok = contract["paths"][PATHS[read.operation]]["get"]["responses"]["200"]
    schema = ok["content"]["application/json"]["schema"]
    assert _personal_fields(contract, schema, read.operation, set()) <= _ALLOWED

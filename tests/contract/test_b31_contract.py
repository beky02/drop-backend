"""B31 (contract 0.13.35, plan AC11): the contract says what the server does with the shared reads, and the
bell's rule. The `Cache-Control` rule names every shared read with the N of `SHARED_READS`, and each read's
description gives the same N; the bell never polls; `isRegistered` points to `/me/drops`; a mask's opt-out
still hides it at once. Fast: the contract file only."""

from __future__ import annotations

from typing import Any

import pytest

from app.shared.shared_reads import SHARED_READS, SharedRead

# the contract's path of each shared read, by the name the rule gives it
PATHS = {
    "`GET /drops`": "/drops",
    "`GET /drops/{dropId}`": "/drops/{dropId}",
    "`GET /drops/by-code/{code}`": "/drops/by-code/{code}",
    "`GET /drops/{dropId}/result`": "/drops/{dropId}/result",
    "`GET /winners`": "/winners",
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


def test_every_shared_read_is_in_the_contract() -> None:
    assert sorted(r.operation for r in SHARED_READS) == sorted(PATHS)


def test_the_rule_names_every_shared_read_with_its_n(contract: dict[str, Any]) -> None:
    rule = _rule(contract)
    for read in SHARED_READS:
        assert read.operation in rule, read.operation
    assert "`Cache-Control: public, max-age=0, s-maxage=N`" in rule
    drops = {_n("`GET /drops`"), _n("`GET /drops/{dropId}`"), _n("`GET /drops/by-code/{code}`")}
    assert len(drops) == 1
    (drop_n,) = drops
    winners, result = _n("`GET /winners`"), _n("`GET /drops/{dropId}/result`")
    assert (
        f"N is {drop_n} for the drop lists, a drop and by-code, {winners} for `GET /winners` and "
        f"{result} for a result"
    ) in rule
    assert "never above 60" in rule and all(r.max_age_s <= 60 for r in SHARED_READS)
    assert "**without an Authorization header**" in rule
    assert "`Vary: Authorization, Origin`" in rule
    assert "**An answer that shows a `winnerPhoneMask` or a `deliveryPhotoUrl` is never shared**" in rule
    assert "may carry `Age`" in rule


@pytest.mark.parametrize("read", SHARED_READS, ids=lambda r: r.operation)
def test_each_read_says_how_old_a_shared_answer_may_be(contract: dict[str, Any], read: SharedRead) -> None:
    description = _flat(contract["paths"][PATHS[read.operation]]["get"]["description"])
    assert f"may be up to {read.max_age_s} s old" in description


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
    text = _flat(contract["info"]["description"])
    assert "**Never take the offset from `GET /config`, nor from a shared read's anonymous answer**" in text

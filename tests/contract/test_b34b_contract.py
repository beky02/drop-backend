"""B34b (contract 0.13.44, criterion 6): the contract says what the server does with the vote: the
operation, its answers and their codes (as drop-frontend's contract test reads them: each error status's
description lists exactly its own codes), the order of checks, `PollChoice` and `Me.openPollChoice`, the two
new `ErrorCode`s, the rate-limit rule and the `polls` tag, and a CHANGELOG entry with drop-frontend's sync
work. Fast: the contract files only."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.shared.errors import ErrorCode

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
VOTE = ("/polls/{pollId}/votes", "post")
CODE = re.compile(r"\b[A-Z][A-Z_]{3,}\b")


def _flat(text: str) -> str:
    return " ".join(text.split())


def _entry(version: str) -> str:
    text = (CONTRACTS / "CHANGELOG.md").read_text(encoding="utf-8")
    found = re.search(rf"^## {re.escape(version)} .*?(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    assert found is not None, version
    return _flat(found.group())


def _resolve(contract: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
    ref = node.get("$ref")
    if ref is None:
        return node
    out: dict[str, Any] = contract
    for part in ref.removeprefix("#/").split("/"):
        out = out[part]
    return out


def _codes(contract: dict[str, Any], response: dict[str, Any]) -> set[str]:
    words = set(CODE.findall(_resolve(contract, response)["description"]))
    return words & set(contract["components"]["schemas"]["ErrorCode"]["enum"])


def test_the_vote(contract: dict[str, Any]) -> None:
    path, method = VOTE
    op = contract["paths"][path][method]
    assert op["tags"] == ["polls"] and "security" not in op  # the global bearer
    assert contract["paths"][path]["parameters"] == [{"$ref": "#/components/parameters/PollId"}]
    assert op["parameters"] == [{"$ref": "#/components/parameters/IdempotencyKey"}]
    body = op["requestBody"]["content"]["application/json"]["schema"]
    assert body["required"] == ["optionId"] and body["additionalProperties"] is False
    assert body["properties"]["optionId"]["format"] == "uuid"
    created = op["responses"]["201"]["content"]["application/json"]["schema"]
    assert created["required"] == ["poll", "choice"] and created["additionalProperties"] is False
    assert created["properties"] == {
        "poll": {"$ref": "#/components/schemas/Poll"},
        "choice": {"$ref": "#/components/schemas/PollChoice"},
    }
    errors = {s: _codes(contract, r) for s, r in op["responses"].items() if int(s) >= 400}
    assert errors == {
        "401": {"UNAUTHENTICATED"},
        "403": {"CONSENT_REQUIRED", "FORBIDDEN"},
        "404": {"NOT_FOUND"},
        "409": {"ALREADY_VOTED"},
        "410": {"POLL_CLOSED"},
        "422": {"VALIDATION"},
        "429": {"RATE_LIMITED"},
        "503": {"INTERNAL"},
    }  # what drop-frontend's mocks list: 9 coded scenarios
    assert op["responses"]["503"] == {"$ref": "#/components/responses/KeyBusy"}
    text = _flat(op["description"])
    order = (
        "the session (401, or 403 for a suspended or closed account), then the body and the Idempotency-Key "
        "header (422), then the consent (403), then the rate limit (429, the `/me/*` writes' bucket, one "
        "per user)"
    )
    assert order in text  # plan D1
    assert "a retry with the key of a 201 gets that stored 201 first (even after the poll's end)" in text
    assert (
        "by the server's clock, is 410" in text and "After the end a repeated vote is 410, not 409." in text
    )
    assert "a second vote in the poll with another key is 409 and your first choice stands" in text
    assert "**Private:** only you ever see your choice" in text
    assert "the same key with another option or on another poll is 422" in text
    assert "not opened yet, set aside without being opened, or still open and before its `opensAt`" in text
    assert "it is final: a poll never reopens" in text
    responses = op["responses"]
    assert "final for this poll (it never reopens)" in _flat(responses["410"]["description"])
    assert "Hide its section now, even while a shared copy" in _flat(responses["410"]["description"])
    assert "read `GET /me` if your copy is null or for another poll" in _flat(responses["409"]["description"])


def test_choice_shapes_are_the_caller_s_own(contract: dict[str, Any]) -> None:
    schemas = contract["components"]["schemas"]
    choice = schemas["PollChoice"]
    assert choice["required"] == ["pollId", "optionId"] and choice["additionalProperties"] is False
    assert "Only ever sent to you" in _flat(choice["description"])
    me = schemas["Me"]
    assert "openPollChoice" in me["required"]
    field = me["properties"]["openPollChoice"]
    assert field["oneOf"] == [{"$ref": "#/components/schemas/PollChoice"}, {"type": "null"}]
    text = _flat(field["description"])
    assert "Your vote in the poll `GET /polls/current` shows now" in text
    assert "Null when you haven't voted in it, or when no poll is current" in text
    assert "Show it only when its `pollId` is the shown `Poll.id`" in text
    # nothing about a voter in what everyone sees (B34a's shapes stay totals only)
    for name in ("Poll", "PollOption", "AdminPoll"):
        assert not {"pollId", "optionId", "userId", "choice", "voters"} & set(schemas[name]["properties"])


def test_the_codes_and_the_info_rules(contract: dict[str, Any]) -> None:
    enum = contract["components"]["schemas"]["ErrorCode"]["enum"]
    assert enum[-2:] == ["ALREADY_VOTED", "POLL_CLOSED"]
    assert {ErrorCode.ALREADY_VOTED.value, ErrorCode.POLL_CLOSED.value} <= set(enum)
    # 0.13.44 or a later patch (B36: 0.13.45)
    assert tuple(int(n) for n in contract["info"]["version"].split(".")) >= (0, 13, 44)
    info = _flat(contract["info"]["description"])
    assert (
        "`/me/*` writes and the poll vote (`POST /polls/{pollId}/votes`, 0.13.44: one bucket per user)"
        in info
    )
    (tag,) = [t for t in contract["tags"] if t["name"] == "polls"]
    assert "the vote, one per player and private" in _flat(tag["description"])
    current = _flat(contract["paths"]["/polls/current"]["get"]["description"])
    assert "Vote with `POST /polls/{pollId}/votes` (B34b)" in current
    # the first 410 in the contract: only the vote answers it
    with_410 = [
        f"{m} {p}"
        for p, item in contract["paths"].items()
        for m, op in item.items()
        if isinstance(op, dict) and "410" in op.get("responses", {})
    ]
    assert with_410 == ["post /polls/{pollId}/votes"]


def test_the_changelog_says_what_the_mini_app_sees() -> None:
    entry = _entry("0.13.44")
    assert "B34b" in entry and "Additive" in entry and "Migration 0027 (no client change)" in entry
    assert "**the contract's first 410**" in entry
    assert "201** `{poll: Poll, choice: PollChoice}`" in entry
    assert "no re-read of the poll or of `GET /me`" in entry
    assert "**Sync 0.13.44 is not types-only:**" in entry
    errors = (
        "`{401: [UNAUTHENTICATED], 403: [CONSENT_REQUIRED, FORBIDDEN], 404: [NOT_FOUND], "
        "409: [ALREADY_VOTED], 410: [POLL_CLOSED], 422: [VALIDATION], 429: [RATE_LIMITED], 503: [INTERNAL]}`"
    )
    assert errors in entry
    assert "`pollVote:NETWORK` and `pollVote:LOST`" in entry
    assert "coded scenarios +9 (231 → 240)" in entry and "LOST scenarios 16 → 17" in entry
    assert "`ERROR_CODES` gains `ALREADY_VOTED` and `POLL_CLOSED`" in entry
    assert "every `Me` fixture and mock gains `openPollChoice`" in entry
    # contract-keeper MINORs 1–3: the 410 is final, a cached choice is checked against the shown poll, and the
    # mocks' "answers outside the contract" test needs the poll's id and body
    assert "on 410 hide that poll's section at once, even while a shared copy still shows it" in entry
    assert "Show it only when its `pollId` is the shown `Poll.id`" in entry
    assert "needs a `pollId` in its `ids` (the mock's current poll) and a `bodyFor` row `{optionId}`" in entry

"""B34a (contract 0.13.43, criterion 6): the contract says what the server does with polls: the public read
and its shapes, the shared-read rule with the poll's N (`SHARED_READS`), the ingress's limit, the admin roles
and operations, and a CHANGELOG entry telling the mini-app what it sees. Fast: the contract files only."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.core.polls import MAX_OPTIONS, MIN_OPTIONS
from app.shared.shared_reads import SHARED_READS

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
ADMIN_OPS = (
    ("post", "/admin/polls"),
    ("get", "/admin/polls"),
    ("post", "/admin/polls/{pollId}/open"),
    ("post", "/admin/polls/{pollId}/close"),
)


def _flat(text: str) -> str:
    return " ".join(text.split())


def _entry(version: str) -> str:
    text = (CONTRACTS / "CHANGELOG.md").read_text(encoding="utf-8")
    found = re.search(rf"^## {re.escape(version)} .*?(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    assert found is not None, version
    return _flat(found.group())


def test_the_public_read(contract: dict[str, Any]) -> None:
    op = contract["paths"]["/polls/current"]["get"]
    assert op["security"] == [] and op["tags"] == ["polls"]
    assert {t["name"] for t in contract["tags"]} >= {"polls"}
    body = op["responses"]["200"]["content"]["application/json"]["schema"]
    assert body["required"] == ["poll"] and body["additionalProperties"] is False
    assert body["properties"]["poll"]["oneOf"] == [{"$ref": "#/components/schemas/Poll"}, {"type": "null"}]
    assert set(op["responses"]) == {"200", "429", "503"}  # always a 200: "no poll" is shared too
    text = _flat(op["description"])
    (read,) = [r for r in SHARED_READS if r.operation == "`GET /polls/current`"]
    assert f"may be up to {read.max_age_s} s old" in text and read.max_age_s == 30
    assert "from its `opensAt` until before its `endsAt`" in text
    assert "no answer says who voted for what" in text
    assert "With an Authorization header the answer is the same, never shared." in text


def test_the_poll_schemas(contract: dict[str, Any]) -> None:
    schemas = contract["components"]["schemas"]
    poll, option = schemas["Poll"], schemas["PollOption"]
    assert poll["required"] == ["id", "title", "endsAt", "totalVotes", "options"]
    assert option["required"] == ["id", "label", "votes", "percent"]
    for schema in (poll, option, schemas["AdminPoll"], schemas["AdminPollCreate"]):
        assert schema["additionalProperties"] is False
    for options in (poll["properties"]["options"], schemas["AdminPoll"]["properties"]["options"]):
        assert (options["minItems"], options["maxItems"]) == (MIN_OPTIONS, MAX_OPTIONS)
    assert schemas["AdminPollCreate"]["properties"]["options"]["minItems"] == MIN_OPTIONS
    assert schemas["AdminPollCreate"]["properties"]["options"]["maxItems"] == MAX_OPTIONS
    percent = option["properties"]["percent"]
    assert (percent["type"], percent["minimum"], percent["maximum"]) == ("integer", 0, 100)
    assert "add to exactly 100 when there are votes" in _flat(percent["description"])
    assert schemas["AdminPoll"]["properties"]["status"]["enum"] == ["DRAFT", "OPEN", "CLOSED"]
    assert set(schemas["AdminPoll"]["required"]) >= set(poll["required"])
    # nothing about a voter, anywhere in the poll's shapes
    for name in ("Poll", "PollOption", "AdminPoll"):
        assert not {"userId", "voters", "phoneMask", "handle"} & set(schemas[name]["properties"])


def test_the_admin_operations(contract: dict[str, Any]) -> None:
    for method, path in ADMIN_OPS:
        op = contract["paths"][path][method]
        assert op["security"] == [{"adminBearer": []}] and op["tags"] == ["admin"], path
        assert "Roles ADMIN, OPS" in op["description"], path
        params = {p["$ref"].rsplit("/", 1)[-1] for p in op.get("parameters", [])}
        if method == "post":
            assert "IdempotencyKey" in params, path
        if "{pollId}" in path:
            assert "PollId" in params and "requestBody" not in op, path
            assert {"404", "409"} <= set(op["responses"]), path
    opened = contract["paths"]["/admin/polls/{pollId}/open"]["post"]
    assert "INVALID_STATE" in opened["responses"]["409"]["description"]
    assert "audited (`poll.created`" in contract["paths"]["/admin/polls"]["post"]["description"]


def test_the_info_rules_name_the_poll(contract: dict[str, Any]) -> None:
    info = _flat(contract["info"]["description"])
    assert contract["info"]["version"] == "0.13.43"
    assert "`GET /winners` and `GET /polls/current` (0.13.43), per client address" in info  # the ingress
    roles = "Polls (B34a, 0.13.43): create, open, close and the list = ADMIN, OPS (one admin, audited)."
    assert roles in info
    assert "All six send `Vary: Authorization, Origin`" in info
    assert "a shared copy may still show a poll for up to 30 s after its `endsAt` or a close" in info


def test_the_changelog_says_what_the_mini_app_sees() -> None:
    entry = _entry("0.13.43")
    assert "B34a" in entry and "Additive" in entry and "migration 0026" in entry
    assert "No `ErrorCode`, WS event or golden change" in entry
    assert "always a 200 `{poll: Poll | null}`" in entry
    assert "N = 30" in entry
    assert "send it **without** the token" in entry
    assert "F81 waits on B34b" in entry

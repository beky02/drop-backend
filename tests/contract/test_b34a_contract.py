"""B34a (contract 0.13.43, criterion 6): the contract says what the server does with polls: the public read
and its shapes, the shared-read rule with the poll's N (`SHARED_READS`), the ingress's limit, the admin roles
and operations, and a CHANGELOG entry telling the mini-app what it sees. Fast: the contract files only."""

from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path
from typing import Any

from app.core.polls import MAX_OPTIONS, MIN_OPTIONS
from app.modules.polls.interface import ADMIN_PAGE, MAX_SPAN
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
    assert set(op["responses"]) == {"200", "503"}  # always a 200 ("no poll" is shared too); no ingress limit
    text = _flat(op["description"])
    (read,) = [r for r in SHARED_READS if r.operation == "`GET /polls/current`"]
    assert f"may be up to {read.max_age_s} s old" in text and read.max_age_s == 30
    assert "from its `opensAt` until before its `endsAt`" in text
    assert "no answer says who voted for what" in text
    assert "With an Authorization header the answer is the same, never shared." in text
    assert "No rate limit at the ingress (as `GET /drops`" in text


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
    listed = contract["paths"]["/admin/polls"]["get"]["responses"]["200"]["content"]["application/json"]
    assert listed["schema"]["maxItems"] == ADMIN_PAGE == 20
    created = contract["components"]["schemas"]["AdminPollCreate"]["properties"]["endsAt"]["description"]
    assert "at most 90 days after it" in created and timedelta(days=90) == MAX_SPAN
    assert "at most 90 days before it" in contract["paths"]["/admin/polls"]["post"]["description"]
    opened = contract["paths"]["/admin/polls/{pollId}/open"]["post"]
    assert "INVALID_STATE" in opened["responses"]["409"]["description"]
    create = _flat(contract["paths"]["/admin/polls"]["post"]["description"])
    assert "audited (`poll.created`" in create
    look_alike = "distinct labels (ignoring case, spacing and look-alike forms: compared after Unicode NFKC"
    assert look_alike in create  # contract-keeper re-read MINOR: the code's rule (`_distinct_labels`)
    options = contract["components"]["schemas"]["AdminPollCreate"]["properties"]["options"]["description"]
    assert look_alike in _flat(options)


def test_the_info_rules_name_the_poll(contract: dict[str, Any]) -> None:
    info = _flat(contract["info"]["description"])
    assert contract["info"]["version"] == "0.13.43"
    # the ingress limits the public log reads per address, never the current poll (security review m2)
    assert "(`GET /drops/{dropId}/bids`, `/public/*` and `GET /winners`, per client address)" in info
    roles = (
        "Polls (B34a, 0.13.43): create, open and close = ADMIN, OPS (one admin, audited); "
        "the list = ADMIN, OPS."
    )
    assert roles in info
    assert "(any, also on `GET /winners` and `GET /polls/current`, which ignore it)" in info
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
    # contract-keeper MAJOR 1: what drop-frontend's mocks and contract test need to sync
    assert "**Sync 0.13.43 is not types-only**" in entry
    assert "errors `{503: [INTERNAL]}`" in entry
    assert "`currentPoll:INTERNAL` and `currentPoll:NETWORK`" in entry
    assert "the user-facing operations go 41 → 42 and the coded scenarios 230 → 231" in entry
    assert "a `PollId` path parameter" in entry and "All three writes take an Idempotency-Key" in entry

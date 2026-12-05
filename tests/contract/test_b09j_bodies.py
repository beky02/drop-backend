"""B09j: every request body the server can't read gets one declared answer, and only UTF-8 is read.

The contract's convention ("Request bodies are exact") says what happens. These tests check that it says it,
that every operation taking JSON declares that answer, and (marked slow) that every such operation gives it.
"""

from __future__ import annotations

import re
import uuid
from typing import Any, Final

import pytest

from app.entrypoints.api import ADMIN_PREFIX, create_app
from app.shared.config import ADMIN_MAX_BODY_BYTES, PUBLIC_MAX_BODY_BYTES
from tests._api import ApiRig
from tests._bodies import (
    UNREADABLE,
    Answer,
    answer,
    concrete_path,
    json_operations,
    operation,
    scheme,
    too_large,
    unreadable,
)
from tests.conftest import CONTRACTS

Doc = dict[str, Any]


def _one_line(value: str) -> str:
    return " ".join(value.split())


def _convention(contract: Doc) -> str:
    """The info bullet that starts "Request bodies are exact"."""
    bullets = re.split(r"\n(?=- )", str(contract["info"]["description"]))
    (found,) = [each for each in bullets if each.lstrip().startswith("- Request bodies are exact")]
    return _one_line(found)


def _version(text: str) -> tuple[int, ...]:
    """A contract version as numbers: "0.9.0" < "0.10.0" (as text it isn't)."""
    return tuple(int(part) for part in text.split("."))


def test_versions_compare_as_numbers() -> None:
    assert _version("0.9.0") < _version("0.10.0") < _version("0.10.1") < _version("0.12.1")


def _entry(version: str) -> str:
    changelog = (CONTRACTS / "CHANGELOG.md").read_text(encoding="utf-8")
    found = re.search(rf"^## {re.escape(version)} .*?(?=^## |\Z)", changelog, re.MULTILINE | re.DOTALL)
    assert found is not None, version
    return found.group()


SAYS: Final = (
    "a body sent as `application/json` or `application/*+json` is read as JSON and must be UTF-8 without a "
    "byte-order mark (RFC 8259)",
    "A `charset` parameter is ignored: the body is read as UTF-8",
    "is answered 422 `VALIDATION` before the session is checked, with an error of type `json_invalid` "
    "whose `loc` starts with `body`",
    "a syntax error, JSON in UTF-16 or UTF-32 (with a byte-order mark or without), bytes that aren't UTF-8, "
    "a byte-order mark, `NaN` or `Infinity`, a name twice in one object, nesting deeper than the parser "
    "allows, an integer of more than 4300 digits",
    "An empty body, or one with another content type or none, is refused with 422 after the session is "
    "checked",
    "On every operation that takes a JSON body, except the payment webhook (see that operation)",
)
GONE: Final = (
    "400",
    "is read as well",
    "UTF-16 or UTF-32, or with a byte-order mark",
    "(UTF-16 and UTF-32 included)",  # review F3: BOM-less UTF-16 of ASCII is valid UTF-8, refused as syntax
    "another `+json` type",  # review I1: `text/json` isn't read as JSON
)


def test_convention_says_it(contract: Doc) -> None:
    text = _convention(contract)
    assert [each for each in SAYS if each not in text] == []
    assert [each for each in GONE if each in text] == []


def test_changelog_marks_it_for_the_frontend(contract: Doc) -> None:
    version = "0.10.0"  # B09j's entry; later versions add their own
    assert _version(str(contract["info"]["version"])) >= _version(version)  # B09l finding 5: as numbers
    items = re.split(r"\n(?=- )", _entry(version))
    starts = ("- **A JSON body must be UTF-8 without a byte-order mark.**", "- **What was 400 `VALIDATION`")
    for start in starts:
        (found,) = [each for each in items if each.startswith(start)]
        assert "**Frontend:**" in found


WEBHOOK: Final = ("POST", "/v1/webhooks/telebirr/payment")  # reads its own body (see that operation)


def _resolve(contract: Doc, node: Doc) -> Doc:
    while "$ref" in node:
        found: Doc = contract
        for part in str(node["$ref"]).removeprefix("#/").split("/"):
            found = found[part]
        node = found
    return node


def test_walk_matches_the_contract(contract: Doc) -> None:
    """Criterion 2: the walk is the generated schema's JSON operations. They are exactly the contract's JSON
    operations that are built, except the webhook."""
    generated = create_app().openapi()
    walked = set(json_operations(generated))
    built = {(method.upper(), path) for path, item in generated["paths"].items() for method in item}
    declared = {(method, "/v1" + path) for method, path in json_operations(contract)}
    assert walked == (declared & built) - {WEBHOOK}
    assert len(walked) >= 10


def test_answer_is_declared(contract: Doc) -> None:
    """Criterion 1: every walked operation declares 422 with a problem body."""
    undeclared = []
    for method, path in json_operations(create_app().openapi()):
        responses = contract["paths"][path.removeprefix("/v1")][method.lower()]["responses"]
        declared = _resolve(contract, responses.get("422", {}))
        if "application/problem+json" not in declared.get("content", {}):
            undeclared.append((method, path))
    assert undeclared == []


async def _walk(api: ApiRig, body: bytes, content_type: str | None) -> dict[str, Answer]:
    """Every JSON operation of the running app, without a session and with the one it takes."""
    schema = (await api.client.get("/openapi.json")).json()
    session = await api.consented_session()
    # OPS: allowed on every admin JSON route (B10's call desk refuses ADMIN, plan D4)
    with_session = {"bearer": api.write_headers(session), "adminBearer": api.admin_headers("OPS")}
    out: dict[str, Answer] = {}
    for method, path in json_operations(schema):
        takes = scheme(schema, method, path)
        for who in sorted({None, takes}, key=str):
            headers = {"Idempotency-Key": str(uuid.uuid4())} if who is None else dict(with_session[who])
            if content_type is not None:
                headers["content-type"] = content_type
            url = concrete_path(schema, method, path)
            resp = await api.client.request(method, url, content=body, headers=headers)
            label = f"with {who}" if who else "without a session" if takes else "needs no session"
            out[f"{method} {path} {label}"] = answer(resp)
    assert len(out) >= 18  # 10 operations, 2 of them without a session
    return out


@pytest.mark.slow
@pytest.mark.parametrize("name", UNREADABLE)
async def test_unreadable_body(api: ApiRig, name: str) -> None:
    """Criterion 1: the same 422 on every JSON operation, before the session is checked. B28b: a body over the
    path's cap (16 KiB, 128 KiB on the admin paths) gets the cap's 413 instead, before it is read: "too deep"
    (60,000 bytes) on the public paths."""
    body, pos = UNREADABLE[name]
    answers = await _walk(api, body, "application/json")

    def expected(where: str) -> Answer:
        path = where.split()[1]
        cap = ADMIN_MAX_BODY_BYTES if path.startswith(ADMIN_PREFIX + "/") else PUBLIC_MAX_BODY_BYTES
        return too_large() if len(body) > cap else unreadable(pos)

    assert {where: got for where, got in answers.items() if got != expected(where)} == {}
    if name == "too deep":  # both answers are reached: the cap on public paths, the reader on admin ones
        assert {expected(where)[0] for where in answers} == {413, 422}


JSON_CONTENT_TYPES: Final = (
    "APPLICATION/JSON",
    "application/vnd.api+json",
    "application/json; charset=utf-8",
    "application/json; charset=utf-16",
)


@pytest.mark.slow
@pytest.mark.parametrize("content_type", JSON_CONTENT_TYPES)
@pytest.mark.parametrize("name", ["UTF-16", "a name twice"])
async def test_every_json_content_type_is_read_strictly(api: ApiRig, name: str, content_type: str) -> None:
    """Review F5b: `application/*+json`, any case and any `charset` are read the same strict way."""
    body, pos = UNREADABLE[name]
    answers = await _walk(api, body, content_type)
    assert {where: got for where, got in answers.items() if got != unreadable(pos)} == {}


NOT_READ_AS_JSON: Final = {
    "empty": (b"", "application/json"),
    "an empty object": (b"{}", "application/json"),
    "an empty object labelled UTF-16": (b"{}", "application/json; charset=utf-16"),  # read as UTF-8
    "text/json": ('{"a": 1}'.encode("utf-16"), "text/json"),
    "another content type": (b'{"a": 1\xff}', "text/plain"),
    "no content type": ('{"a": 1}'.encode("utf-16"), None),
}


# B20b: the operations whose body is optional, where an empty body is no body (the join's tick: its own tests,
# `tests/integration/test_join_tick.py::test_an_empty_body_is_no_body`). A new one is added here on purpose.
OPTIONAL_BODY: Final = {("POST", "/v1/drops/{dropId}/registrations")}


def test_optional_bodies_are_known() -> None:
    schema = create_app().openapi()
    optional = {
        (method, path)
        for method, path in json_operations(schema)
        if not operation(schema, method, path)["requestBody"].get("required", False)
    }
    assert optional == OPTIONAL_BODY


@pytest.mark.slow
@pytest.mark.parametrize("name", NOT_READ_AS_JSON)
async def test_field_errors_after_the_session(api: ApiRig, name: str) -> None:
    """Criterion 3: an empty body, field errors and a body not sent as JSON are unchanged: 401 without the
    session an operation takes, then 422 with field errors, never `json_invalid`. An empty body is no body
    where the body is optional (`OPTIONAL_BODY`, B20b), so those answer as without one."""
    answers = await _walk(api, *NOT_READ_AS_JSON[name])
    skipped = {f"{method} {path} " for method, path in OPTIONAL_BODY} if name == "empty" else set()
    wrong = {}
    for where, (status, _, code, errors) in answers.items():
        if any(where.startswith(op) for op in skipped) and not where.endswith("without a session"):
            continue
        if where.endswith("without a session"):
            ok = (status, code) == (401, "UNAUTHENTICATED")
        else:
            ok = (status, code) == (422, "VALIDATION") and all(e["type"] != "json_invalid" for e in errors)
        if not ok:
            wrong[where] = (status, code, errors)
    assert wrong == {}

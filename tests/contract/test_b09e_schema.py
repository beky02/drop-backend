"""B09e (C2-4): the wallet and webhook schemas the app generates are the ones the contract declares.

`tools/contract_drift.py` compares paths and methods only, and validating a response can't see a field the
contract stopped requiring, a loosened type or enum, or a parameter that went away. These compare the shapes,
and `test_drift_is_caught` lists the wrong edits that they are known to see (B09h added 23).

A schema keyword that these don't understand fails, as does one beside a `$ref`, an `anyOf` other than "this
or null", and `const` beside `enum`. So does a key of a response or a header object other than the ones
listed. The code generates no Problem and no webhook body, so those two are written out here. Every declared
Retry-After is compared, on any status. Not compared: which error statuses are declared (the response tests
see a missing one), response headers other than Retry-After, and every other route.

Three spellings of the same thing are normalised, on the generated side only, nothing else: an optional
parameter is absent, never null; the Idempotency-Key's `format: uuid` is the generated schema's UUID pattern;
a response model that forbids extra fields is a contract object that lists its fields (`strictly` refuses
undeclared ones in real bodies).
"""

from __future__ import annotations

import copy
import re
from collections.abc import Callable
from typing import Any, Final, get_args

import httpx
import pytest

from app.core.fees import LadderCheck
from app.core.handles import HandleReason
from app.entrypoints.api import create_app
from app.shared.db import db_now_ms, tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.idempotency import UUID_PATTERN
from tests._bidders import live_drop, register
from tests._payments import PayRig
from tests.conftest import CONTRACTS
from tests.contract.test_b09_responses_match_contract import strictly

Doc = dict[str, Any]
Op = tuple[str, str]

WALLET_OPS: Final[tuple[Op, ...]] = (
    ("get", "/wallet"),
    ("get", "/wallet/ledger"),
    ("post", "/wallet/topups"),
    ("get", "/wallet/topups/{orderId}"),
)
TOPUPS: Final[Op] = ("post", "/wallet/topups")
WEBHOOK: Final[Op] = ("post", "/webhooks/telebirr/payment")
OPS: Final[tuple[Op, ...]] = (*WALLET_OPS, WEBHOOK)
# Written out, so that deleting a whole response is seen as well as deleting its header.
RETRY_AFTER: Final[dict[Op, tuple[str, ...]]] = {TOPUPS: ("429", "503"), WEBHOOK: ("429", "503")}
BOUNDS: Final = (
    "format",
    "pattern",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "minItems",
    "maxItems",
    "minProperties",
    "maxProperties",
)
NOTES: Final = {"title", "description", "example", "examples", "summary", "deprecated", "x-pending"}  # B17
COMPOSED: Final = ("oneOf", "allOf")
UNDERSTOOD: Final = (
    NOTES
    | set(BOUNDS)
    | set(COMPOSED)
    | {
        "type",
        "enum",
        "const",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "anyOf",
        "not",
        "$ref",
    }
)
RESPONSE_KEYS: Final = {"description", "content", "headers"}
HEADER_KEYS: Final = {"description", "schema"}
JSON: Final = "application/json"
PROBLEM_JSON: Final = "application/problem+json"
# No model in the code generates these two, so they are written out.
WEBHOOK_BODY: Final[Doc] = {
    "required": True,
    "content": {JSON: {"schema": {"type": "object", "additionalProperties": True}}},
}
RETRY_AFTER_SCHEMA: Final[Doc] = {"type": "integer", "minimum": 1}
REASONS: Final = [
    *(code for code in get_args(LadderCheck) if code != "OK"),
    "NOT_WHOLE_ETB",
    *get_args(HandleReason),  # B16c (0.13.4)
    "PHONE_INVALID",
]  # B16
PROBLEM: Final[Doc] = {
    "type": "object",
    "required": sorted(ProblemError(ErrorCode.INTERNAL, 500).body()),
    "properties": {
        "type": {"type": "string"},
        "title": {"type": "string"},
        "status": {"type": "integer"},
        "code": {"type": "string", "enum": [code.value for code in ErrorCode]},
        "detail": {"type": "string"},
        "shortfallSantim": {"type": "integer", "minimum": 1},
        "lateByMs": {"type": "integer", "minimum": 0},
        "breakUntil": {"type": "string", "format": "date-time"},
        "triesLeft": {"type": "integer", "minimum": 0},  # B16 (0.13.3)
        "lockedUntil": {"type": "string", "format": "date-time"},
        "nextChangeAt": {"type": "string", "format": "date-time"},  # B16e (0.13.8)
        "reason": {"type": "string", "enum": REASONS},
        "errors": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["loc", "msg", "type"],
                "properties": {
                    "loc": {"type": "array", "items": {"oneOf": [{"type": "string"}, {"type": "integer"}]}},
                    "msg": {"type": "string"},
                    "type": {"type": "string"},
                },
            },
        },
    },
}


@pytest.fixture(scope="module")
def generated() -> Doc:
    document: Doc = create_app().openapi()
    return document


def _deref(root: Doc, node: Doc) -> Doc:
    while "$ref" in node:
        assert set(node) - {"$ref"} <= NOTES, ("beside a $ref", sorted(node))
        target: Any = root
        for part in node["$ref"].removeprefix("#/").split("/"):
            target = target[part]
        node = target
    return node


def _shape(root: Doc, schema: Doc, *, response: bool = False) -> Doc:
    """What a client's generated types and validation depend on. `response`: a generated response schema,
    whose closed objects count as listing their fields."""
    node = _deref(root, schema)
    options = [_deref(root, option) for option in node.get("anyOf", [node])]
    for part in (node, *options):
        assert set(part) <= UNDERSTOOD, ("not compared", sorted(set(part) - UNDERSTOOD))
    if "anyOf" in node:
        assert set(node) - {"anyOf"} <= NOTES, ("beside an anyOf", sorted(node))
        assert sum(option.get("type") != "null" for option in options) <= 1, "anyOf is for null only"
        for option in options:
            assert "anyOf" not in option, "anyOf inside an option"
            if option.get("type") == "null":
                assert set(option) - {"type"} <= NOTES, ("beside null", sorted(option))
    types: set[str] = set()
    main: Doc = {}
    for option in options:
        declared = option.get("type", [])
        names = {declared} if isinstance(declared, str) else set(declared)
        types |= names
        if names != {"null"}:
            main = option
    assert not {"enum", "const"} <= set(main), "const beside enum"
    enum = main.get("enum", [main["const"]] if "const" in main else None)
    # `type: [string, null]` with an enum that has no null refuses null
    nullable = "null" in types and (len(options) > 1 or enum is None or None in enum)
    out: Doc = {key: main.get(key) for key in BOUNDS}
    out["types"] = types - {"null"}
    out["nullable"] = nullable
    out["enum"] = None if enum is None else {value for value in enum if value is not None}
    for word in COMPOSED:
        if word in main:
            out[word] = [_shape(root, part, response=response) for part in main[word]]
    if "not" in main:
        out["not"] = _shape(root, main["not"], response=response)
    extra = main.get("additionalProperties")
    if isinstance(extra, dict):
        out["extra"] = _shape(root, extra, response=response)
    else:
        out["extra"] = None if response and extra is False else extra
    out["required"] = set(main.get("required", []))
    if "properties" in main:
        fields = main["properties"].items()
        out["fields"] = {name: _shape(root, field, response=response) for name, field in fields}
    if "items" in main:
        out["items"] = _shape(root, main["items"], response=response)
    return out


def _operation(doc: Doc, op: Op, prefix: str = "") -> Doc:
    found: Doc = doc["paths"][prefix + op[1]][op[0]]
    return found


def _params(root: Doc, raw: list[Doc], *, from_code: bool) -> Doc:
    out: Doc = {}
    for param in (_deref(root, each) for each in raw):
        required = bool(param.get("required", False))
        shape = _shape(root, param["schema"])
        if from_code:
            if not required:
                shape["nullable"] = False
            if shape["pattern"] == UUID_PATTERN and shape["format"] is None:
                shape["format"] = "uuid"
        out[f"{param['in']} {param['name']}"] = (required, shape)
    return out


def _security(doc: Doc, requirements: list[Doc]) -> list[Any]:
    schemes = doc["components"]["securitySchemes"]
    found = []
    for requirement in requirements:
        named = []
        for name, scopes in requirement.items():
            scheme = schemes.get(name, {})
            named.append((name, scheme.get("type"), scheme.get("scheme"), tuple(scopes)))
        found.append(sorted(named, key=str))
    return sorted(found, key=str)


def assert_parameters(contract: Doc, generated: Doc, op: Op) -> None:
    shared = contract["paths"][op[1]].get("parameters", [])
    declared = [*shared, *_operation(contract, op).get("parameters", [])]
    made = _operation(generated, op, "/v1").get("parameters", [])
    assert _params(generated, made, from_code=True) == _params(contract, declared, from_code=False)


def assert_security(contract: Doc, generated: Doc, op: Op) -> None:
    everywhere: list[Doc] = contract["security"]
    declared = _operation(contract, op).get("security", everywhere)
    made = _operation(generated, op, "/v1").get("security", [])
    assert _security(generated, made) == _security(contract, declared)
    assert bool(declared) is (op != WEBHOOK)


def assert_request(contract: Doc, generated: Doc, op: Op) -> None:
    declared = _operation(contract, op).get("requestBody")
    made = WEBHOOK_BODY if op == WEBHOOK else _operation(generated, op, "/v1").get("requestBody")
    assert (declared is None) is (made is None), (op, "request body")
    if declared is None or made is None:
        return
    declared = _deref(contract, declared)
    assert made.get("required", False) == declared.get("required", False)
    assert set(declared["content"]) == set(made["content"]) == {JSON}
    ours, theirs = (body["content"][JSON]["schema"] for body in (declared, made))
    assert _shape(generated, theirs) == _shape(contract, ours)


def assert_problems(contract: Doc, op: Op) -> None:
    for status, response in _operation(contract, op)["responses"].items():
        assert set(_deref(contract, response)) <= RESPONSE_KEYS, (op, status)
        if status.startswith("2"):
            continue
        content = _deref(contract, response)["content"]
        assert set(content) == {PROBLEM_JSON}, (op, status)
        assert _shape(contract, content[PROBLEM_JSON]["schema"]) == _shape({}, PROBLEM), (op, status)


def assert_success(contract: Doc, generated: Doc, op: Op) -> None:
    declared = _operation(contract, op)["responses"]
    made = _operation(generated, op, "/v1")["responses"]
    ok = [status for status in declared if status.startswith("2")]
    assert ok == [status for status in made if status.startswith("2")]
    if op == WEBHOOK:
        assert "content" not in _deref(contract, declared[ok[0]])  # an empty 200
        return
    content = _deref(contract, declared[ok[0]])["content"]
    assert set(content) == set(made[ok[0]]["content"]) == {JSON}, (op, "media types")
    ours = content[JSON]["schema"]
    theirs = made[ok[0]]["content"][JSON]["schema"]
    assert _shape(generated, theirs, response=True) == _shape(contract, ours)


def assert_retry_after(contract: Doc, op: Op) -> None:
    responses = _operation(contract, op)["responses"]
    for status in RETRY_AFTER.get(op, ()):
        assert status in responses, (op, status)
        assert "Retry-After" in _deref(contract, responses[status]).get("headers", {}), (op, status)
    for status, response in responses.items():
        headers = _deref(contract, response).get("headers", {})
        assert set(headers) <= {"Retry-After"}, (op, status, "headers")
        if "Retry-After" in headers:
            header = _deref(contract, headers["Retry-After"])
            assert set(header) <= HEADER_KEYS, (op, status, sorted(header))
            assert _shape(contract, header["schema"]) == _shape({}, RETRY_AFTER_SCHEMA), (op, status)


# ---------------------------------------------------------------- the contract as it is
@pytest.mark.parametrize("op", OPS, ids=" ".join)
def test_parameters_match(contract: Doc, generated: Doc, op: Op) -> None:
    assert_parameters(contract, generated, op)


@pytest.mark.parametrize("op", OPS, ids=" ".join)
def test_security_matches(contract: Doc, generated: Doc, op: Op) -> None:
    assert_security(contract, generated, op)


@pytest.mark.parametrize("op", OPS, ids=" ".join)
def test_request_schema_matches(contract: Doc, generated: Doc, op: Op) -> None:
    assert_request(contract, generated, op)


@pytest.mark.parametrize("op", OPS, ids=" ".join)
def test_problem_schema_matches(contract: Doc, op: Op) -> None:
    assert_problems(contract, op)


@pytest.mark.parametrize("op", OPS, ids=" ".join)
def test_success_schema_matches(contract: Doc, generated: Doc, op: Op) -> None:
    assert_success(contract, generated, op)


@pytest.mark.parametrize("op", OPS, ids=" ".join)
def test_retry_after_declared(contract: Doc, op: Op) -> None:
    assert_retry_after(contract, op)


# ---------------------------------------------------------------- and wrong edits of it
def _field(doc: Doc, model: str, name: str) -> Doc:
    found: Doc = doc["components"]["schemas"][model]["properties"][name]
    return found


def _properties(doc: Doc, model: str) -> Doc:
    found: Doc = doc["components"]["schemas"][model]["properties"]
    return found


def _body(doc: Doc, op: Op) -> Doc:
    found: Doc = _operation(doc, op)["requestBody"]["content"]["application/json"]["schema"]
    return found


def _amount(doc: Doc) -> Doc:
    found: Doc = _body(doc, TOPUPS)["properties"]["amountSantim"]
    return found


MUTATIONS: Final[dict[str, Callable[[Doc], object]]] = {
    "no longer required": lambda c: c["components"]["schemas"]["Wallet"]["required"].remove("freeTokens"),
    "loosened type": lambda c: _field(c, "Wallet", "freeTokens").update(type=["integer", "string"]),
    "loosened map value type": lambda c: _field(c, "TopupOrder", "telebirrPayload").update(
        additionalProperties=True
    ),
    "nullability type": lambda c: _field(c, "TopupOrder", "amountSantim").update(type=["integer", "null"]),
    "nullability enum": lambda c: _field(c, "TopupOrder", "notCreditedReason").update(enum=["BALANCE_CAP"]),
    "enum": lambda c: _field(c, "TopupOrder", "status")["enum"].append("REFUNDED"),
    "request bound": lambda c: _amount(c).update(maximum=200_000),
    "response bound": lambda c: _field(c, "Wallet", "topupRoomSantim").update(minimum=-5),
    "parameter pattern": lambda c: c["components"]["parameters"]["IdempotencyKey"]["schema"].update(
        pattern=".*"
    ),
    "removed parameter": lambda c: _operation(c, TOPUPS).update(parameters=[]),
    "security none": lambda c: _operation(c, TOPUPS).update(security=[]),
    "security optional": lambda c: _operation(c, TOPUPS).update(security=[{}, {"bearer": []}]),
    "security other scheme": lambda c: _operation(c, TOPUPS).update(security=[{"adminBearer": []}]),
    "Retry-After header": lambda c: _operation(c, TOPUPS)["responses"]["503"].pop("headers"),
    "Retry-After whole response": lambda c: _operation(c, TOPUPS)["responses"].pop("429"),
    # B09h K7
    "code not required": lambda c: c["components"]["schemas"]["Problem"]["required"].remove("code"),
    "status loosened": lambda c: _field(c, "Problem", "status").update(type=["integer", "string"]),
    "webhook body": lambda c: _body(c, WEBHOOK).update(additionalProperties=False),
    "RetryAfter maximum": lambda c: c["components"]["headers"]["RetryAfter"]["schema"].update(maximum=3600),
    "maxProperties": lambda c: c["components"]["schemas"]["TopupOrder"].update(maxProperties=6),
    "minProperties": lambda c: c["components"]["schemas"]["Wallet"].update(minProperties=9),
    "oneOf": lambda c: _field(c, "Wallet", "balanceSantim").update(oneOf=[{"minimum": 1}]),
    "allOf": lambda c: _field(c, "Wallet", "balanceSantim").update(allOf=[{"minimum": 1}]),
    "not": lambda c: _field(c, "Wallet", "balanceSantim").update({"not": {"const": 0}}),
    "keyword not understood": lambda c: _field(c, "Wallet", "balanceSantim").update(default=0),
    "beside a $ref": lambda c: _field(c, "Problem", "code").update(maxLength=4),
    # the review of B09h: R-12
    "required without properties": lambda c: _body(c, WEBHOOK).update(required=["sign"]),
    "required in a map": lambda c: _field(c, "TopupOrder", "telebirrPayload").update(required=["url"]),
    "anyOf inside an option": lambda c: _properties(c, "Wallet").update(
        balanceSantim={"anyOf": [{"type": "integer", "anyOf": [{"minimum": 1}]}]}
    ),
    "keyword in the null option": lambda c: _properties(c, "LedgerEntry").update(
        dropId={"anyOf": [{"type": "string", "format": "uuid"}, {"type": "null", "not": {}}]}
    ),
    "const beside enum": lambda c: _field(c, "TopupOrder", "status").update(const="PAID"),
    "const beside enum drops null": lambda c: _field(c, "TopupOrder", "notCreditedReason").update(
        const="BALANCE_CAP"
    ),
    "const beside a Problem enum": lambda c: _field(c, "Problem", "reason").update(const="LADDER_LENGTH"),
    # R-13
    "response closed": lambda c: c["components"]["schemas"]["Wallet"].update(additionalProperties=False),
    "second success media type": lambda c: _operation(c, TOPUPS)["responses"]["201"]["content"].update(
        {"application/xml": {"schema": {"type": "string"}}}
    ),
    "Retry-After bound on another status": lambda c: _operation(c, TOPUPS)["responses"]["502"].update(
        headers={"Retry-After": {"schema": {"type": "integer", "minimum": 1, "maximum": 60}}}
    ),
    "keyword on the header": lambda c: c["components"]["headers"]["RetryAfter"].update(deprecated=True),
    "GET body": lambda c: _operation(c, WALLET_OPS[0]).update(
        requestBody={"content": {"application/json": {"schema": {"type": "object"}}}}
    ),
}


@pytest.mark.parametrize("mutation", MUTATIONS)
def test_drift_is_caught(contract: Doc, generated: Doc, mutation: str) -> None:
    changed = copy.deepcopy(contract)
    MUTATIONS[mutation](changed)
    with pytest.raises(AssertionError):
        for op in OPS:
            assert_request(changed, generated, op)
            assert_problems(changed, op)
            assert_parameters(changed, generated, op)
            assert_security(changed, generated, op)
            assert_success(changed, generated, op)
            assert_retry_after(changed, op)


def test_undeclared_retry_after_fails(contract: Doc) -> None:
    changed = copy.deepcopy(contract)
    del _operation(changed, TOPUPS)["responses"]["503"]["headers"]
    resp = httpx.Response(
        503,
        json=ProblemError(ErrorCode.INTERNAL, 503).body(),
        headers={"retry-after": "1", "content-type": "application/problem+json"},
    )
    with pytest.raises(AssertionError, match="undeclared"):
        strictly(changed, "POST", TOPUPS[1], resp, set())


@pytest.mark.slow
async def test_full_ledger_page(pay: PayRig, contract: Doc) -> None:
    """A page with a next one, and an entry with its drop: the non-null side of both."""
    session, user = await pay.user()
    for _ in range(50):
        await pay.fund(user, 100)
    drop = await live_drop(pay.engine, entry_fee_santim=1000)
    async with tx(pay.engine) as conn:
        await register(conn, drop, user, 1000, await db_now_ms(conn))
    resp = await pay.api.client.get("/v1/wallet/ledger", headers=pay.api.bearer(session))
    body = resp.json()
    assert len(body["items"]) == 50
    assert isinstance(body["nextCursor"], str)
    assert body["items"][0]["dropId"] == str(drop)
    strictly(contract, "GET", "/wallet/ledger", resp, set())


SYNC_NOTE: Final = re.compile(r"don.t sync|not ready for (frontend )?sync|docs/tasks/B09h", re.IGNORECASE)


@pytest.mark.parametrize("name", ["openapi.yaml", "CHANGELOG.md", "README.md"])
def test_no_sync_note(name: str) -> None:
    """B09h criterion 3: nothing in the contract tells drop-frontend to wait."""
    text = (CONTRACTS / name).read_text(encoding="utf-8")
    assert [line for line in text.splitlines() if SYNC_NOTE.search(line)] == []

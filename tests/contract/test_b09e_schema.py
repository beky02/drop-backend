"""B09e (C2-4): the wallet and webhook schemas the app generates are the ones the contract declares.

`tools/contract_drift.py` compares paths and methods only, and validating a response can't see a field the
contract stopped requiring, a loosened type or enum, or a parameter that went away. These compare the shapes,
and `test_drift_is_caught` proves that each kind of wrong edit is seen.

Three spellings of the same thing are normalised, nothing else: an optional parameter is absent, never null;
the Idempotency-Key's `format: uuid` is the generated schema's UUID pattern; a response model that forbids
extra fields is a contract object that lists its fields (`strictly` refuses undeclared ones in real bodies).
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any, Final

import httpx
import pytest

from app.entrypoints.api import create_app
from app.shared.db import db_now_ms, tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.idempotency import UUID_PATTERN
from tests._bidders import live_drop, register
from tests._payments import PayRig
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
)


@pytest.fixture(scope="module")
def generated() -> Doc:
    document: Doc = create_app().openapi()
    return document


def _deref(root: Doc, node: Doc) -> Doc:
    while "$ref" in node:
        target: Any = root
        for part in node["$ref"].removeprefix("#/").split("/"):
            target = target[part]
        node = target
    return node


def _shape(root: Doc, schema: Doc, *, response: bool = False) -> Doc:
    """What a client's generated types and validation depend on."""
    node = _deref(root, schema)
    options = [_deref(root, option) for option in node.get("anyOf", [node])]
    types: set[str] = set()
    main: Doc = {}
    for option in options:
        declared = option.get("type", [])
        names = {declared} if isinstance(declared, str) else set(declared)
        types |= names
        if names != {"null"}:
            main = option
    enum = main.get("enum", [main["const"]] if "const" in main else None)
    # `type: [string, null]` with an enum that has no null refuses null
    nullable = "null" in types and (len(options) > 1 or enum is None or None in enum)
    out: Doc = {key: main.get(key) for key in BOUNDS}
    out["types"] = types - {"null"}
    out["nullable"] = nullable
    out["enum"] = None if enum is None else {value for value in enum if value is not None}
    extra = main.get("additionalProperties")
    if isinstance(extra, dict):
        out["extra"] = _shape(root, extra, response=response)
    else:
        out["extra"] = None if response and extra is False else extra
    if "properties" in main:
        out["required"] = set(main.get("required", []))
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


def assert_request(contract: Doc, generated: Doc) -> None:
    declared = _operation(contract, TOPUPS)["requestBody"]
    made = _operation(generated, TOPUPS, "/v1")["requestBody"]
    assert made.get("required", False) == declared.get("required", False)
    ours, theirs = (body["content"]["application/json"]["schema"] for body in (declared, made))
    assert _shape(generated, theirs) == _shape(contract, ours)


def assert_success(contract: Doc, generated: Doc, op: Op) -> None:
    declared = _operation(contract, op)["responses"]
    made = _operation(generated, op, "/v1")["responses"]
    ok = [status for status in declared if status.startswith("2")]
    assert ok == [status for status in made if status.startswith("2")]
    if op == WEBHOOK:
        assert "content" not in _deref(contract, declared[ok[0]])  # an empty 200
        return
    ours = _deref(contract, declared[ok[0]])["content"]["application/json"]["schema"]
    theirs = made[ok[0]]["content"]["application/json"]["schema"]
    assert _shape(generated, theirs, response=True) == _shape(contract, ours, response=True)


def assert_retry_after(contract: Doc, op: Op) -> None:
    responses = _operation(contract, op)["responses"]
    for status in RETRY_AFTER.get(op, ()):
        assert status in responses, (op, status)
        headers = _deref(contract, responses[status]).get("headers", {})
        assert "Retry-After" in headers, (op, status)
        schema = _deref(contract, headers["Retry-After"])["schema"]
        assert (schema["type"], schema["minimum"]) == ("integer", 1), (op, status)


# ---------------------------------------------------------------- the contract as it is
@pytest.mark.parametrize("op", OPS, ids=" ".join)
def test_parameters_match(contract: Doc, generated: Doc, op: Op) -> None:
    assert_parameters(contract, generated, op)


@pytest.mark.parametrize("op", OPS, ids=" ".join)
def test_security_matches(contract: Doc, generated: Doc, op: Op) -> None:
    assert_security(contract, generated, op)


def test_request_schema_matches(contract: Doc, generated: Doc) -> None:
    assert_request(contract, generated)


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


def _amount(doc: Doc) -> Doc:
    body = _operation(doc, TOPUPS)["requestBody"]["content"]["application/json"]["schema"]
    found: Doc = body["properties"]["amountSantim"]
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
}


@pytest.mark.parametrize("mutation", MUTATIONS)
def test_drift_is_caught(contract: Doc, generated: Doc, mutation: str) -> None:
    changed = copy.deepcopy(contract)
    MUTATIONS[mutation](changed)
    with pytest.raises(AssertionError):
        assert_request(changed, generated)
        for op in OPS:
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

"""B22g: `AckTrue` (`app/shared/schemas.py`) on the four request fields the contract types
`{type: boolean, const: true}` and that must be `true`: the join's `acknowledgeNonRefundable`,
`POST /me/consent`'s and `POST /auth/signup`'s `isAdult` (the 18+ tick) and the read body's `all`.
`Literal[True]` would take `1` and `1.0` (they equal True in Python, so pydantic's literal check matches them
even in strict mode); the contract refuses a wrong JSON type with 422 (`info.description`, since 0.2.0)."""

from __future__ import annotations

import importlib
import json
import pkgutil
import typing
from pathlib import Path
from typing import Any, Literal

import pytest
import yaml
from pydantic import BaseModel, ValidationError

import app.modules
from app.modules.auth.schemas import SignupIn
from app.modules.claims.schemas import ProofIn
from app.modules.notifications.schemas import ReadIn
from app.modules.registrations.schemas import JoinIn
from app.modules.users.schemas import ConsentIn
from app.shared.schemas import ApiInput

ID = "0190b5a8-0000-7000-8000-000000000001"
CONTRACT = Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml"

# (model, the field's wire name, a valid body around it, the contract's route)
FIELDS: list[tuple[type[BaseModel], str, dict[str, Any], str]] = [
    (JoinIn, "acknowledgeNonRefundable", {}, "/drops/{dropId}/registrations"),
    (ConsentIn, "isAdult", {"version": "2026-11-01"}, "/me/consent"),
    (
        SignupIn,
        "isAdult",
        {"signupToken": "t", "handle": "abebe", "locale": "en", "smsReminders": True, "consentVersion": "v"},
        "/auth/signup",
    ),
    (ReadIn, "all", {"upTo": ID}, "/me/notifications/read"),
    # B23c (B22g security NIT 7): the delivery's ID check, nested in `PATCH /admin/claims/{dropId}`'s `proof`
    (ProofIn, "idChecked", {"photoUrl": "https://media.drop.et/proof/p.jpg"}, "/admin/claims/{dropId}"),
]
IDS = [f"{model.__name__}.{name}" for model, name, _, _ in FIELDS]


@pytest.mark.parametrize(("model", "name", "rest", "route"), FIELDS, ids=IDS)
def test_true_is_taken(model: type[BaseModel], name: str, rest: dict[str, Any], route: str) -> None:
    model.model_validate({**rest, name: True})
    model.model_validate_json(json.dumps({**rest, name: True}))


@pytest.mark.parametrize("value", [1, 1.0, "true", False, 0, None, "1", [True]], ids=repr)
@pytest.mark.parametrize(("model", "name", "rest", "route"), FIELDS, ids=IDS)
def test_only_a_json_true_is_taken(
    model: type[BaseModel], name: str, rest: dict[str, Any], route: str, value: Any
) -> None:
    with pytest.raises(ValidationError) as py:
        model.model_validate({**rest, name: value})
    with pytest.raises(ValidationError) as js:
        model.model_validate_json(json.dumps({**rest, name: value}))
    if value is None and name == "all":
        return  # `all` is optional: a null is refused by the read body's one-of-two check, not by the field
    for error in (py, js):  # the field refused it (security review NIT 3)
        assert any(e["loc"][:1] == (name,) for e in error.value.errors()), error.value.errors()


def _contract_field(route: str, name: str) -> dict[str, Any]:
    """The field's schema in the contract's request body (of a `oneOf` body, the branch that has it; B23c: or
    an object property of the body, as `proof.idChecked` in the claim PATCH)."""
    item = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))["paths"][route]
    (operation,) = [item[method] for method in ("post", "patch") if method in item]
    schema = operation["requestBody"]["content"]["application/json"]["schema"]
    branches = schema.get("oneOf", [schema])
    nested = [p for b in branches for p in b.get("properties", {}).values() if p.get("type") == "object"]
    (found,) = [b["properties"][name] for b in [*branches, *nested] if name in b.get("properties", {})]
    return {k: v for k, v in found.items() if k not in ("description", "example")}


@pytest.mark.parametrize(("model", "name", "rest", "route"), FIELDS, ids=IDS)
def test_the_schema_is_the_contracts(
    model: type[BaseModel], name: str, rest: dict[str, Any], route: str
) -> None:
    prop = model.model_json_schema(by_alias=True)["properties"][name]
    if "anyOf" in prop:  # the read body's optional `all`
        (prop,) = [p for p in prop["anyOf"] if p != {"type": "null"}]
    served = {k: v for k, v in prop.items() if k != "title"}
    assert served == _contract_field(route, name) == {"type": "boolean", "const": True}


def _input_models() -> list[type[ApiInput]]:
    for info in pkgutil.walk_packages(app.modules.__path__, "app.modules."):
        importlib.import_module(info.name)
    seen: list[type[ApiInput]] = []
    todo: list[type[ApiInput]] = [ApiInput]
    while todo:
        for sub in todo.pop().__subclasses__():
            if sub not in seen:
                seen.append(sub)
                todo.append(sub)
    return [m for m in seen if m.__module__.startswith("app.")]  # not a model a test defines


def _numeric_literal(annotation: Any) -> bool:
    """A `Literal` of a bool or an int anywhere in the type (`Literal[True]`, `list[Literal[1]] | None`, ...):
    pydantic's literal check matches by equality, so `Literal[True]` takes `1` and `1.0`, `Literal[1]` takes
    `True` and `1.0`, even in strict mode."""
    if typing.get_origin(annotation) is Literal:
        return any(isinstance(a, int) for a in typing.get_args(annotation))  # bool is an int
    return any(_numeric_literal(a) for a in typing.get_args(annotation))


@pytest.mark.parametrize(
    ("annotation", "found"),
    [
        (Literal[True], True),
        (Literal[True] | None, True),
        (list[Literal[True]], True),
        (dict[str, Literal[1, 2]], True),
        (Literal[False], True),
        (Literal["am", "en"], False),
        (bool | None, False),
        (list[int], False),
    ],
    ids=repr,
)
def test_the_guard_finds_a_numeric_literal(annotation: Any, found: bool) -> None:
    assert _numeric_literal(annotation) is found


def test_no_request_body_takes_literal_true() -> None:
    """A guard: a new `Literal[True]` (or any bool or int literal) on a request body would take `1` and `1.0`
    again; use `AckTrue` (security review NIT 1, 2)."""
    models = _input_models()
    assert {JoinIn, ConsentIn, SignupIn, ReadIn} <= set(models)
    found = [
        f"{model.__module__}.{model.__name__}.{name}"
        for model in models
        for name, field in model.model_fields.items()
        if _numeric_literal(field.annotation)
    ]
    assert found == []

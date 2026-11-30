"""B22g: `AckTrue` (`app/shared/schemas.py`) on every request field the contract types
`{type: boolean, const: true}`: the join's `acknowledgeNonRefundable`, `POST /me/consent`'s and
`POST /auth/signup`'s `isAdult` (the 18+ tick) and the read body's `all`. `Literal[True]` would take `1` and
`1.0` (they equal True in Python, so pydantic's literal check matches them even in strict mode); the contract
refuses a wrong JSON type with 422."""

from __future__ import annotations

import importlib
import pkgutil
import types
import typing
from typing import Any, Literal

import pytest
from pydantic import BaseModel, ValidationError

import app.modules
from app.modules.auth.schemas import SignupIn
from app.modules.notifications.schemas import ReadIn
from app.modules.registrations.schemas import JoinIn
from app.modules.users.schemas import ConsentIn
from app.shared.schemas import ApiInput

ID = "0190b5a8-0000-7000-8000-000000000001"

# (model, the field's wire name, a valid body around it)
FIELDS: list[tuple[type[BaseModel], str, dict[str, Any]]] = [
    (JoinIn, "acknowledgeNonRefundable", {}),
    (ConsentIn, "isAdult", {"version": "2026-11-01"}),
    (
        SignupIn,
        "isAdult",
        {"signupToken": "t", "handle": "abebe", "locale": "en", "smsReminders": True, "consentVersion": "v"},
    ),
    (ReadIn, "all", {"upTo": ID}),
]
IDS = [f"{model.__name__}.{name}" for model, name, _ in FIELDS]


@pytest.mark.parametrize(("model", "name", "rest"), FIELDS, ids=IDS)
def test_true_is_taken(model: type[BaseModel], name: str, rest: dict[str, Any]) -> None:
    model.model_validate({**rest, name: True})


@pytest.mark.parametrize("value", [1, 1.0, "true", False, 0, None, "1", [True]], ids=repr)
@pytest.mark.parametrize(("model", "name", "rest"), FIELDS, ids=IDS)
def test_only_a_json_true_is_taken(
    model: type[BaseModel], name: str, rest: dict[str, Any], value: Any
) -> None:
    with pytest.raises(ValidationError):
        model.model_validate({**rest, name: value})


@pytest.mark.parametrize(("model", "name", "rest"), FIELDS, ids=IDS)
def test_the_schema_is_the_contracts(model: type[BaseModel], name: str, rest: dict[str, Any]) -> None:
    prop = model.model_json_schema(by_alias=True)["properties"][name]
    if "anyOf" in prop:  # the read body's optional `all`
        (prop,) = [p for p in prop["anyOf"] if p != {"type": "null"}]
    assert {k: v for k, v in prop.items() if k != "title"} == {"type": "boolean", "const": True}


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
    return seen


def _is_literal_true(annotation: Any) -> bool:
    if typing.get_origin(annotation) is Literal:
        return True in typing.get_args(annotation) and all(a is True for a in typing.get_args(annotation))
    if typing.get_origin(annotation) in (typing.Union, types.UnionType):
        return any(_is_literal_true(a) for a in typing.get_args(annotation))
    return False


def test_no_request_body_takes_literal_true() -> None:
    """A guard: a new `Literal[True]` on a request body would take `1` and `1.0` again; use `AckTrue`."""
    models = _input_models()
    assert {JoinIn, ConsentIn, SignupIn, ReadIn} <= set(models)
    found = [
        f"{model.__module__}.{model.__name__}.{name}"
        for model in models
        for name, field in model.model_fields.items()
        if _is_literal_true(field.annotation)
    ]
    assert found == []

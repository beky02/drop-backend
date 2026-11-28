"""B23d (contract 0.13.16): `POST /awards/{dropId}/claim`'s request schema and `ClaimIn` take and refuse the
same `recipientName` lengths and shapes. The letters rule is `GET /config` `claimName` (`CLAIM_NAME_RULE`),
which only the code applies: a body the schema takes but the rule refuses is a 422 VALIDATION."""

from __future__ import annotations

from typing import Any

import pytest
from jsonschema import ValidationError as SchemaError
from pydantic import ValidationError

from app.modules.claims.schemas import ClaimIn
from tests.contract.test_b05_responses_match_contract import _request_schema, _validator

CLAIM = "/awards/{dropId}/claim"
PHONE = "+251911223344"
NAME = "ሰላም ገብሬ"


@pytest.mark.parametrize(
    "body",
    [
        {"contactPhone": PHONE},
        {"contactPhone": PHONE, "recipientName": NAME},
        {"contactPhone": PHONE, "recipientName": "Abe"},
        {"contactPhone": PHONE, "recipientName": "a" * 60},
    ],
)
def test_both_take(contract: dict[str, Any], body: dict[str, Any]) -> None:
    _validator(contract, _request_schema(contract, "POST", CLAIM)).validate(body)
    ClaimIn.model_validate(body)


@pytest.mark.parametrize(
    "body",
    [
        {"contactPhone": PHONE, "recipientName": "Ab"},
        {"contactPhone": PHONE, "recipientName": "a" * 61},
        {"contactPhone": PHONE, "recipientName": None},
        {"contactPhone": PHONE, "recipientName": 7},
        {"recipientName": NAME},
        {"contactPhone": PHONE, "recipient_name": NAME},
    ],
)
def test_both_refuse(contract: dict[str, Any], body: dict[str, Any]) -> None:
    with pytest.raises(SchemaError):
        _validator(contract, _request_schema(contract, "POST", CLAIM)).validate(body)
    with pytest.raises(ValidationError):
        ClaimIn.model_validate(body)


@pytest.mark.parametrize("name", [" Abebe", "Abebe 0911", "Abebe​Kebede"])
def test_only_the_rule_refuses(contract: dict[str, Any], name: str) -> None:
    """The schema's lengths pass; `claimName`'s letters rule (the code's) refuses."""
    body = {"contactPhone": PHONE, "recipientName": name}
    _validator(contract, _request_schema(contract, "POST", CLAIM)).validate(body)
    with pytest.raises(ValidationError):
        ClaimIn.model_validate(body)

from __future__ import annotations

from typing import Any

from jsonschema import Draft202012Validator
from openapi_spec_validator import validate

from app.entrypoints.api import create_app
from app.shared.errors import ErrorCode


def test_openapi_yaml_is_valid(contract: dict[str, Any]) -> None:
    validate(contract)


def test_ws_schema_is_valid(ws_schema: dict[str, Any]) -> None:
    Draft202012Validator.check_schema(ws_schema)


def test_error_codes_match_contract(contract: dict[str, Any]) -> None:
    declared = contract["components"]["schemas"]["ErrorCode"]["enum"]
    assert [c.value for c in ErrorCode] == declared


def test_app_version_matches_contract(contract: dict[str, Any]) -> None:
    assert create_app().version == contract["info"]["version"]

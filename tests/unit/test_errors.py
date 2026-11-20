"""Acceptance criterion 5: ProblemError renders the contract's problem+json shape."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from pydantic import BaseModel

from app.shared.errors import ErrorCode, ProblemError, install_problem_handlers


def _problem_validator(contract: dict[str, Any]) -> Draft202012Validator:
    schema = {"$ref": "#/components/schemas/Problem", "components": contract["components"]}
    return Draft202012Validator(schema)


class _Body(BaseModel):
    amountSantim: int  # noqa: N815 — mirrors contract casing


def _app() -> FastAPI:
    app = FastAPI()
    install_problem_handlers(app)

    @app.get("/too-late")
    async def too_late() -> None:
        raise ProblemError("TOO_LATE", 409, lateByMs=400)

    @app.get("/short")
    async def short() -> None:
        raise ProblemError(ErrorCode.INSUFFICIENT_FUNDS, 402, "Top up to continue", shortfallSantim=150)

    @app.post("/validate")
    async def validate(body: _Body) -> dict[str, int]:
        return {"ok": body.amountSantim}

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("secret internal detail +251912345678")

    return app


def test_problem_error_shape(contract: dict[str, Any]) -> None:
    with TestClient(_app()) as client:
        r = client.get("/too-late")
    assert r.status_code == 409
    assert r.headers["content-type"] == "application/problem+json"
    body = r.json()
    _problem_validator(contract).validate(body)
    assert body == {
        "type": "https://drop.et/problems/too-late",
        "title": "Too late",
        "status": 409,
        "code": "TOO_LATE",
        "lateByMs": 400,
    }


def test_problem_with_detail_and_extension(contract: dict[str, Any]) -> None:
    with TestClient(_app()) as client:
        body = client.get("/short").json()
    _problem_validator(contract).validate(body)
    assert body["detail"] == "Top up to continue"
    assert body["shortfallSantim"] == 150


def test_unknown_code_rejected() -> None:
    with pytest.raises(ValueError, match="NOT_A_CODE"):
        ProblemError("NOT_A_CODE", 400)


@pytest.mark.parametrize("status", [200, 302, 600])
def test_non_error_status_rejected(status: int) -> None:
    with pytest.raises(ValueError, match="4xx/5xx"):
        ProblemError("VALIDATION", status)


def test_reserved_members_rejected() -> None:
    with pytest.raises(ValueError, match="reserved"):
        ProblemError("VALIDATION", 422, type="x", title="y")


def test_validation_error_maps_to_validation(contract: dict[str, Any]) -> None:
    with TestClient(_app()) as client:
        r = client.post("/validate", json={"amountSantim": "+251912345678 not a number"})
    assert r.status_code == 422
    assert r.headers["content-type"] == "application/problem+json"
    body = r.json()
    _problem_validator(contract).validate(body)
    assert body["code"] == "VALIDATION"
    assert body["errors"][0]["loc"] == ["body", "amountSantim"]
    assert "+251912345678" not in r.text  # inputs are never echoed


def test_unhandled_exception_is_problem_500_without_leaking(contract: dict[str, Any]) -> None:
    with TestClient(_app(), raise_server_exceptions=False) as client:
        r = client.get("/boom")
    assert r.status_code == 500
    assert r.headers["content-type"] == "application/problem+json"
    body = r.json()
    _problem_validator(contract).validate(body)
    assert body["code"] == "INTERNAL"
    assert "secret" not in r.text

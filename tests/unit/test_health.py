from __future__ import annotations

from fastapi.testclient import TestClient

from app.entrypoints import api, gateway


def test_api_healthz() -> None:
    with TestClient(api.create_app()) as client:
        r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}
    assert r.headers["x-request-id"]


def test_gateway_healthz() -> None:
    with TestClient(gateway.create_app()) as client:
        r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_unknown_route_is_problem_json() -> None:
    with TestClient(api.create_app()) as client:
        r = client.get("/v1/nope")
    assert r.status_code == 404
    assert r.headers["content-type"] == "application/problem+json"
    assert r.json()["code"] == "NOT_FOUND"

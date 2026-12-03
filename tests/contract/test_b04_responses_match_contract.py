"""B04 endpoints vs `contracts/openapi.yaml` beyond path drift (contract review #6, #13).

- Every response the B04 routes produce in these flows (successes, replays, 401/403/422/502) validates against
  the schema the contract declares for that status. Every date-time has milliseconds and a `Z`.
- The contract's request schemas and the code agree: a body the contract allows is accepted, and a body it
  forbids gets 422 (same for the `Idempotency-Key` header pattern).

Bodies come from the real app on the Testcontainers DB (slow). The contract's `$ref`s are resolved locally.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

import httpx
import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests._api import CONSENT_VERSION, MSISDN, ApiRig, start_api, stop_api
from tests._db import DbUrls
from tests._keys import KeySet

pytestmark = pytest.mark.slow
MS_UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z")
DATE_FIELDS = {"breakUntil", "excludedUntil", "pendingEffectiveAt"}


def _validator(contract: dict[str, Any], schema: dict[str, Any]) -> Draft202012Validator:
    resource = Resource.from_contents(contract, default_specification=DRAFT202012)
    registry: Registry[Any] = Registry().with_resource("urn:contract", resource)
    resolved = {"$ref": "urn:contract" + schema["$ref"]} if "$ref" in schema else schema
    return Draft202012Validator(
        resolved, registry=registry, format_checker=Draft202012Validator.FORMAT_CHECKER
    )


def _operation(contract: dict[str, Any], method: str, path: str) -> dict[str, Any]:
    op: dict[str, Any] = contract["paths"][path][method.lower()]
    return op


def _response_schema(contract: dict[str, Any], method: str, path: str, status: int) -> dict[str, Any] | None:
    responses = _operation(contract, method, path)["responses"]
    assert str(status) in responses, f"{method} {path} returned {status}, which the contract doesn't declare"
    response = responses[str(status)]
    if "$ref" in response:
        response = contract["components"]["responses"][response["$ref"].rsplit("/", 1)[-1]]
    content = response.get("content")
    if content is None:
        return None
    media = "application/json" if "application/json" in content else "application/problem+json"
    schema: dict[str, Any] = content[media]["schema"]
    return schema


def _dates_have_ms(body: Any) -> None:
    if isinstance(body, dict):
        for key, value in body.items():
            if key in DATE_FIELDS and value is not None:
                assert isinstance(value, str) and MS_UTC.fullmatch(value), (key, value)
            _dates_have_ms(value)


def check(contract: dict[str, Any], method: str, path: str, resp: httpx.Response) -> None:
    schema = _response_schema(contract, method, path, resp.status_code)
    if schema is None:
        assert resp.content == b"", f"{method} {path} {resp.status_code} should have no body"
        return
    body = resp.json()
    errors = sorted(_validator(contract, schema).iter_errors(body), key=str)
    assert not errors, f"{method} {path} {resp.status_code}: {[e.message for e in errors]}"
    _dates_have_ms(body)


async def test_b04_bodies_match_contract(api: ApiRig, contract: dict[str, Any]) -> None:
    c = api.client
    login = await c.post("/v1/auth/telebirr", json={"authCode": f"test-{MSISDN}"})
    check(contract, "POST", "/auth/telebirr", login)
    session = login.json()
    check(contract, "GET", "/me", await c.get("/v1/me", headers=api.bearer(session)))
    gated = await c.put("/v1/me/limits", json={"dailyLimitSantim": 1}, headers=api.write_headers(session))
    check(contract, "PUT", "/me/limits", gated)
    bad_consent = await c.post(
        "/v1/me/consent", json={"version": "x", "isAdult": True}, headers=api.write_headers(session)
    )
    check(contract, "POST", "/me/consent", bad_consent)
    key = uuid.uuid4()
    for _ in range(2):  # 204 and its replay
        consent = await c.post(
            "/v1/me/consent",
            json={"version": CONSENT_VERSION, "isAdult": True},
            headers=api.write_headers(session, key),
        )
        check(contract, "POST", "/me/consent", consent)

    calls: list[tuple[str, str, dict[str, Any]]] = [
        ("PATCH", "/me/preferences", {"locale": "en"}),
        ("PATCH", "/me/preferences", {}),  # 422
        ("PUT", "/me/limits", {"dailyLimitSantim": 10_000}),
        ("PUT", "/me/limits", {"dailyLimitSantim": 20_000}),  # pending raise: non-null pending fields
        ("PUT", "/me/limits", {"dailyLimitSantim": 99_999}),  # 422
        ("POST", "/me/break", {"duration": "24h"}),
        ("POST", "/me/break", {"duration": "1y"}),  # 422
    ]
    for method, path, body in calls:
        key = uuid.uuid4()
        headers = api.write_headers(session, key)
        first = await c.request(method, "/v1" + path, json=body, headers=headers)
        check(contract, method, path, first)
        if first.status_code == 200:  # the replay is a contract response too
            check(contract, method, path, await c.request(method, "/v1" + path, json=body, headers=headers))
    check(contract, "GET", "/me", await c.get("/v1/me", headers=api.bearer(session)))  # breakUntil + pending
    for method, path, body in (calls[0], calls[2], calls[5]):  # 401 on writes
        anonymous = {"Idempotency-Key": str(uuid.uuid4())}
        check(contract, method, path, await c.request(method, "/v1" + path, json=body, headers=anonymous))

    refreshed = await c.post("/v1/auth/refresh", json={"refreshToken": session["refreshToken"]})
    check(contract, "POST", "/auth/refresh", refreshed)
    retried = await c.post("/v1/auth/refresh", json={"refreshToken": session["refreshToken"]})
    assert retried.status_code == 200  # B16g: the one lost-answer retry, a fresh pair
    check(contract, "POST", "/auth/refresh", retried)
    reused = await c.post("/v1/auth/refresh", json={"refreshToken": session["refreshToken"]})
    assert reused.status_code == 401  # a second retry is reuse
    check(contract, "POST", "/auth/refresh", reused)
    check(contract, "POST", "/auth/refresh", await c.post("/v1/auth/refresh", json={}))
    for code in ("test-nope", f"test-{MSISDN}-minor", ""):
        check(contract, "POST", "/auth/telebirr", await c.post("/v1/auth/telebirr", json={"authCode": code}))
    check(contract, "GET", "/me", await c.get("/v1/me"))

    other = (await c.post("/v1/auth/telebirr", json={"authCode": "test-251922222222"})).json()
    async with api.engine.begin() as conn:
        await conn.execute(text("UPDATE users SET status = 'SUSPENDED' WHERE msisdn = '+251922222222'"))
    check(contract, "GET", "/me", await c.get("/v1/me", headers=api.bearer(other)))  # 403
    for method, path, body in [
        ("POST", "/me/consent", {"version": CONSENT_VERSION, "isAdult": True}),
        calls[0],
    ]:
        resp = await c.request(method, "/v1" + path, json=body, headers=api.write_headers(other))
        check(contract, method, path, resp)
    suspended_login = await c.post("/v1/auth/telebirr", json={"authCode": "test-251922222222"})
    check(contract, "POST", "/auth/telebirr", suspended_login)

    class Down(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("down", request=request)

    api.telebirr.adapter._client._transport = Down()
    down = await c.post("/v1/auth/telebirr", json={"authCode": f"test-{MSISDN}"})
    assert down.status_code == 502
    check(contract, "POST", "/auth/telebirr", down)


# ------------------------------------------------------------ the contract's request schemas == the code's
REQUESTS: list[tuple[str, str, list[Any]]] = [
    (
        "PUT",
        "/me/limits",
        [
            {"dailyLimitSantim": 0},
            {"monthlyLimitSantim": 200_000},
            {"dailyLimitSantim": 30_000, "monthlyLimitSantim": 1},
            {},
            {"dailyLimitSantim": 30_001},
            {"dailyLimitSantim": -1},
            {"dailyLimitSantim": 1.5},
            {"dailyLimitSantim": "1"},
            {"dailyLimitSantim": None},
            {"daily_limit_santim": 1},
            {"dailyLimitSantim": 1, "x": 1},
            [],
        ],
    ),
    (
        "PATCH",
        "/me/preferences",
        [
            {"locale": "om"},
            {"showMaskedPhone": True, "newDropAlerts": False},
            {},
            {"locale": "fr"},
            {"locale": None},
            {"smsReminders": 1},
            {"sms_reminders": True},
            {"theme": "dark"},
        ],
    ),
    (
        "POST",
        "/me/break",
        [{"duration": "6m"}, {"duration": "7d"}, {}, {"duration": "1d"}, {"duration": "24h", "extra": 1}],
    ),
    (
        "POST",
        "/auth/refresh",
        [
            {"refreshToken": "x"},
            {},
            {"refreshToken": ""},
            {"refreshToken": "x" * 513},
            {"refresh_token": "x"},
        ],
    ),
    (
        "POST",
        "/auth/telebirr",
        [
            {"authCode": "x"},
            {},
            {"authCode": ""},
            {"authCode": "x" * 513},
            {"authCode": 1},
            {"authCode": "x", "y": 1},
        ],
    ),
]


def _request_schema(contract: dict[str, Any], method: str, path: str) -> dict[str, Any]:
    body = _operation(contract, method, path)["requestBody"]
    schema: dict[str, Any] = body["content"]["application/json"]["schema"]
    return schema


@pytest.mark.parametrize(("method", "path", "bodies"), REQUESTS, ids=[f"{m} {p}" for m, p, _ in REQUESTS])
async def test_request_validation_matches_contract(
    api: ApiRig, contract: dict[str, Any], method: str, path: str, bodies: list[Any]
) -> None:
    session = await api.consented_session()
    validator = _validator(contract, _request_schema(contract, method, path))
    for body in bodies:
        allowed = validator.is_valid(body)
        resp = await api.client.request(method, "/v1" + path, json=body, headers=api.write_headers(session))
        refused = resp.status_code == 422 and resp.json()["code"] == "VALIDATION"
        assert allowed != refused, (
            f"{method} {path} {body!r}: contract allows={allowed}, got {resp.status_code}"
        )


@pytest.mark.parametrize(
    "key",
    [
        "0193a3f0-1c2d-4e5f-8a9b-0c1d2e3f4a5b",
        "0193A3F0-1C2D-4E5F-8A9B-0C1D2E3F4A5B",
        "0193a3f01c2d4e5f8a9b0c1d2e3f4a5b",
        "{0193a3f0-1c2d-4e5f-8a9b-0c1d2e3f4a5b}",
        "urn:uuid:0193a3f0-1c2d-4e5f-8a9b-0c1d2e3f4a5b",
        "not-a-uuid",
    ],
)
async def test_idempotency_key_pattern_matches_contract(
    api: ApiRig, contract: dict[str, Any], key: str
) -> None:
    session = await api.consented_session()
    pattern = contract["components"]["parameters"]["IdempotencyKey"]["schema"]["pattern"]
    allowed = re.search(pattern, key) is not None
    headers = api.bearer(session) | {"Idempotency-Key": key}
    resp = await api.client.put("/v1/me/limits", json={"dailyLimitSantim": 1}, headers=headers)
    assert allowed == (resp.status_code == 200), (key, resp.status_code)


async def test_safer_play_off_bodies_match_contract(
    app_engine: AsyncEngine,
    clean_db: DbUrls,
    telebirr_keys: KeySet,
    redis_url: str,
    contract: dict[str, Any],
) -> None:
    """B20c (contract-keeper MINOR 2): what phase 1 serves on the two settings routes, safer play off: a 409
    `FLAG_OFF` that is the contract's `Problem` (the rig above runs with it on)."""
    rig, lifespan = await start_api(app_engine, telebirr_keys, clean_db, redis_url, safer_play_enabled=False)
    try:
        session = await rig.consented_session()
        for method, path, body in (
            ("PUT", "/me/limits", {"dailyLimitSantim": 10_000}),
            ("POST", "/me/break", {"duration": "24h"}),
        ):
            resp = await rig.client.request(
                method, "/v1" + path, json=body, headers=rig.write_headers(session)
            )
            assert (resp.status_code, resp.json()["code"]) == (409, "FLAG_OFF"), resp.text
            check(contract, method, path, resp)
    finally:
        await stop_api(rig, lifespan)

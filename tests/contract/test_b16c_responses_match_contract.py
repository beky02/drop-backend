"""B16c (criterion 1): every answer sign-up and the handle routes give in these flows validates against the
schema the contract declares for its status (`Session`, the check and suggest bodies, the problems with
`reason`). Bodies come from the real app on the Testcontainers DB (slow)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from tests._api import ApiRig
from tests._signup import account_with_handle, signup_body, signup_token
from tests.contract.test_b04_responses_match_contract import check

pytestmark = pytest.mark.slow

SIGNUP, CHECK, SUGGEST = "/auth/signup", "/handles/check", "/handles/suggest"


async def test_b16c_bodies_match_contract(api: ApiRig, contract: dict[str, Any]) -> None:
    c = api.client
    seen: list[tuple[str, str, httpx.Response]] = []

    async def post(body: dict[str, Any], key: uuid.UUID | str | None = None) -> httpx.Response:
        resp = await c.post(f"/v1{SIGNUP}", json=body, headers={"Idempotency-Key": str(key or uuid.uuid4())})
        seen.append(("POST", SIGNUP, resp))
        return resp

    async def get(path: str, headers: dict[str, str], **params: str) -> httpx.Response:
        resp = await c.get(f"/v1{path}", params=params, headers=headers)
        seen.append(("GET", path, resp))
        return resp

    await account_with_handle(api.engine, "Taken_1")
    token = await signup_token(api)
    with_token = {"Signup-Token": token}
    assert (await get(CHECK, with_token, handle="Selam_42")).json()["available"] is True
    assert (await get(CHECK, with_token, handle="taken_1")).json()["reason"] == "TAKEN"
    assert (await get(CHECK, with_token, handle="ab")).json()["reason"] == "TOO_SHORT"
    assert (await get(CHECK, with_token, handle="")).status_code == 422
    assert (await get(CHECK, {}, handle="Selam_42")).status_code == 401
    assert (await get(SUGGEST, with_token)).status_code == 200
    assert (await get(SUGGEST, {})).status_code == 401

    reasons = [
        ("ab", "TOO_SHORT"),
        ("A" * 17, "TOO_LONG"),
        ("1abc", "BAD_CHARACTERS"),
        ("Selamሰላም", "MIXED_SCRIPTS"),
        ("Selam123456", "NOT_ALLOWED"),
    ]
    for handle, reason in reasons:  # the schema doesn't require `reason`: check it is there and right
        invalid = (await post(signup_body(token, handle))).json()
        assert (invalid["code"], invalid.get("reason")) == ("HANDLE_INVALID", reason)
    assert (await post(signup_body(token, consentVersion="old"))).status_code == 422
    assert (await post(signup_body(token, "TAKEN_1"))).status_code == 409
    assert (await post(signup_body(token), "0190c5a0-0000-7000-8000-00000000000a")).status_code == 422
    key = uuid.uuid4()
    made = await post(signup_body(token), key)
    assert made.status_code == 201
    remade = await post(signup_body(token), key)  # the replay: it revokes `made`'s family
    assert remade.status_code == 201
    assert (await post(signup_body(token, "Other_1"), key)).status_code == 422
    assert (await post(signup_body(token))).status_code == 400  # used, another key
    session = remade.json()
    assert (await get(CHECK, api.bearer(session), handle="Selam_42")).json()["reason"] == "TAKEN"
    assert (await get(SUGGEST, api.bearer(session))).status_code == 200
    async with api.engine.begin() as conn:  # a closed account's session: 403 on both
        await conn.execute(text("UPDATE users SET status = 'CLOSED' WHERE handle = 'Selam_42'"))
    assert (await get(CHECK, api.bearer(session), handle="Abebe_1")).status_code == 403
    assert (await get(SUGGEST, api.bearer(session))).status_code == 403

    statuses = set()
    for method, path, resp in seen:
        check(contract, method, path, resp)
        statuses.add((path, resp.status_code))
    assert statuses == {
        (SIGNUP, 201),
        (SIGNUP, 400),
        (SIGNUP, 409),
        (SIGNUP, 422),
        (CHECK, 200),
        (CHECK, 401),
        (CHECK, 403),
        (CHECK, 422),
        (SUGGEST, 200),
        (SUGGEST, 401),
        (SUGGEST, 403),
    }

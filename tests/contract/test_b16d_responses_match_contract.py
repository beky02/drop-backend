"""B16d (criterion 1): every answer support's session revoke gives validates against the schema the contract
declares for its status (204 empty, the problems for 401, 403, 404, 422 and 503). Bodies come from the real
app on the Testcontainers DB (slow)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from tests._api import ApiRig
from tests.contract.test_b04_responses_match_contract import check

pytestmark = pytest.mark.slow

REVOKE = "/admin/users/{userId}/sessions/revoke"
WHY = "lost phone, reported by the owner"


async def test_b16d_bodies_match_contract(api: ApiRig, contract: dict[str, Any]) -> None:
    seen: list[httpx.Response] = []

    async def post(user_id: object, body: dict[str, Any], headers: dict[str, str]) -> httpx.Response:
        resp = await api.client.post(f"/v1/admin/users/{user_id}/sessions/revoke", json=body, headers=headers)
        seen.append(resp)
        return resp

    session = await api.consented_session()
    user_id = await api.user_id(session)
    key = uuid.uuid4()
    assert (await post(user_id, {"reason": WHY}, api.admin_headers("SUPPORT", key=key))).status_code == 204
    assert (await post(user_id, {"reason": WHY}, api.admin_headers("SUPPORT", key=key))).status_code == 204
    assert (await post(user_id, {"reason": WHY}, api.admin_headers("FINANCE"))).status_code == 403
    assert (await post(user_id, {"reason": WHY}, {"Idempotency-Key": str(key)})).status_code == 401
    assert (await post(uuid.uuid4(), {"reason": WHY}, api.admin_headers("OPS"))).status_code == 404
    assert (await post("nope", {"reason": WHY}, api.admin_headers("OPS"))).status_code == 422
    assert (await post(user_id, {"reason": "abc"}, api.admin_headers("OPS"))).status_code == 422
    busy_key = uuid.uuid4()
    async with api.engine.connect() as holder:  # the account busy past the 2 s lock_timeout: 503
        await holder.execute(text("SELECT 1 FROM users WHERE id = :u FOR UPDATE"), {"u": user_id})
        busy = await post(user_id, {"reason": WHY}, api.admin_headers("OPS", key=busy_key))
        await holder.rollback()
    assert busy.status_code == 503 and "retry-after" in busy.headers, busy.text
    async with api.engine.connect() as conn:  # nothing stored or audited by the 503
        stored = (await conn.execute(text("SELECT count(*) FROM admin_idempotency_keys"))).scalar_one()
        audited = (
            await conn.execute(text("SELECT count(*) FROM audit_log WHERE action = 'user.sessions_revoked'"))
        ).scalar_one()
    assert (stored, audited) == (1, 1)  # the first 204's only
    assert (await post(user_id, {"reason": WHY}, api.admin_headers("OPS", key=busy_key))).status_code == 204

    statuses = set()
    for resp in seen:
        check(contract, "POST", REVOKE, resp)
        statuses.add(resp.status_code)
        if resp.status_code != 204:  # B04's `check` reads the body, not its type
            assert resp.headers["content-type"].startswith("application/problem+json"), resp.status_code
    assert statuses == {204, 401, 403, 404, 422, 503}

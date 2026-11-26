"""B16 (criterion 1): every answer the phone login routes give in these flows validates against the schema the
contract declares for its status (`OtpVerifyResult` both ways, the problems with `triesLeft`, `lockedUntil`,
`reason`), with millisecond date-times. Bodies come from the real app on the Testcontainers DB (slow)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.shared.ids import uuid7
from tests._api import E164, MSISDN, ApiRig
from tests.contract.test_b04_responses_match_contract import check

pytestmark = pytest.mark.slow

REQUEST, VERIFY, LOGOUT, TELEBIRR = "/auth/otp/request", "/auth/otp/verify", "/auth/logout", "/auth/telebirr"


def _ms(value: str) -> None:
    assert len(value) == 24 and value.endswith("Z") and value[19] == ".", value


async def test_b16_bodies_match_contract(api: ApiRig, contract: dict[str, Any]) -> None:
    c = api.client
    seen: list[tuple[str, httpx.Response]] = []

    async def post(path: str, body: dict[str, Any], headers: dict[str, str] | None = None) -> httpx.Response:
        resp = await c.post(f"/v1{path}", json=body, headers=headers or {})
        seen.append((path, resp))
        return resp

    def key() -> dict[str, str]:
        return {"Idempotency-Key": str(uuid.uuid4())}

    sent = await post(REQUEST, {"phone": E164, "channel": "sms", "locale": "am"})
    assert sent.status_code == 202
    _ms(sent.json()["expiresAt"])
    _ms(sent.json()["resendAvailableAt"])
    assert (await post(REQUEST, {"phone": E164, "channel": "voice", "locale": "en"})).status_code == 409
    assert (await post(REQUEST, {"phone": "+2518", "channel": "sms", "locale": "en"})).status_code == 422
    assert (
        await post(REQUEST, {"phone": "+251812345678", "channel": "sms", "locale": "en"})
    ).status_code == 422
    code = api.sms.last_code(E164)
    wrong = f"{(int(code) + 1) % 1_000_000:06d}"
    assert (await post(VERIFY, {"phone": E164, "code": wrong}, key())).status_code == 400  # triesLeft
    profile = await post(VERIFY, {"phone": E164, "code": code}, key())
    assert profile.json()["result"] == "PROFILE_REQUIRED"
    _ms(profile.json()["signupExpiresAt"])
    assert (await post(VERIFY, {"phone": E164, "code": code}, key())).status_code == 400  # CODE_EXPIRED
    assert (await post(VERIFY, {"phone": E164, "code": "12345"}, key())).status_code == 422
    v7 = {"Idempotency-Key": "0190c5a0-0000-7000-8000-00000000000a"}
    assert (await post(VERIFY, {"phone": E164, "code": code}, v7)).status_code == 422

    session = await api.login("251912000123")  # the mock makes an account: its code signs in
    other = "+251912000123"
    await post(REQUEST, {"phone": other, "channel": "sms", "locale": "en"})
    signed = await post(VERIFY, {"phone": other, "code": api.sms.last_code(other)}, key())
    assert signed.json()["result"] == "SIGNED_IN"
    assert (await post(LOGOUT, {"refreshToken": session["refreshToken"]})).status_code == 204
    assert (await post(LOGOUT, {"refreshToken": ""})).status_code == 422

    locked = "+251912000124"
    await post(REQUEST, {"phone": locked, "channel": "sms", "locale": "en"})
    locked_wrong = f"{(int(api.sms.last_code(locked)) + 1) % 1_000_000:06d}"
    for _ in range(3):
        await post(VERIFY, {"phone": locked, "code": locked_wrong}, key())
    assert (await post(VERIFY, {"phone": locked, "code": locked_wrong}, key())).status_code == 429
    lock = await post(REQUEST, {"phone": locked, "channel": "sms", "locale": "en"})
    assert lock.status_code == 429 and lock.json()["code"] == "OTP_LOCKED"
    _ms(lock.json()["lockedUntil"])

    suspended = "+251912000125"
    async with api.engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO users (id, msisdn, handle, kyc_level, status) "
                "VALUES (:id, :m, 'Sus_1', 0, 'CLOSED')"
            ),
            {"id": uuid7(), "m": suspended},
        )
    await post(REQUEST, {"phone": suspended, "channel": "sms", "locale": "en"})
    assert (
        await post(VERIFY, {"phone": suspended, "code": api.sms.last_code(suspended)}, key())
    ).status_code == 403

    api.sms.fail_next = 1
    assert (
        await post(REQUEST, {"phone": "+251912000126", "channel": "sms", "locale": "en"})
    ).status_code == 503

    async with api.engine.begin() as conn:  # a phone account for MSISDN: the telebirr login must refuse it
        await conn.execute(
            text("INSERT INTO users (id, msisdn, handle, kyc_level) VALUES (:id, :m, 'Ph_1', 0)"),
            {"id": uuid7(), "m": "+" + MSISDN},
        )
    refused = await post(TELEBIRR, {"authCode": f"test-{MSISDN}"})
    assert refused.status_code == 403

    statuses = set()
    for path, resp in seen:
        check(contract, "POST", path, resp)
        statuses.add((path, resp.status_code))
    assert {
        (REQUEST, 202),
        (REQUEST, 409),
        (REQUEST, 422),
        (REQUEST, 429),
        (REQUEST, 503),
        (VERIFY, 200),
        (VERIFY, 400),
        (VERIFY, 403),
        (VERIFY, 422),
        (VERIFY, 429),
        (LOGOUT, 204),
        (LOGOUT, 422),
        (TELEBIRR, 403),
    } <= statuses

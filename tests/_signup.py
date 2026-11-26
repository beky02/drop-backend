"""B16c test helpers: a sign-up token for a new number, a sign-up body and the sign-up call, through the rig's
phone login (the code is read from the rig's in-memory SMS port, as a phone would)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.shared.ids import uuid7
from tests._api import CONSENT_VERSION, ApiRig

NEW = "+251912000901"  # a number with no account


async def signup_token(rig: ApiRig, phone: str = NEW) -> str:
    """Verify a new number's code; the PROFILE_REQUIRED answer's sign-up token."""
    assert (await rig.otp_request(phone)).status_code == 202
    resp = await rig.otp_verify(rig.sms.last_code(phone), phone)
    body = resp.json()
    assert resp.status_code == 200 and body["result"] == "PROFILE_REQUIRED", resp.text
    token: str = body["signupToken"]
    return token


def signup_body(token: str, handle: str = "Selam_42", **overrides: Any) -> dict[str, Any]:
    return {
        "signupToken": token,
        "handle": handle,
        "locale": "am",
        "smsReminders": True,
        "isAdult": True,
        "consentVersion": CONSENT_VERSION,
        **overrides,
    }


async def signup(
    rig: ApiRig, body: dict[str, Any], key: uuid.UUID | str | None = None, **headers: str
) -> httpx.Response:
    return await rig.client.post(
        "/v1/auth/signup", json=body, headers={"Idempotency-Key": str(key or uuid.uuid4()), **headers}
    )


async def account_with_handle(engine: AsyncEngine, handle: str, msisdn: str = "+251912000999") -> uuid.UUID:
    """An account made by phone holding `handle` (no telebirr open id, no name)."""
    user_id = uuid7()
    async with engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO users (id, msisdn, handle, kyc_level) VALUES (:id, :m, :h, 0)"),
            {"id": user_id, "m": msisdn, "h": handle},
        )
    return user_id

"""B04 criteria 1 and 5: mock telebirr login → session → `/me` defaults; refresh rotation and reuse."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests._api import CONSENT_VERSION, MSISDN, ApiRig, age_refresh_tokens

pytestmark = pytest.mark.slow


async def _count(engine: AsyncEngine, sql: str, **params: object) -> int:
    async with engine.connect() as conn:
        return int((await conn.execute(text(sql), params)).scalar_one())


# ---------------------------------------------------------------- criterion 1
async def test_mock_auth_code_gives_session_and_me_defaults(api: ApiRig) -> None:
    session = await api.login()
    assert set(session) == {"accessToken", "refreshToken", "expiresIn", "consentRequired"}
    assert session["expiresIn"] == 900
    assert session["consentRequired"] is True
    me = await api.me(session)
    assert me["phoneMasked"] == "+251 9•• ••• •42"
    assert me["preferences"] == {
        "locale": "en",  # B16 (O8): English by default
        "showMaskedPhone": False,
        "remindersEnabled": True,
        "smsReminders": True,  # B22e (0021, O14): on for an account not made by sign-up
        "newDropAlerts": False,
        "homeChecklistHidden": False,  # B22e
    }
    assert me["limits"] == {
        "dailyLimitSantim": 30_000,
        "monthlyLimitSantim": 200_000,
        "todaySpentSantim": 0,
        "monthSpentSantim": 0,
        "pendingDailyLimitSantim": None,
        "pendingMonthlyLimitSantim": None,
        "pendingEffectiveAt": None,
    }
    assert (me["breakUntil"], me["excludedUntil"], me["freeTokens"]) == (None, None, 0)
    assert me["consentVersion"] is None and me["kycLevel"] == 2
    assert (me["consentRequired"], me["currentConsentVersion"]) == (True, CONSENT_VERSION)
    assert me["handle"].split("_")[0] == me["displayName"].split()[0]
    assert MSISDN not in str(me)  # never the full number, not even to the owner on /me


async def test_second_login_same_user_same_handle(api: ApiRig) -> None:
    first = await api.me(await api.login())
    second = await api.me(await api.login())
    assert (first["userId"], first["handle"]) == (second["userId"], second["handle"])
    assert await _count(api.engine, "SELECT count(*) FROM users") == 1
    assert await _count(api.engine, "SELECT count(*) FROM auth_sessions") == 2  # one per login


async def test_login_after_consent_says_not_required(api: ApiRig) -> None:
    await api.consent(await api.login())
    assert (await api.login())["consentRequired"] is False


async def test_login_updates_kyc_fields(api: ApiRig) -> None:
    await api.login()
    async with api.engine.begin() as conn:
        await conn.execute(text("UPDATE users SET kyc_level = 1, display_name = 'Old Name'"))
    await api.login()
    async with api.engine.connect() as conn:
        row = (await conn.execute(text("SELECT kyc_level, display_name, msisdn FROM users"))).one()
    assert row.kyc_level == 2 and row.display_name != "Old Name" and row.msisdn == f"+{MSISDN}"


@pytest.mark.parametrize("code", ["nope", "test-0912345642", "test-251812345642"])
async def test_invalid_auth_code_401(api: ApiRig, code: str) -> None:
    resp = await api.client.post("/v1/auth/telebirr", json={"authCode": code})
    assert resp.status_code == 401
    assert resp.headers["content-type"] == "application/problem+json"
    assert resp.json()["code"] == "UNAUTHENTICATED"
    assert await _count(api.engine, "SELECT count(*) FROM users") == 0


@pytest.mark.parametrize("body", [{}, {"authCode": ""}, {"authCode": 5}, {"authCode": "x", "extra": 1}])
async def test_login_body_validation(api: ApiRig, body: dict[str, object]) -> None:
    resp = await api.client.post("/v1/auth/telebirr", json=body)
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION"


async def test_telebirr_down_maps_to_problem(api: ApiRig) -> None:
    import httpx

    class Down(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("down", request=request)

    api.telebirr.adapter._client._transport = Down()
    resp = await api.client.post("/v1/auth/telebirr", json={"authCode": f"test-{MSISDN}"})
    assert resp.status_code == 502
    assert resp.json()["code"] == "INTERNAL"


@pytest.mark.parametrize(("suffix", "code"), [("-minor", "AGE_RESTRICTED"), ("-nodob-l1", "AGE_RESTRICTED")])
async def test_age_gate_refuses_login_and_stores_nothing(api: ApiRig, suffix: str, code: str) -> None:
    resp = await api.client.post("/v1/auth/telebirr", json={"authCode": f"test-{MSISDN}{suffix}"})
    assert resp.status_code == 403
    assert resp.json()["code"] == code
    assert await _count(api.engine, "SELECT count(*) FROM users") == 0
    assert await _count(api.engine, "SELECT count(*) FROM auth_sessions") == 0


@pytest.mark.parametrize("status", ["SUSPENDED", "CLOSED"])
async def test_inactive_account_forbidden(api: ApiRig, status: str) -> None:
    session = await api.login()
    async with api.engine.begin() as conn:
        await conn.execute(text("UPDATE users SET status = :s"), {"s": status})
    resp = await api.client.post("/v1/auth/telebirr", json={"authCode": f"test-{MSISDN}"})
    assert (resp.status_code, resp.json()["code"]) == (403, "FORBIDDEN")
    me = await api.client.get("/v1/me", headers=api.bearer(session))  # live access token stops working too
    assert (me.status_code, me.json()["code"]) == (403, "FORBIDDEN")
    refreshed = await api.client.post("/v1/auth/refresh", json={"refreshToken": session["refreshToken"]})
    assert refreshed.status_code == 401


# ---------------------------------------------------------------- access tokens
@pytest.mark.parametrize(
    "header", [None, "Bearer", "Bearer nope", "Basic abc", "Bearer eyJhbGciOiJub25lIn0.eyJzdWIiOiJ4In0."]
)
async def test_me_requires_valid_bearer(api: ApiRig, header: str | None) -> None:
    headers = {} if header is None else {"Authorization": header}
    resp = await api.client.get("/v1/me", headers=headers)
    assert resp.status_code == 401
    assert resp.json()["code"] == "UNAUTHENTICATED"


# ---------------------------------------------------------------- criterion 5
async def _refresh(api: ApiRig, token: str) -> tuple[int, dict[str, object]]:
    resp = await api.client.post("/v1/auth/refresh", json={"refreshToken": token})
    return resp.status_code, resp.json()


async def test_refresh_rotates(api: ApiRig) -> None:
    a = await api.login()
    status, b = await _refresh(api, a["refreshToken"])
    assert status == 200
    assert b["refreshToken"] != a["refreshToken"] and b["accessToken"] != a["accessToken"]
    assert b["consentRequired"] is True
    await api.me(b)  # the new access token works
    status, c = await _refresh(api, str(b["refreshToken"]))
    assert status == 200 and c["refreshToken"] not in (a["refreshToken"], b["refreshToken"])


async def test_refresh_reuse_revokes_family(api: ApiRig) -> None:
    a = await api.login()
    other = await api.login()  # a second, independent session of the same user
    _, b = await _refresh(api, a["refreshToken"])
    await age_refresh_tokens(api.engine)  # outside B16g's lost-answer window (30 s)
    status, problem = await _refresh(api, a["refreshToken"])  # reuse of A
    assert (status, problem["code"]) == (401, "UNAUTHENTICATED")
    assert (await _refresh(api, str(b["refreshToken"])))[0] == 401  # B died with the family
    me = await api.client.get("/v1/me", headers=api.bearer(b))
    assert me.status_code == 401  # and so did B's access token
    async with api.engine.connect() as conn:
        reasons = [
            r[0] for r in await conn.execute(text("SELECT revoke_reason FROM auth_sessions ORDER BY id"))
        ]
        audits = (
            await conn.execute(
                text("SELECT count(*) FROM audit_log WHERE action = 'auth.refresh_reuse_detected'")
            )
        ).scalar_one()
    assert reasons == ["REUSE_DETECTED", None]  # committed despite the 401; the other session lives
    assert audits == 1
    await api.me(other)
    assert (await _refresh(api, a["refreshToken"]))[0] == 401  # reusing again: still 401, no second audit
    assert await _count(api.engine, "SELECT count(*) FROM audit_log") == 1


async def test_expired_refresh_401(api: ApiRig) -> None:
    a = await api.login()
    async with api.engine.begin() as conn:
        await conn.execute(text("UPDATE refresh_tokens SET expires_at = issued_at + interval '1 ms'"))
    assert (await _refresh(api, a["refreshToken"]))[0] == 401
    assert await _count(api.engine, "SELECT count(*) FROM auth_sessions WHERE revoked_at IS NOT NULL") == 0


@pytest.mark.parametrize("token", ["unknown-token", "x" * 512])
async def test_unknown_refresh_401(api: ApiRig, token: str) -> None:
    assert (await _refresh(api, token))[0] == 401


async def test_refresh_tokens_stored_hashed_only(api: ApiRig) -> None:
    a = await api.login()
    async with api.engine.connect() as conn:
        hashes = [bytes(r[0]) for r in await conn.execute(text("SELECT token_hash FROM refresh_tokens"))]
    assert len(hashes) == 1 and len(hashes[0]) == 32
    assert a["refreshToken"].encode() not in hashes[0]


async def test_auth_and_me_responses_are_not_cacheable(api: ApiRig) -> None:
    resp = await api.client.post("/v1/auth/telebirr", json={"authCode": f"test-{MSISDN}"})
    assert resp.headers["cache-control"] == "no-store"
    me = await api.client.get("/v1/me", headers=api.bearer(resp.json()))
    assert me.headers["cache-control"] == "no-store"
    assert (await api.client.get("/healthz")).headers.get("cache-control") is None


async def test_session_has_an_absolute_lifetime(api: ApiRig) -> None:
    """B16 (O34): a session ends 90 days after its login at the latest (0.13.2: 30)."""
    a = await api.login()
    async with api.engine.begin() as conn:
        await conn.execute(
            text("UPDATE auth_sessions SET created_at = clock_timestamp() - interval '91 days'")
        )
    assert (await _refresh(api, a["refreshToken"]))[0] == 401
    assert await _count(api.engine, "SELECT count(*) FROM auth_sessions WHERE revoked_at IS NOT NULL") == 0


async def test_session_ends_90_days_after_login(api: ApiRig) -> None:
    """B16 (O34): 60 days after login a session still refreshes (it slid); the cap is 90."""
    a = await api.login()
    async with api.engine.begin() as conn:
        await conn.execute(
            text("UPDATE auth_sessions SET created_at = clock_timestamp() - interval '60 days'")
        )
    assert (await _refresh(api, a["refreshToken"]))[0] == 200


async def test_refresh_slides_30_days(api: ApiRig) -> None:
    """B16 (O34): each refresh token lives 30 days from its issue (0.13.2: 7)."""
    a = await api.login()
    assert (await _refresh(api, a["refreshToken"]))[0] == 200
    lives = await _count(
        api.engine,
        "SELECT extract(epoch FROM max(expires_at - issued_at))::int FROM refresh_tokens "
        "WHERE used_at IS NULL",
    )
    assert lives == 30 * 24 * 3600


async def test_reuse_revocation_survives_a_busy_audit_lock(api: ApiRig) -> None:
    """Concurrency review #2: the revocation commits first; a stuck audit write can't roll it back."""
    from app.modules.audit.interface import AUDIT_LOCK_KEY

    a = await api.login()
    _, b = await _refresh(api, a["refreshToken"])
    await age_refresh_tokens(api.engine)  # outside B16g's lost-answer window: reuse
    async with api.engine.connect() as holder:
        await holder.execute(text("SELECT pg_advisory_lock(:k)"), {"k": AUDIT_LOCK_KEY})
        await holder.commit()
        try:
            status, _ = await _refresh(api, a["refreshToken"])  # the audit write times out after 2 s
        finally:
            await holder.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": AUDIT_LOCK_KEY})
            await holder.commit()
    assert status == 401
    assert (await _refresh(api, str(b["refreshToken"])))[0] == 401  # the family is still revoked
    assert (
        await _count(api.engine, "SELECT count(*) FROM auth_sessions WHERE revoke_reason = 'REUSE_DETECTED'")
        == 1
    )


@pytest.mark.parametrize(
    "body", [{"auth_code": f"test-{MSISDN}"}, {"authCode": f"test-{MSISDN}", "auth_code": "x"}]
)
async def test_snake_case_fields_are_unknown(api: ApiRig, body: dict[str, object]) -> None:
    resp = await api.client.post("/v1/auth/telebirr", json=body)
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION")

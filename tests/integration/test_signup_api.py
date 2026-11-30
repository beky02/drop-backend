"""B16c: `POST /auth/signup` and its 15-minute replay (plan §2 criterion 3; ADR-018 Decisions 4–5).

The sign-up token comes from the rig's phone login (`tests/_signup.py`). Windows are moved in the database by
minutes (no sleep, no wall-clock timing: B13a).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.auth import signup as signup_module
from app.modules.auth.hashing import AuthHasher
from app.modules.auth.interface import purge_expired_logins
from app.shared.errors import ErrorCode, ProblemError
from tests._api import ApiRig, start_api, stop_api
from tests._db import DbUrls
from tests._keys import KeySet
from tests._signup import NEW, account_with_handle, signup, signup_body, signup_token

pytestmark = pytest.mark.slow


@pytest.fixture
def make_rig(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> Callable[..., Any]:
    @asynccontextmanager
    async def build(**overrides: Any) -> AsyncIterator[ApiRig]:
        rig, lifespan = await start_api(app_engine, telebirr_keys, clean_db, redis_url, **overrides)
        try:
            yield rig
        finally:
            await stop_api(rig, lifespan)

    return build


async def _token_row(rig: ApiRig, token: str) -> Any:
    token_hash = AuthHasher(rig.settings.auth_hash_secret).signup_token(token)
    async with rig.engine.connect() as conn:
        return (
            await conn.execute(text("SELECT * FROM signup_tokens WHERE token_hash = :h"), {"h": token_hash})
        ).first()


async def _user(rig: ApiRig, msisdn: str = NEW) -> Any:
    async with rig.engine.connect() as conn:
        return (await conn.execute(text("SELECT * FROM users WHERE msisdn = :m"), {"m": msisdn})).first()


async def _session_row(rig: ApiRig, refresh_token: str) -> Any:
    from app.modules.auth.tokens import refresh_token_hash

    async with rig.engine.connect() as conn:
        return (
            await conn.execute(
                text(
                    "SELECT s.* FROM auth_sessions s JOIN refresh_tokens t ON t.session_id = s.id "
                    "WHERE t.token_hash = :h"
                ),
                {"h": refresh_token_hash(refresh_token)},
            )
        ).first()


async def _refresh(rig: ApiRig, session: dict[str, Any]) -> int:
    resp = await rig.client.post("/v1/auth/refresh", json={"refreshToken": session["refreshToken"]})
    return resp.status_code


_SHIFTS: dict[str, str] = {
    # the token issued 20 minutes ago: expired (15 minutes)
    "expired": (
        "UPDATE signup_tokens SET created_at = created_at - interval '20 minutes', "
        "expires_at = expires_at - interval '20 minutes' WHERE token_hash = :h"
    ),
    # a used token past its expiry, its replay window still open
    "past_expiry": (
        "UPDATE signup_tokens SET expires_at = clock_timestamp() - interval '1 minute', "
        "created_at = clock_timestamp() - interval '20 minutes' WHERE token_hash = :h"
    ),
    "replay_over": (
        "UPDATE signup_tokens SET replay_until = clock_timestamp() - interval '1 minute' "
        "WHERE token_hash = :h"
    ),
}


async def _shift_token(rig: ApiRig, token: str, shift: str) -> None:
    """Move the token row's times (fixed statements only)."""
    token_hash = AuthHasher(rig.settings.auth_hash_secret).signup_token(token)
    async with rig.engine.begin() as conn:
        await conn.execute(text(_SHIFTS[shift]), {"h": token_hash})


# ---------------------------------------------------------------- sign-up
async def test_signup_makes_account_consent_preference_and_session(api: ApiRig) -> None:
    token = await signup_token(api)
    resp = await signup(api, signup_body(token, "Selam_42", locale="om", smsReminders=False))
    assert resp.status_code == 201, resp.text
    session = resp.json()
    assert set(session) == {"accessToken", "refreshToken", "expiresIn", "consentRequired"}
    assert session["consentRequired"] is False
    me = await api.me(session)
    assert me["handle"] == "Selam_42" and me["displayName"] is None and me["kycLevel"] == 0
    assert me["consentRequired"] is False and me["consentVersion"] == api.settings.consent_version
    assert me["preferences"]["locale"] == "om" and me["preferences"]["smsReminders"] is False
    assert me["preferences"]["newDropAlerts"] is False and me["preferences"]["showMaskedPhone"] is False
    user = await _user(api)
    assert user.telebirr_open_id is None and user.display_name is None and user.dob is None
    assert user.status == "ACTIVE" and user.consent_at is not None
    assert user.handle_changed_at is None  # D2: the first rename may come at once
    async with api.engine.connect() as conn:
        audit = (
            await conn.execute(
                text("SELECT action, data FROM audit_log WHERE entity_id = :u ORDER BY id"), {"u": user.id}
            )
        ).all()
    assert [(a.action, a.data) for a in audit] == [
        ("user.consent_accepted", {"version": api.settings.consent_version, "isAdult": True}),
        (
            "user.signed_up",
            {
                "consentVersion": api.settings.consent_version,
                "isAdult": True,
                "locale": "om",
                "smsReminders": False,
                "demoCreditSantim": 100_000,  # B16a: the sign-up credit
            },
        ),
    ]
    assert await _refresh(api, session) == 200


async def test_signups_switch_decides_sms_reminders(api: ApiRig) -> None:
    """B22e criterion 4b: on by default only for an account not made by sign-up (0021); sign-up's switch
    decides for a phone account, on as well as off (the off case is the test above)."""
    resp = await signup(api, signup_body(await signup_token(api), "Selam_43", smsReminders=True))
    assert resp.status_code == 201, resp.text
    me = await api.me(resp.json())
    assert me["preferences"]["smsReminders"] is True and me["preferences"]["homeChecklistHidden"] is False


async def test_signup_session_needs_no_consent(api: ApiRig) -> None:
    session = (await signup(api, signup_body(await signup_token(api)))).json()
    resp = await api.client.patch(
        "/v1/me/preferences", json={"newDropAlerts": True}, headers=api.write_headers(session)
    )
    assert resp.status_code == 200, resp.text


async def test_the_number_signs_in_afterwards(api: ApiRig) -> None:
    assert (await signup(api, signup_body(await signup_token(api)))).status_code == 201
    signed = await api.phone_session(NEW)
    assert (await api.me(signed))["handle"] == "Selam_42"


async def test_failure_leaves_no_account_and_token_live(api: ApiRig, monkeypatch: pytest.MonkeyPatch) -> None:
    """The audit row is the last step: a failure there rolls back the account, the session and the token's
    use."""
    token = await signup_token(api)

    async def boom(*args: Any, **kwargs: Any) -> None:
        raise ProblemError(ErrorCode.INTERNAL, 503, "busy", retry_after=1)

    with monkeypatch.context() as patched:
        patched.setattr(signup_module, "audit_write", boom)
        failed = await signup(api, signup_body(token))
    assert failed.status_code == 503
    assert await _user(api) is None
    row = await _token_row(api, token)
    assert row.used_at is None and row.msisdn == NEW and row.replay_key_hash is None
    async with api.engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM auth_sessions"))).scalar_one() == 0
    assert (await signup(api, signup_body(token))).status_code == 201


@pytest.mark.parametrize("kind", ["unknown", "used", "voided", "expired"])
async def test_used_voided_expired_unknown_token_is_400(api: ApiRig, kind: str) -> None:
    token = await signup_token(api)
    if kind == "unknown":
        token = "x" * 43
    elif kind == "used":
        assert (await signup(api, signup_body(token))).status_code == 201
    elif kind == "voided":  # a replayed verify issues a newer token and voids this one
        assert (await api.otp_request(NEW)).status_code == 202
        code, key = api.sms.last_code(NEW), uuid.uuid4()
        first = (await api.otp_verify(code, NEW, key=key)).json()["signupToken"]
        second = (await api.otp_verify(code, NEW, key=key)).json()["signupToken"]
        assert first != second
        token = first
    else:
        await _shift_token(api, token, "expired")
    resp = await signup(api, signup_body(token, "Other_1"))
    assert resp.status_code == 400 and resp.json()["code"] == "SIGNUP_TOKEN_INVALID", resp.text
    assert token not in resp.text


@pytest.mark.parametrize("taken_as", ["selam_42", "SELAM_42", "Selam_42"])
async def test_taken_handle_any_case_is_409_token_still_usable(api: ApiRig, taken_as: str) -> None:
    await account_with_handle(api.engine, taken_as)
    token = await signup_token(api)
    resp = await signup(api, signup_body(token, "Selam_42"))
    assert resp.status_code == 409 and resp.json()["code"] == "HANDLE_TAKEN", resp.text
    assert await _user(api) is None and (await _token_row(api, token)).used_at is None
    assert (await signup(api, signup_body(token, "Selam_43"))).status_code == 201


@pytest.mark.parametrize(
    ("handle", "reason"),
    [
        ("ab", "TOO_SHORT"),
        ("A" * 17, "TOO_LONG"),
        ("1abc", "BAD_CHARACTERS"),
        (" Selam", "BAD_CHARACTERS"),
        ("Selamሰላም", "MIXED_SCRIPTS"),
        ("Selam123456", "NOT_ALLOWED"),
        ("ሰላም123456", "NOT_ALLOWED"),
    ],
)
async def test_invalid_handle_is_422_with_reason(api: ApiRig, handle: str, reason: str) -> None:
    token = await signup_token(api)
    resp = await signup(api, signup_body(token, handle))
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "HANDLE_INVALID" and resp.json()["reason"] == reason
    assert (await _token_row(api, token)).used_at is None


async def test_ethiopic_handle_signs_up(api: ApiRig) -> None:
    resp = await signup(api, signup_body(await signup_token(api), "ሰላም_42"))
    assert resp.status_code == 201, resp.text
    assert (await api.me(resp.json()))["handle"] == "ሰላም_42"


@pytest.mark.parametrize(
    "change",
    [
        {"consentVersion": "2020-01-01"},
        {"isAdult": False},
        {"isAdult": 1},  # B22g: the 18+ tick is a JSON true; 1 and 1.0 equal True in Python only
        {"isAdult": 1.0},
        {"isAdult": "true"},
        {"locale": "fr"},
        {"smsReminders": "yes"},
        {"handle": "A" * 65},
        {"extra": 1},
    ],
)
async def test_bad_body_is_422_validation(api: ApiRig, change: dict[str, Any]) -> None:
    token = await signup_token(api)
    resp = await signup(api, signup_body(token, **change))
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION", resp.text
    assert token not in resp.text and (await _token_row(api, token)).used_at is None
    assert await _user(api) is None  # no account either (B22g, contract review NIT 6)


async def test_token_msisdn_null_once_used(api: ApiRig) -> None:
    token = await signup_token(api)
    assert (await _token_row(api, token)).msisdn == NEW
    assert (await signup(api, signup_body(token))).status_code == 201
    row = await _token_row(api, token)
    assert row.msisdn is None and row.used_at is not None and row.user_id == (await _user(api)).id
    assert len(row.replay_key_hash) == len(row.replay_body_hash) == 32
    assert row.replay_until > row.expires_at  # the sweep keeps the row through the replay window


@pytest.mark.parametrize(
    "key", [str(uuid.uuid1()), "0190a9a8-3f6e-7b2a-9c4d-123456789abc", "not-a-uuid", None]
)
async def test_non_v4_key_is_422(api: ApiRig, key: str | None) -> None:
    token = await signup_token(api)
    headers = {} if key is None else {"Idempotency-Key": key}
    resp = await api.client.post("/v1/auth/signup", json=signup_body(token), headers=headers)
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION"
    assert (await _token_row(api, token)).used_at is None


async def test_other_live_tokens_of_the_number_are_voided(api: ApiRig) -> None:
    """Security review M2: a second verify minutes later leaves two live tokens; once one signs up, the other
    could only answer 400, so it is voided and its number dropped at once."""
    first = await signup_token(api)
    async with api.engine.begin() as conn:  # the resend wait is over
        await conn.execute(text("UPDATE otp_numbers SET resend_at = clock_timestamp()"))
    second = await signup_token(api)
    assert (await _token_row(api, second)).msisdn == NEW
    assert (await signup(api, signup_body(first))).status_code == 201
    other = await _token_row(api, second)
    assert other.voided_at is not None and other.msisdn is None and other.used_at is None
    resp = await signup(api, signup_body(second, "Other_1"))
    assert resp.status_code == 400 and resp.json()["code"] == "SIGNUP_TOKEN_INVALID"


async def test_replay_after_a_consent_bump_still_mints(make_rig: Callable[..., Any], api: ApiRig) -> None:
    """Security and concurrency NIT: the replay is checked before the consent version, so a lost 201 asked
    again after the rules changed mints (with `consentRequired` true) instead of a 422."""
    token, key = await signup_token(api), uuid.uuid4()
    body = signup_body(token)
    assert (await signup(api, body, key)).status_code == 201
    async with make_rig(consent_version="2026-12-31") as bumped:
        resp = await signup(bumped, body, key)
    assert resp.status_code == 201, resp.text
    assert resp.json()["consentRequired"] is True


async def test_number_got_an_account_meanwhile_is_400(api: ApiRig) -> None:
    token = await signup_token(api)
    await account_with_handle(api.engine, "Earlier_1", msisdn=NEW)  # e.g. a telebirr login got there first
    resp = await signup(api, signup_body(token))
    assert resp.status_code == 400 and resp.json()["code"] == "SIGNUP_TOKEN_INVALID"
    assert (await _token_row(api, token)).used_at is None


async def test_signup_not_served_is_404(make_rig: Callable[..., Any]) -> None:
    async with make_rig(otp_login_enabled=False) as rig:
        resp = await signup(rig, signup_body("x" * 43))
    assert resp.status_code == 404 and resp.json()["code"] == "NOT_FOUND"


async def test_signup_per_ip_limit(make_rig: Callable[..., Any]) -> None:
    async with make_rig(rate_limit_signup_ip_count=2) as rig:
        codes = [(await signup(rig, signup_body("x" * 43))).status_code for _ in range(3)]
    assert codes == [400, 400, 429]


# ---------------------------------------------------------------- the replay
async def test_replay_mints_and_revokes_first_replayed(api: ApiRig) -> None:
    token, key = await signup_token(api), uuid.uuid4()
    body = signup_body(token)
    first = await signup(api, body, key)
    second = await signup(api, body, key)
    assert first.status_code == second.status_code == 201, second.text
    one, two = first.json(), second.json()
    assert one["refreshToken"] != two["refreshToken"] and two["consentRequired"] is False
    assert (await _session_row(api, one["refreshToken"])).revoke_reason == "REPLAYED"
    assert await _refresh(api, one) == 401 and await _refresh(api, two) == 200
    third = await signup(api, body, key)  # the next replay revokes the one the last replay minted
    assert third.status_code == 201
    assert (await _session_row(api, two["refreshToken"])).revoke_reason == "REPLAYED"
    async with api.engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM users"))).scalar_one() == 1


async def test_replay_is_audited(api: ApiRig) -> None:
    token, key = await signup_token(api), uuid.uuid4()
    first = await signup(api, signup_body(token), key)
    await signup(api, signup_body(token), key)
    revoked = (await _session_row(api, first.json()["refreshToken"])).id
    async with api.engine.connect() as conn:
        rows = (
            await conn.execute(
                text("SELECT action, entity, data FROM audit_log WHERE entity_id = :s"), {"s": revoked}
            )
        ).all()
    assert [(r.action, r.entity, r.data["reason"]) for r in rows] == [
        ("auth.signup_replay_revoked", "auth_session", "REPLAYED")
    ]


async def test_replay_after_window_is_400(api: ApiRig) -> None:
    token, key = await signup_token(api), uuid.uuid4()
    assert (await signup(api, signup_body(token), key)).status_code == 201
    await _shift_token(api, token, "replay_over")
    resp = await signup(api, signup_body(token), key)
    assert resp.status_code == 400 and resp.json()["code"] == "SIGNUP_TOKEN_INVALID"


async def test_replay_after_logout_is_400(api: ApiRig) -> None:
    token, key = await signup_token(api), uuid.uuid4()
    session = (await signup(api, signup_body(token), key)).json()
    logout = await api.client.post("/v1/auth/logout", json={"refreshToken": session["refreshToken"]})
    assert logout.status_code == 204
    resp = await signup(api, signup_body(token), key)
    assert resp.status_code == 400 and resp.json()["code"] == "SIGNUP_TOKEN_INVALID"


async def test_replay_for_inactive_account_is_400(api: ApiRig) -> None:
    token, key = await signup_token(api), uuid.uuid4()
    assert (await signup(api, signup_body(token), key)).status_code == 201
    async with api.engine.begin() as conn:
        await conn.execute(text("UPDATE users SET status = 'SUSPENDED' WHERE msisdn = :m"), {"m": NEW})
    resp = await signup(api, signup_body(token), key)
    assert resp.status_code == 400 and resp.json()["code"] == "SIGNUP_TOKEN_INVALID"


async def test_same_key_other_body_is_422(api: ApiRig) -> None:
    token, key = await signup_token(api), uuid.uuid4()
    assert (await signup(api, signup_body(token), key)).status_code == 201
    resp = await signup(api, signup_body(token, "Other_1"), key)
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION"
    resp = await signup(api, signup_body(token, locale="en"), key)
    assert resp.status_code == 422


async def test_other_key_on_used_token_is_400(api: ApiRig) -> None:
    token = await signup_token(api)
    assert (await signup(api, signup_body(token))).status_code == 201
    resp = await signup(api, signup_body(token))
    assert resp.status_code == 400 and resp.json()["code"] == "SIGNUP_TOKEN_INVALID"


async def test_failed_signup_key_retried_with_another_handle(api: ApiRig) -> None:
    """Only successes keep replay state: the same key with a new body is evaluated afresh after a 409."""
    await account_with_handle(api.engine, "Selam_42")
    token, key = await signup_token(api), uuid.uuid4()
    assert (await signup(api, signup_body(token, "Selam_42"), key)).status_code == 409
    resp = await signup(api, signup_body(token, "Selam_77"), key)
    assert resp.status_code == 201, resp.text


# ---------------------------------------------------------------- the sweep
async def test_used_token_kept_until_replay_window_ends(api: ApiRig) -> None:
    token, key = await signup_token(api), uuid.uuid4()
    assert (await signup(api, signup_body(token), key)).status_code == 201
    await _shift_token(api, token, "past_expiry")
    await purge_expired_logins(api.engine)
    assert await _token_row(api, token) is not None  # its replay window is still open
    assert (await signup(api, signup_body(token), key)).status_code == 201  # and the replay still mints
    await _shift_token(api, token, "replay_over")
    swept = await purge_expired_logins(api.engine)
    assert swept.signup_tokens == 1 and await _token_row(api, token) is None

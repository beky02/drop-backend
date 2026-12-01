"""B16: the phone login, `POST /auth/otp/request` and `POST /auth/otp/verify` (plan §2 criteria 2a–2f, spec
1–2, 6, 8; ADR-018 Decisions 1, 3, 5).

The code is read from the rig's in-memory SMS port, as a phone would. Deadlines are moved in the database
(no sleep, no wall-clock timing: B13a). The client network comes from `X-Forwarded-For` (the rig's proxy is
trusted).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.auth.hashing import AuthHasher
from app.shared.ids import uuid7
from tests._api import E164, MSISDN, ApiRig, start_api, stop_api
from tests._db import DbUrls
from tests._keys import KeySet

pytestmark = pytest.mark.slow

OTHER = "+251912000777"
Rig = Callable[..., Any]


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


def _net(n: int) -> dict[str, str]:
    return {"X-Forwarded-For": f"196.188.{n // 256}.{n % 256}"}


async def _request(rig: ApiRig, phone: str = E164, headers: dict[str, str] | None = None) -> httpx.Response:
    body = {"phone": phone, "channel": "sms", "locale": "en"}
    return await rig.client.post("/v1/auth/otp/request", json=body, headers=headers or {})


async def _verify(
    rig: ApiRig, code: str, phone: str = E164, key: uuid.UUID | str | None = None, net: int | None = None
) -> httpx.Response:
    headers = {"Idempotency-Key": str(key or uuid.uuid4()), **(_net(net) if net is not None else {})}
    return await rig.client.post("/v1/auth/otp/verify", json={"phone": phone, "code": code}, headers=headers)


def _wrong(code: str) -> str:
    return f"{(int(code) + 1) % 1_000_000:06d}"


async def _phone_account(engine: AsyncEngine, msisdn: str = E164, status: str = "ACTIVE") -> uuid.UUID:
    """An account made by phone (no telebirr open id, no name), as B16c's sign-up will make them."""
    user_id = uuid7()
    async with engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO users (id, msisdn, handle, kyc_level, status) VALUES (:id, :m, :h, 0, :s)"),
            {"id": user_id, "m": msisdn, "h": f"P_{str(user_id)[-10:]}", "s": status},
        )
    return user_id


async def _row(rig: ApiRig, phone: str = E164) -> Any:
    phone_hash = AuthHasher(rig.settings.auth_hash_secret).phone(phone)
    async with rig.engine.connect() as conn:
        return (
            await conn.execute(text("SELECT * FROM otp_numbers WHERE phone_hash = :p"), {"p": phone_hash})
        ).first()


async def _shift(rig: ApiRig, column: str, seconds: int, phone: str = E164) -> None:
    """Move one of the number's stored times `seconds` into the past (fixed column names only)."""
    assert column in {"code_expires_at", "resend_at", "locked_until", "replay_until"}
    phone_hash = AuthHasher(rig.settings.auth_hash_secret).phone(phone)
    async with rig.engine.begin() as conn:
        await conn.execute(
            text(
                f"UPDATE otp_numbers SET {column} = {column} - make_interval(secs => :s) "
                "WHERE phone_hash = :p"
            ),
            {"s": seconds, "p": phone_hash},
        )


async def _age_sends(migrator: AsyncEngine, seconds: int) -> None:
    """As the migrator: the app role may insert and delete sends, never change one (migration 0014)."""
    async with migrator.begin() as conn:
        await conn.execute(
            text("UPDATE otp_sends SET sent_at = sent_at - make_interval(secs => :s)"), {"s": seconds}
        )


async def _code(rig: ApiRig, phone: str = E164, headers: dict[str, str] | None = None) -> str:
    resp = await _request(rig, phone, headers)
    assert resp.status_code == 202, resp.text
    return rig.sms.last_code(phone)


async def _refresh(rig: ApiRig, session: dict[str, Any]) -> int:
    resp = await rig.client.post("/v1/auth/refresh", json={"refreshToken": session["refreshToken"]})
    return resp.status_code


# ---------------------------------------------------------------- request
async def test_request_sends_one_sms_and_answers_202(api: ApiRig) -> None:
    resp = await _request(api)
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert set(body) == {"expiresAt", "resendAvailableAt", "channel"} and body["channel"] == "sms"
    assert body["resendAvailableAt"] < body["expiresAt"]
    (sms,) = api.sms.sent
    assert sms.msisdn == E164 and sms.locale == "en" and sms.purpose == "OTP_LOGIN"
    assert sms.text.endswith(f"\n\n@{api.settings.web_host} #{sms.code}") and len(sms.text) <= 70


@pytest.mark.parametrize("spelling", [E164, MSISDN, "0912345642", "912345642", " +251912345642 "])
async def test_phone_spellings_normalise(api: ApiRig, spelling: str) -> None:
    assert (await _request(api, spelling)).status_code == 202
    assert api.sms.sent[-1].msisdn == E164


@pytest.mark.parametrize(
    "bad", ["+251812345642", "+25191234564", "0012345678", "+254712345678", "09123456ab"]
)
async def test_bad_phone_is_phone_invalid(api: ApiRig, bad: str) -> None:
    resp = await _request(api, bad)
    assert resp.status_code == 422
    assert resp.json()["code"] == "VALIDATION" and resp.json()["reason"] == "PHONE_INVALID"
    assert bad.strip() not in resp.text
    assert api.sms.sent == []


async def test_voice_is_unavailable(api: ApiRig) -> None:
    resp = await api.otp_request(channel="voice")
    assert resp.status_code == 409 and resp.json()["code"] == "CHANNEL_UNAVAILABLE"
    assert api.sms.sent == []


async def test_request_same_answer_for_account_none_suspended(api: ApiRig) -> None:
    """No account enumeration: the same 202 and one SMS for a new number, an account, a suspended account."""
    await _phone_account(api.engine, "+251912000001")
    await _phone_account(api.engine, "+251912000002", status="SUSPENDED")
    shapes = []
    for phone in ("+251912000000", "+251912000001", "+251912000002"):
        resp = await _request(api, phone)
        assert resp.status_code == 202, resp.text
        shapes.append(sorted(resp.json()))
    assert shapes[0] == shapes[1] == shapes[2]
    assert [m.msisdn for m in api.sms.sent] == ["+251912000000", "+251912000001", "+251912000002"]


async def test_repeat_inside_resend_sends_nothing(api: ApiRig) -> None:
    first = await _request(api)
    again = await _request(api)
    assert again.status_code == 202 and again.json() == first.json()
    assert len(api.sms.sent) == 1
    async with api.engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM otp_sends"))).scalar_one() == 1  # not counted


async def test_new_code_voids_the_last(api: ApiRig) -> None:
    first = await _code(api)
    await _shift(api, "resend_at", 61)
    second = await _code(api)
    assert len(api.sms.sent) == 2
    if first != second:
        assert (await _verify(api, first)).json()["code"] == "INVALID_CODE"
    assert (await _verify(api, second)).json()["result"] == "PROFILE_REQUIRED"


async def test_flag_off_routes_404(make_rig: Rig) -> None:
    async with make_rig(otp_login_enabled=False) as rig:
        assert (await _request(rig)).status_code == 404
        assert (await _verify(rig, "123456")).status_code == 404
        assert rig.sms.sent == []


async def test_sms_failure_answers_503_and_frees_resend(api: ApiRig) -> None:
    """Surely not sent (security review MINOR 2): the code is void, the send uncounted, a new one at once."""
    api.sms.fail_next = 1
    resp = await _request(api)
    assert resp.status_code == 503 and resp.headers["retry-after"] == "1"
    assert resp.json()["code"] == "INTERNAL"
    async with api.engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM otp_sends"))).scalar_one() == 0  # uncounted
    assert (await _row(api)).code_hash is None  # nothing undeliverable stays live to guess
    assert (await _request(api)).status_code == 202  # at once: the resend wait was lifted
    assert len(api.sms.sent) == 1


async def test_a_spent_sms_budget_answers_its_wait(api: ApiRig) -> None:
    """B16b (security-privacy m2): the hourly budget's 503 says when to ask again; the code is void, as for
    any surely-unsent SMS."""
    api.sms.fail_next, api.sms.retry_after_s = 1, 1234
    resp = await _request(api)
    assert resp.status_code == 503 and resp.headers["retry-after"] == "1234"
    assert (await _row(api)).code_hash is None


async def test_sms_maybe_sent_keeps_the_code_and_the_count(api: ApiRig) -> None:
    """A timeout after the request went out: the code may arrive, so it stays live and counted."""
    api.sms.fail_next, api.sms.maybe_sent = 1, True
    assert (await _request(api)).status_code == 503
    async with api.engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM otp_sends"))).scalar_one() == 1
    assert (await _verify(api, api.sms.last_code(E164))).json()["result"] == "PROFILE_REQUIRED"


async def test_code_and_tokens_stored_hashed(api: ApiRig) -> None:
    code = await _code(api)
    body = (await _verify(api, code)).json()
    rows: list[str] = []
    async with api.engine.connect() as conn:
        for table in ("otp_numbers", "otp_sends", "signup_tokens"):
            rows += [str(r) for r in (await conn.execute(text(f"SELECT * FROM {table}"))).all()]
    dump = " ".join(rows)
    assert code not in dump and body["signupToken"] not in dump
    assert dump.count(E164) == 1  # only the sign-up token's row keeps the number (it makes the account)


# ---------------------------------------------------------------- verify
async def test_right_code_for_a_new_number_gives_a_signup_token(api: ApiRig) -> None:
    resp = await _verify(api, await _code(api))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["result"] == "PROFILE_REQUIRED" and set(body) == {"result", "signupToken", "signupExpiresAt"}
    async with api.engine.connect() as conn:
        row = (
            await conn.execute(text("SELECT msisdn, expires_at - created_at AS ttl FROM signup_tokens"))
        ).one()
    assert row.msisdn == E164 and row.ttl.total_seconds() == 15 * 60


async def test_right_code_for_an_account_signs_in(api: ApiRig) -> None:
    user_id = await _phone_account(api.engine)
    resp = await _verify(api, await _code(api))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["result"] == "SIGNED_IN" and set(body["session"]) == {
        "accessToken",
        "refreshToken",
        "expiresIn",
        "consentRequired",
    }
    me = await api.me(body["session"])
    assert me["userId"] == str(user_id) and me["consentRequired"] is True
    assert await _refresh(api, body["session"]) == 200


async def test_code_signs_in_to_the_telebirr_made_account(api: ApiRig) -> None:
    """ADR-018 D1 reading (the owner, 26 Nov 2026): the account is the number, however it was made."""
    session = await api.login()  # the telebirr mock makes the account for MSISDN
    telebirr_user = (await api.me(session))["userId"]
    resp = await _verify(api, await _code(api))
    assert resp.json()["result"] == "SIGNED_IN"
    assert (await api.me(resp.json()["session"]))["userId"] == telebirr_user


async def test_right_code_for_suspended_account_is_403_without_session(api: ApiRig) -> None:
    await _phone_account(api.engine, status="SUSPENDED")
    code = await _code(api)
    resp = await _verify(api, code)
    assert resp.status_code == 403 and resp.json()["code"] == "FORBIDDEN"
    assert "session" not in resp.text and "signupToken" not in resp.text
    async with api.engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM auth_sessions"))).scalar_one() == 0
    assert (await _verify(api, code)).json()["code"] == "CODE_EXPIRED"  # the code was used up


async def test_wrong_code_counts_down_tries(api: ApiRig) -> None:
    code = await _code(api)
    first = await _verify(api, _wrong(code))
    assert (
        first.status_code == 400 and first.json()["code"] == "INVALID_CODE" and first.json()["triesLeft"] == 2
    )
    second = await _verify(api, _wrong(code))
    assert second.json()["triesLeft"] == 1
    assert (await _verify(api, code)).json()["result"] == "PROFILE_REQUIRED"  # a right code resets the count
    assert (await _row(api)).wrong_tries == 0


async def test_third_wrong_try_locks_the_number(api: ApiRig) -> None:
    code = await _code(api)
    for _ in range(2):
        assert (await _verify(api, _wrong(code))).status_code == 400
    third = await _verify(api, _wrong(code))
    assert third.status_code == 429 and third.json()["code"] == "OTP_LOCKED"
    assert third.json()["lockedUntil"].endswith("Z") and int(third.headers["retry-after"]) > 500
    row = await _row(api)
    assert row.code_hash is None and row.locked_until is not None  # the code is voided by the lock


async def test_locked_number_refuses_request_and_verify(api: ApiRig) -> None:
    code = await _code(api)
    for _ in range(3):
        await _verify(api, _wrong(code))
    sent = len(api.sms.sent)
    request = await _request(api)
    assert (
        request.status_code == 429
        and request.json()["code"] == "OTP_LOCKED"
        and "lockedUntil" in request.json()
    )
    assert (await _verify(api, code)).json()["code"] == "OTP_LOCKED"
    assert len(api.sms.sent) == sent


async def test_lock_ends_after_lockout(api: ApiRig) -> None:
    code = await _code(api)
    for _ in range(3):
        await _verify(api, _wrong(code))
    await _shift(api, "locked_until", api.settings.otp_lockout_s)
    assert (await _verify(api, await _code(api))).json()["result"] == "PROFILE_REQUIRED"


async def test_tries_carry_across_new_codes(api: ApiRig) -> None:
    code = await _code(api)
    for _ in range(2):
        await _verify(api, _wrong(code))
    await _shift(api, "resend_at", 61)
    fresh = await _code(api)
    assert (await _verify(api, _wrong(fresh))).json()["code"] == "OTP_LOCKED"  # the 3rd in a row


async def test_expired_code(api: ApiRig) -> None:
    code = await _code(api)
    await _shift(api, "code_expires_at", api.settings.otp_code_ttl_s)
    resp = await _verify(api, code)
    assert resp.status_code == 400 and resp.json()["code"] == "CODE_EXPIRED"
    assert (await _row(api)).wrong_tries == 0  # no live code: nothing to count


async def test_no_code_asked(api: ApiRig) -> None:
    assert (await _verify(api, "123456")).json()["code"] == "CODE_EXPIRED"


async def test_used_code_with_another_key_is_expired(api: ApiRig) -> None:
    code = await _code(api)
    assert (await _verify(api, code)).status_code == 200
    again = await _verify(api, code)  # another key
    assert again.status_code == 400 and again.json()["code"] == "CODE_EXPIRED"


@pytest.mark.parametrize(
    "key",
    [
        "0190c5a0-0000-7000-8000-00000000000a",  # v7
        "00000000-0000-0000-0000-000000000000",  # nil
        "6ba7b810-9dad-11d1-80b4-00c04fd430c8",  # v1
    ],
)
async def test_non_v4_key_refused(api: ApiRig, key: str) -> None:
    code = await _code(api)
    resp = await _verify(api, code, key=key)
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION"
    assert (await _verify(api, code)).status_code == 200  # nothing was used


async def test_missing_key_refused(api: ApiRig) -> None:
    resp = await api.client.post("/v1/auth/otp/verify", json={"phone": E164, "code": "123456"})
    assert resp.status_code == 422


# ---------------------------------------------------------------- the replay (ADR-018 D5)
async def test_replay_signed_in_mints_and_revokes_first(api: ApiRig) -> None:
    await _phone_account(api.engine)
    code, key = await _code(api), uuid.uuid4()
    first = (await _verify(api, code, key=key)).json()["session"]
    replay = await _verify(api, code, key=key)
    assert replay.status_code == 200 and replay.json()["result"] == "SIGNED_IN"
    second = replay.json()["session"]
    assert second["refreshToken"] != first["refreshToken"]
    assert await _refresh(api, first) == 401  # the first family is revoked (REPLAYED)
    assert await _refresh(api, second) == 200
    async with api.engine.connect() as conn:
        reasons = (await conn.execute(text("SELECT revoke_reason FROM auth_sessions ORDER BY id"))).scalars()
        assert list(reasons) == ["REPLAYED", None]
    async with api.engine.connect() as conn:  # a stolen replay shows up in the audit log
        audited = (
            await conn.execute(
                text("SELECT count(*) FROM audit_log WHERE action = 'auth.otp_replay_revoked'")
            )
        ).scalar_one()
    assert audited == 1
    third = (await _verify(api, code, key=key)).json()["session"]  # again inside the window: revokes the 2nd
    assert await _refresh(api, third) == 200
    resp = await api.client.get("/v1/me", headers=api.bearer(second))
    assert resp.status_code == 401


async def test_replay_profile_required_reissues_token_and_voids_first(api: ApiRig) -> None:
    code, key = await _code(api), uuid.uuid4()
    first = (await _verify(api, code, key=key)).json()
    replay = (await _verify(api, code, key=key)).json()
    assert replay["result"] == "PROFILE_REQUIRED" and replay["signupToken"] != first["signupToken"]
    async with api.engine.connect() as conn:
        rows = (await conn.execute(text("SELECT voided_at, msisdn FROM signup_tokens ORDER BY id"))).all()
    assert [(r.voided_at is not None, r.msisdn) for r in rows] == [(True, None), (False, E164)]  # MINOR 4


async def test_replay_after_window_is_expired(api: ApiRig) -> None:
    await _phone_account(api.engine)
    code, key = await _code(api), uuid.uuid4()
    assert (await _verify(api, code, key=key)).status_code == 200
    await _shift(api, "replay_until", 121)
    resp = await _verify(api, code, key=key)
    assert resp.status_code == 400 and resp.json()["code"] == "CODE_EXPIRED"


async def test_replay_after_logout_is_expired(api: ApiRig) -> None:
    await _phone_account(api.engine)
    code, key = await _code(api), uuid.uuid4()
    session = (await _verify(api, code, key=key)).json()["session"]
    assert (
        await api.client.post("/v1/auth/logout", json={"refreshToken": session["refreshToken"]})
    ).status_code == 204
    assert (await _verify(api, code, key=key)).json()["code"] == "CODE_EXPIRED"  # the family isn't live


async def test_replay_after_suspension_is_expired(api: ApiRig) -> None:
    user_id = await _phone_account(api.engine)
    code, key = await _code(api), uuid.uuid4()
    assert (await _verify(api, code, key=key)).status_code == 200
    async with api.engine.begin() as conn:
        await conn.execute(text("UPDATE users SET status = 'SUSPENDED' WHERE id = :id"), {"id": user_id})
    assert (await _verify(api, code, key=key)).json()["code"] == "CODE_EXPIRED"


async def test_replay_with_other_code_is_422_and_counts(api: ApiRig) -> None:
    """BACKLOG §4 B16: the replay is no way around the 3-try lock."""
    await _phone_account(api.engine)
    code, key = await _code(api), uuid.uuid4()
    assert (await _verify(api, code, key=key)).status_code == 200
    for _ in range(2):
        resp = await _verify(api, _wrong(code), key=key)
        assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION"
    assert (await _verify(api, _wrong(code), key=key)).json()["code"] == "OTP_LOCKED"


async def test_same_key_in_flight_answers_503(api: ApiRig) -> None:
    """While another check of the number holds its row, a verify answers 503 at once (FOR UPDATE NOWAIT); its
    retry with the same key is a fresh evaluation (nothing was stored)."""
    code, key = await _code(api), uuid.uuid4()
    phone_hash = AuthHasher(api.settings.auth_hash_secret).phone(E164)
    async with api.engine.connect() as holder:
        await holder.execute(
            text("SELECT 1 FROM otp_numbers WHERE phone_hash = :p FOR UPDATE"), {"p": phone_hash}
        )
        resp = await _verify(api, code, key=key)
        await holder.rollback()
    assert resp.status_code == 503 and resp.headers["retry-after"] == "1"
    assert (await _verify(api, code, key=key)).status_code == 200  # nothing was used


async def test_signup_token_stored_hashed_bound_to_number(api: ApiRig) -> None:
    token = (await _verify(api, await _code(api))).json()["signupToken"]
    h = AuthHasher(api.settings.auth_hash_secret)
    async with api.engine.connect() as conn:
        row = (await conn.execute(text("SELECT token_hash, phone_hash FROM signup_tokens"))).one()
    assert bytes(row.token_hash) == h.signup_token(token) and bytes(row.phone_hash) == h.phone(E164)


# ---------------------------------------------------------------- caps (plan §3.3)
async def _spend(rig: ApiRig, n: int, net: int, phone: str = E164) -> None:
    for _ in range(n):
        resp = await _request(rig, phone, _net(net))
        assert resp.status_code == 202, resp.text
        await _shift(rig, "resend_at", 61, phone)


async def test_five_codes_an_hour_per_number_and_network(api: ApiRig, migrator_engine: AsyncEngine) -> None:
    await _spend(api, 5, net=1)
    capped = await _request(api, headers=_net(1))
    assert capped.status_code == 429 and capped.json()["code"] == "RATE_LIMITED"
    assert 1 <= int(capped.headers["retry-after"]) <= 3600
    await _age_sends(migrator_engine, 3600)
    assert (await _request(api, headers=_net(1))).status_code == 202


async def test_ten_codes_a_day_per_number_and_network(api: ApiRig, migrator_engine: AsyncEngine) -> None:
    await _spend(api, 5, net=1)
    await _age_sends(migrator_engine, 3600)
    await _spend(api, 5, net=1)
    await _age_sends(migrator_engine, 3600)
    capped = await _request(api, headers=_net(1))
    assert capped.status_code == 429 and int(capped.headers["retry-after"]) > 3600


async def test_other_network_still_gets_a_code(api: ApiRig) -> None:
    """A stranger on another network can't spend the owner's codes."""
    await _spend(api, 5, net=1)
    assert (await _request(api, headers=_net(1))).status_code == 429
    assert (await _request(api, headers=_net(2))).status_code == 202


async def test_per_number_ceiling(make_rig: Rig) -> None:
    """The ceiling holds a network that already had a code this hour; one that had none still gets one (the
    floor: security review MAJOR 1)."""
    caps = {"otp_cap_per_network_hour": 2, "otp_cap_per_network_day": 2, "otp_cap_per_number_day": 3}
    async with make_rig(**caps) as rig:
        await _spend(rig, 2, net=1)
        await _spend(rig, 1, net=2)  # the number's 3 are spent
        capped = await _request(rig, headers=_net(2))  # network 2 had one this hour: the ceiling holds it
        assert capped.status_code == 429 and capped.json()["code"] == "RATE_LIMITED"
        assert (await _request(rig, headers=_net(3))).status_code == 202  # a fresh network: the floor
        assert (await _request(rig, OTHER, _net(2))).status_code == 202  # another number is its own


async def test_a_stranger_filling_the_ceiling_keeps_the_owner_out_an_hour_at_most(
    make_rig: Rig, migrator_engine: AsyncEngine
) -> None:
    caps = {"otp_cap_per_network_hour": 4, "otp_cap_per_network_day": 4, "otp_cap_per_number_day": 4}
    async with make_rig(**caps) as rig:
        await _spend(rig, 1, net=9)  # the owner's own code, then a stranger fills the rest of the 4
        await _spend(rig, 3, net=1)
        held = await _request(rig, headers=_net(9))
        assert held.status_code == 429 and int(held.headers["retry-after"]) <= 3600
        assert (await _request(rig, headers=_net(1))).status_code == 429  # the stranger's own network too
        owner = AuthHasher(rig.settings.auth_hash_secret).network("196.188.0.9")
        async with migrator_engine.begin() as conn:  # the owner's hour passes; the 4 stay inside the day
            await conn.execute(
                text("UPDATE otp_sends SET sent_at = sent_at - interval '61 minutes' WHERE net_hash = :n"),
                {"n": owner},
            )
        assert (await _request(rig, headers=_net(9))).status_code == 202  # the floor


async def test_request_per_ip_limit(make_rig: Rig) -> None:
    async with make_rig(rate_limit_otp_request_ip_count=2) as rig:
        for n in range(2):
            assert (await _request(rig, f"+25191200{n:04d}")).status_code == 202
        limited = await _request(rig, "+251912009999")
        assert limited.status_code == 429 and limited.json()["code"] == "RATE_LIMITED"
        assert (await _request(rig, "+251912009999", _net(9))).status_code == 202


async def test_verify_per_number_and_network_counts_every_answer(make_rig: Rig) -> None:
    """Security review MAJOR 1(b): polling one number from one network with codes (CODE_EXPIRED included) is
    capped there, so a stranger can't wait for the owner's next code and lock it; another network isn't."""
    async with make_rig(rate_limit_otp_verify_number_net_count=2) as rig:
        for _ in range(2):
            assert (await _verify(rig, "123456", net=1)).json()["code"] == "CODE_EXPIRED"
        limited = await _verify(rig, "123456", net=1)
        assert limited.status_code == 429 and limited.json()["code"] == "RATE_LIMITED"
        code = await _code(rig)
        assert (await _verify(rig, code, net=2)).json()["result"] == "PROFILE_REQUIRED"
        assert (await _verify(rig, "123456", OTHER, net=1)).json()["code"] == "CODE_EXPIRED"  # another number


async def test_verify_per_ip_limit(make_rig: Rig) -> None:
    async with make_rig(rate_limit_otp_verify_ip_count=2) as rig:
        code = await _code(rig)
        for _ in range(2):
            assert (await _verify(rig, _wrong(code))).status_code == 400
        limited = await _verify(rig, code)
        assert limited.status_code == 429 and limited.json()["code"] == "RATE_LIMITED"
        assert (await _verify(rig, code, net=7)).status_code == 200  # the 429 used nothing


# ---------------------------------------------------------------- ADR-018 Decision 1
async def test_telebirr_login_never_reaches_a_phone_account(api: ApiRig) -> None:
    """The mock's `test-<msisdn>` for a number an account made by phone holds: 403, nothing written."""
    user_id = await _phone_account(api.engine)
    resp = await api.client.post("/v1/auth/telebirr", json={"authCode": f"test-{MSISDN}"})
    assert resp.status_code == 403 and resp.json()["code"] == "FORBIDDEN"
    async with api.engine.connect() as conn:
        rows = (await conn.execute(text("SELECT id, telebirr_open_id, display_name FROM users"))).all()
        sessions = (await conn.execute(text("SELECT count(*) FROM auth_sessions"))).scalar_one()
    assert [(r.id, r.telebirr_open_id, r.display_name) for r in rows] == [(user_id, None, None)]
    assert sessions == 0


async def test_telebirr_login_never_takes_a_phone_accounts_number(api: ApiRig) -> None:
    """A telebirr account whose telebirr number became one an account made by phone holds: 403, nothing
    changes (the mock gives one open id per number, so this calls the users service with a real-shaped
    identity)."""
    from datetime import date

    from app.modules.users.interface import upsert_from_telebirr
    from app.shared.db import db_now_ms, tx
    from app.shared.errors import ProblemError
    from app.shared.ports import TelebirrIdentity

    phone_user = await _phone_account(api.engine, OTHER)
    identity = TelebirrIdentity(
        open_id="real-open-id-1", msisdn=E164, name="Abebe Kebede", kyc_level=2, dob=date(1990, 1, 1)
    )
    async with tx(api.engine) as conn:
        made = await upsert_from_telebirr(conn, identity, await db_now_ms(conn))
    moved = TelebirrIdentity(
        open_id="real-open-id-1", msisdn=OTHER, name="Abebe Kebede", kyc_level=2, dob=date(1990, 1, 1)
    )
    with pytest.raises(ProblemError) as caught:
        async with tx(api.engine) as conn:
            await upsert_from_telebirr(conn, moved, await db_now_ms(conn))
    assert caught.value.status == 403 and caught.value.code.value == "FORBIDDEN"
    async with api.engine.connect() as conn:
        rows: dict[Any, Any] = {
            r.id: r.msisdn for r in await conn.execute(text("SELECT id, msisdn FROM users"))
        }
    assert rows == {made.id: E164, phone_user: OTHER}  # neither number moved


# ---------------------------------------------------------------- B28: a staging's team numbers
async def test_a_number_off_the_team_list_gets_the_same_answer_and_nothing_else(make_rig: Rig) -> None:
    """B28 (security-privacy MAJOR 2): with `OTP_ALLOWED_NUMBERS` set, a code request for any other number
    answers as the contract says ("the same answer either way"), sends no SMS and stores nothing, so a hosted
    staging outside Ethiopia holds team numbers only and spends no SMS on strangers."""
    async with make_rig(otp_allowed_numbers=f"0911000001, {MSISDN}") as rig:
        listed, other = await _request(rig), await _request(rig, OTHER)
        assert listed.status_code == other.status_code == 202, other.text
        assert set(other.json()) == set(listed.json()) == {"expiresAt", "resendAvailableAt", "channel"}
        assert [sms.msisdn for sms in rig.sms.sent] == [E164]
        assert await _row(rig) is not None
        assert await _row(rig, OTHER) is None
        phone_hash = AuthHasher(rig.settings.auth_hash_secret).phone(OTHER)
        async with rig.engine.connect() as conn:
            sends = await conn.execute(
                text("SELECT count(*) FROM otp_sends WHERE phone_hash = :p"), {"p": phone_hash}
            )
            assert sends.scalar_one() == 0
        assert (await _verify(rig, "123456", OTHER)).status_code == 400  # no code was ever made for it

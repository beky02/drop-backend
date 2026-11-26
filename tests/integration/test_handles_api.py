"""B16c: `GET /handles/check` and `GET /handles/suggest` (plan §2 criterion 5; contract 0.13.4).

A `Signup-Token` header (a live, unused sign-up token) or a session; 401 without either. Per client IP, then
per token or user. The O13 rule first, then TAKEN (another account, any case; your own handle spelled
exactly). Nothing is held, and checking doesn't use the token up.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.handles import SUGGESTION_WORDS, handle_reason
from app.modules.auth.hashing import AuthHasher
from app.modules.users.interface import suggest_handles
from tests._api import ApiRig, start_api, stop_api
from tests._db import DbUrls
from tests._keys import KeySet
from tests._signup import account_with_handle, signup, signup_body, signup_token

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


async def _check(rig: ApiRig, handle: str, **headers: str) -> Any:
    return await rig.client.get("/v1/handles/check", params={"handle": handle}, headers=headers)


async def _signed_up(rig: ApiRig, handle: str = "Selam_42") -> dict[str, Any]:
    resp = await signup(rig, signup_body(await signup_token(rig), handle))
    assert resp.status_code == 201, resp.text
    session: dict[str, Any] = resp.json()
    return session


# ---------------------------------------------------------------- check
async def test_check_with_signup_token(api: ApiRig) -> None:
    token = await signup_token(api)
    resp = await _check(api, "Selam_42", **{"Signup-Token": token})
    assert resp.status_code == 200 and resp.json() == {"available": True, "reason": None}
    assert resp.headers["cache-control"] == "no-store"


async def test_check_with_session(api: ApiRig) -> None:
    session = await _signed_up(api, "Selam_42")
    resp = await _check(api, "Abebe_7", **api.bearer(session))
    assert resp.json() == {"available": True, "reason": None}


@pytest.mark.parametrize(
    ("handle", "reason"),
    [
        ("ab", "TOO_SHORT"),
        ("A" * 17, "TOO_LONG"),
        ("_abc", "BAD_CHARACTERS"),
        ("ab cd", "BAD_CHARACTERS"),
        ("Selamሰላም", "MIXED_SCRIPTS"),
        ("Selam1234567", "NOT_ALLOWED"),
    ],
)
async def test_check_reasons(api: ApiRig, handle: str, reason: str) -> None:
    token = await signup_token(api)
    resp = await _check(api, handle, **{"Signup-Token": token})
    assert resp.json() == {"available": False, "reason": reason}


@pytest.mark.parametrize("asked", ["selam_42", "SELAM_42", "Selam_42"])
async def test_check_taken_any_case(api: ApiRig, asked: str) -> None:
    await account_with_handle(api.engine, "Selam_42")
    token = await signup_token(api)
    resp = await _check(api, asked, **{"Signup-Token": token})
    assert resp.json() == {"available": False, "reason": "TAKEN"}


async def test_check_own_handle(api: ApiRig) -> None:
    """Your own handle spelled exactly is TAKEN; a change of case of it is free (only you hold it)."""
    session = await _signed_up(api, "Selam_42")
    assert (await _check(api, "Selam_42", **api.bearer(session))).json()["reason"] == "TAKEN"
    assert (await _check(api, "selam_42", **api.bearer(session))).json() == {
        "available": True,
        "reason": None,
    }


async def test_check_rule_before_taken(api: ApiRig) -> None:
    """An existing handle that breaks O13 (a telebirr-era one) answers the rule's reason, not TAKEN."""
    await account_with_handle(api.engine, "Player_123456")
    token = await signup_token(api)
    assert (await _check(api, "Player_123456", **{"Signup-Token": token})).json()["reason"] == "NOT_ALLOWED"


async def test_check_without_either_is_401(api: ApiRig) -> None:
    resp = await _check(api, "Selam_42")
    assert resp.status_code == 401 and resp.json()["code"] == "UNAUTHENTICATED"


async def test_check_with_a_bad_session_is_401_whatever_the_token(api: ApiRig) -> None:
    token = await signup_token(api)
    resp = await _check(api, "Selam_42", **{"Signup-Token": token, "Authorization": "Bearer nope"})
    assert resp.status_code == 401


@pytest.mark.parametrize("state", ["used", "expired", "voided", "unknown", "too long"])
async def test_check_with_used_or_expired_token_is_401(api: ApiRig, state: str) -> None:
    token = await signup_token(api)
    if state == "used":
        assert (await signup(api, signup_body(token))).status_code == 201
    elif state in ("expired", "voided"):
        column = "expires_at" if state == "expired" else "voided_at"
        token_hash = AuthHasher(api.settings.auth_hash_secret).signup_token(token)
        sql = (
            "UPDATE signup_tokens SET created_at = created_at - interval '20 minutes', "
            "expires_at = expires_at - interval '20 minutes' WHERE token_hash = :h"
            if column == "expires_at"
            else "UPDATE signup_tokens SET voided_at = clock_timestamp(), msisdn = NULL WHERE token_hash = :h"
        )
        async with api.engine.begin() as conn:
            await conn.execute(text(sql), {"h": token_hash})
    elif state == "unknown":
        token = "y" * 43
    else:
        token = "z" * 513
    resp = await _check(api, "Selam_42", **{"Signup-Token": token})
    assert resp.status_code == 401 and token not in resp.text


async def test_check_token_in_query_is_401(api: ApiRig) -> None:
    token = await signup_token(api)
    resp = await api.client.get("/v1/handles/check", params={"handle": "Selam_42", "signupToken": token})
    assert resp.status_code == 401


async def test_check_does_not_use_up_the_token(api: ApiRig) -> None:
    token = await signup_token(api)
    for _ in range(3):
        assert (await _check(api, "Selam_42", **{"Signup-Token": token})).status_code == 200
    assert (await signup(api, signup_body(token))).status_code == 201


@pytest.mark.parametrize("handle", ["", "A" * 65])
async def test_check_handle_out_of_bounds_is_422(api: ApiRig, handle: str) -> None:
    resp = await _check(api, handle, **{"Signup-Token": await signup_token(api)})
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION"


async def test_check_rate_limited_per_token(make_rig: Callable[..., Any]) -> None:
    async with make_rig(rate_limit_handles_count=2) as rig:
        first, second = await signup_token(rig), await signup_token(rig, "+251912000902")
        codes = [(await _check(rig, "Selam_42", **{"Signup-Token": first})).status_code for _ in range(3)]
        other = await _check(rig, "Selam_42", **{"Signup-Token": second})
    assert codes == [200, 200, 429] and other.status_code == 200


async def test_check_rate_limited_per_user(make_rig: Callable[..., Any]) -> None:
    async with make_rig(rate_limit_handles_count=2) as rig:
        session = await _signed_up(rig)
        codes = [(await _check(rig, "Abebe_1", **rig.bearer(session))).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


async def test_check_rate_limited_per_ip(make_rig: Callable[..., Any]) -> None:
    async with make_rig(rate_limit_handles_ip_count=2) as rig:
        codes = [(await _check(rig, "Selam_42")).status_code for _ in range(3)]
    assert codes == [401, 401, 429]  # unknown callers count against the client's address first


# ---------------------------------------------------------------- suggest
async def test_suggest_three_free_valid(api: ApiRig) -> None:
    resp = await api.client.get("/v1/handles/suggest", headers={"Signup-Token": await signup_token(api)})
    assert resp.status_code == 200, resp.text
    handles = resp.json()["handles"]
    assert len(handles) == 3 and len({h.lower() for h in handles}) == 3
    for handle in handles:
        assert handle_reason(handle) is None
        assert handle.split("_")[0] in SUGGESTION_WORDS


async def test_suggest_with_session(api: ApiRig) -> None:
    session = await _signed_up(api)
    resp = await api.client.get("/v1/handles/suggest", headers=api.bearer(session))
    assert resp.status_code == 200 and len(resp.json()["handles"]) == 3


async def test_suggest_without_auth_is_401(api: ApiRig) -> None:
    resp = await api.client.get("/v1/handles/suggest")
    assert resp.status_code == 401


def _draws(values: list[int]) -> Callable[[int], int]:
    it: Iterator[int] = iter(values)

    def randbelow(n: int) -> int:
        value = next(it, 0)
        assert 0 <= value < n
        return value

    return randbelow


async def test_suggest_skips_taken(api: ApiRig) -> None:
    """Draws repeat `Lion_10` (word 0, the range's first number): it is taken, so the three are other ones."""
    await account_with_handle(api.engine, "lion_10")
    draws = [0, 0] * 3 + [1, 0, 2, 0, 3, 0, 4, 0, 5, 0]  # Lion_10 three times, then Falcon_10, Eagle_10, …
    async with api.engine.connect() as conn:
        picked = await suggest_handles(conn, randbelow=_draws(draws))
    assert picked == ["Falcon_10", "Eagle_10", "Gelada_10"]

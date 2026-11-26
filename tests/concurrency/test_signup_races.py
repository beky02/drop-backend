"""B16c (plan §2 criterion 4): sign-up's races, forced where the order matters.

- Two sign-ups with one token make one account: the second, while the first holds the token's row, answers
  503 (`FOR UPDATE NOWAIT`, pinned in tests/unit/auth/test_signup_repo.py), and after the first commits it is
  a 400 (another key), never a second account.
- Two sign-ups for one handle, in any case, from two numbers: one 201 and one 409, and the loser's token stays
  usable (its transaction rolled back).
- Two live tokens for one number (two verifies minutes apart): the second sign-up waits on the first account's
  uncommitted number in `users_msisdn_uq` and answers 400, never 500 (and 201 if the first rolls back).
- A replay waiting on its first session: a logout committed meanwhile gives 400; a holder that only rolls back
  lets it mint and revoke the first family.
- The sweep against a token used at its expiry: the sweep's DELETE waits on the sign-up, then re-checks the
  row (its replay window now open) and keeps it; if the sign-up rolls back, the expired token goes.

A holder connection takes the row a request needs; the request is seen waiting in `pg_locks` (or failing at
once for NOWAIT); then the holder acts and lets go.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.modules.auth.hashing import AuthHasher
from app.modules.auth.interface import purge_expired_logins
from tests._api import ApiRig
from tests._signup import NEW, signup, signup_body, signup_token

pytestmark = pytest.mark.slow

OTHER_NEW = "+251912000902"


async def _waiters(engine: AsyncEngine) -> int:
    async with engine.connect() as probe:
        return int(
            (
                await probe.execute(
                    text(
                        "SELECT count(*) FROM pg_locks WHERE NOT granted "
                        "AND locktype IN ('tuple', 'transactionid', 'relation')"
                    )
                )
            ).scalar_one()
        )


async def _until_waiting(engine: AsyncEngine) -> None:
    for _ in range(100):  # the request's lock wait is bounded on the server side (2 s lock_timeout)
        if await _waiters(engine) >= 1:
            return
        await asyncio.sleep(0.01)
    pytest.fail("the request never waited on the holder's lock")


async def _accounts(engine: AsyncEngine) -> int:
    async with engine.connect() as conn:
        return int((await conn.execute(text("SELECT count(*) FROM users"))).scalar_one())


async def test_two_signups_one_token_make_one_account(api: ApiRig) -> None:
    token = await signup_token(api)
    token_hash = AuthHasher(api.settings.auth_hash_secret).signup_token(token)
    async with api.engine.connect() as holder:  # as a first sign-up still running
        await holder.execute(
            text("SELECT 1 FROM signup_tokens WHERE token_hash = :h FOR UPDATE"), {"h": token_hash}
        )
        second = await signup(api, signup_body(token))
        await holder.rollback()
    assert second.status_code == 503 and "retry-after" in second.headers  # at once: NOWAIT
    assert await _accounts(api.engine) == 0
    first, again = await asyncio.gather(
        signup(api, signup_body(token)), signup(api, signup_body(token, "Selam_43"))
    )
    codes = sorted([first.status_code, again.status_code])
    assert codes in ([201, 400], [201, 503]), (first.text, again.text)
    assert await _accounts(api.engine) == 1


async def test_same_key_signups_in_parallel_mint_at_most_one_family(api: ApiRig) -> None:
    """The same key twice at once: one makes the account, the other is a 503 (in flight) or the replay (which
    revokes the first family): never two accounts, never two live families."""
    token, key = await signup_token(api), uuid.uuid4()
    one, two = await asyncio.gather(
        signup(api, signup_body(token), key), signup(api, signup_body(token), key)
    )
    assert sorted([one.status_code, two.status_code]) in ([201, 201], [201, 503])
    assert await _accounts(api.engine) == 1
    async with api.engine.connect() as conn:
        live = (
            await conn.execute(text("SELECT count(*) FROM auth_sessions WHERE revoked_at IS NULL"))
        ).scalar_one()
    assert live == 1


@pytest.mark.parametrize(("mine", "theirs"), [("Selam_42", "Selam_42"), ("Selam_42", "SELAM_42")])
async def test_two_signups_one_handle_any_case(api: ApiRig, mine: str, theirs: str) -> None:
    first, second = await signup_token(api, NEW), await signup_token(api, OTHER_NEW)
    async with api.engine.connect() as holder:  # the first account inserted, not committed yet
        await holder.execute(
            text("INSERT INTO users (id, msisdn, handle, kyc_level) VALUES (:id, :m, :h, 0)"),
            {"id": uuid.uuid4(), "m": "+251912000999", "h": mine},
        )
        racing = asyncio.create_task(signup(api, signup_body(second, theirs)))
        await _until_waiting(api.engine)  # its insert waits on the unique index entry
        await holder.commit()
        lost = await racing
    assert lost.status_code == 409 and lost.json()["code"] == "HANDLE_TAKEN", lost.text
    won = await signup(api, signup_body(first, "Abebe_1"))
    assert won.status_code == 201
    retried = await signup(api, signup_body(second, "Abebe_2"))  # the loser's token is still usable
    assert retried.status_code == 201, retried.text


async def test_two_signups_one_handle_in_parallel(api: ApiRig) -> None:
    first, second = await signup_token(api, NEW), await signup_token(api, OTHER_NEW)
    one, two = await asyncio.gather(
        signup(api, signup_body(first, "Selam_42")), signup(api, signup_body(second, "selam_42"))
    )
    assert sorted([one.status_code, two.status_code]) == [201, 409]
    assert await _accounts(api.engine) == 1


async def _two_tokens(api: ApiRig) -> tuple[str, str]:
    """Two verifies of two codes minutes apart leave two live tokens for one number."""
    first = await signup_token(api, NEW)
    async with api.engine.begin() as conn:  # the resend wait is over
        await conn.execute(text("UPDATE otp_numbers SET resend_at = clock_timestamp()"))
    second = await signup_token(api, NEW)
    assert first != second
    return first, second


@pytest.mark.parametrize("holder_ends", ["commit", "rollback"])
async def test_two_tokens_one_number_one_account(api: ApiRig, holder_ends: str) -> None:
    """The first token's account is inserted, not committed (the holder); the second sign-up's insert waits
    on the number in `users_msisdn_uq`, then reads the committed account: 400, never 500. If the first rolls
    back, the second makes the account."""
    _first, second = await _two_tokens(api)
    async with api.engine.connect() as holder:
        await holder.execute(
            text("INSERT INTO users (id, msisdn, handle, kyc_level) VALUES (:id, :m, 'Selam_42', 0)"),
            {"id": uuid.uuid4(), "m": NEW},
        )
        racing = asyncio.create_task(signup(api, signup_body(second, "Abebe_1")))
        await _until_waiting(api.engine)
        await (holder.commit() if holder_ends == "commit" else holder.rollback())
        resp = await racing
    if holder_ends == "commit":
        assert resp.status_code == 400 and resp.json()["code"] == "SIGNUP_TOKEN_INVALID", resp.text
    else:
        assert resp.status_code == 201, resp.text
    assert await _accounts(api.engine) == 1


async def test_two_tokens_one_number_in_parallel(api: ApiRig) -> None:
    first, second = await _two_tokens(api)
    one, two = await asyncio.gather(
        signup(api, signup_body(first, "Selam_42")), signup(api, signup_body(second, "Abebe_1"))
    )
    assert sorted([one.status_code, two.status_code]) == [201, 400], (one.text, two.text)
    assert await _accounts(api.engine) == 1


async def _hold_sessions(holder: AsyncConnection) -> None:
    await holder.execute(text("SELECT 1 FROM auth_sessions FOR NO KEY UPDATE"))


async def test_replay_waiting_on_a_logout_is_400(api: ApiRig) -> None:
    token, key = await signup_token(api), uuid.uuid4()
    assert (await signup(api, signup_body(token), key)).status_code == 201
    async with api.engine.connect() as holder:
        await _hold_sessions(holder)
        replay = asyncio.create_task(signup(api, signup_body(token), key))
        await _until_waiting(api.engine)
        await holder.execute(
            text("UPDATE auth_sessions SET revoked_at = clock_timestamp(), revoke_reason = 'LOGOUT'")
        )
        await holder.commit()
        resp = await replay
    assert resp.status_code == 400 and resp.json()["code"] == "SIGNUP_TOKEN_INVALID", resp.text


async def test_replay_waiting_on_a_held_session_then_mints(api: ApiRig) -> None:
    token, key = await signup_token(api), uuid.uuid4()
    first = (await signup(api, signup_body(token), key)).json()
    async with api.engine.connect() as holder:
        await _hold_sessions(holder)
        replay = asyncio.create_task(signup(api, signup_body(token), key))
        await _until_waiting(api.engine)
        await holder.rollback()
        resp = await replay
    assert resp.status_code == 201, resp.text
    again = await api.client.post("/v1/auth/refresh", json={"refreshToken": first["refreshToken"]})
    assert again.status_code == 401  # the first family is REPLAYED


@pytest.mark.parametrize("holder_ends", ["commit", "rollback"])
async def test_sweep_against_a_token_used_at_its_expiry(api: ApiRig, holder_ends: str) -> None:
    """The holder is a sign-up using the token right at its expiry; the sweep's DELETE waits on the row, then
    re-checks it: used with its replay window open, it stays (commit); still unused and expired, it goes
    (rollback)."""
    token = await signup_token(api)
    token_hash = AuthHasher(api.settings.auth_hash_secret).signup_token(token)
    async with api.engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE signup_tokens SET expires_at = clock_timestamp() - interval '1 minute', "
                "created_at = clock_timestamp() - interval '20 minutes' WHERE token_hash = :h"
            ),
            {"h": token_hash},
        )
    async with api.engine.connect() as holder:
        await holder.execute(
            text("SELECT 1 FROM signup_tokens WHERE token_hash = :h FOR UPDATE"), {"h": token_hash}
        )
        sweep = asyncio.create_task(purge_expired_logins(api.engine))
        await _until_waiting(api.engine)  # its DELETE matched the expired row and waits on it
        await holder.execute(  # as `signup_repo.use` does
            text(
                "UPDATE signup_tokens SET used_at = clock_timestamp(), msisdn = NULL, "
                "replay_key_hash = :k, replay_body_hash = :k, "
                "replay_until = clock_timestamp() + interval '15 minutes' WHERE token_hash = :h"
            ),
            {"h": token_hash, "k": bytes(32)},
        )
        await (holder.commit() if holder_ends == "commit" else holder.rollback())
        swept = await sweep
    assert swept.signup_tokens == (0 if holder_ends == "commit" else 1)

"""B16c (plan §2 criterion 4): sign-up's races, forced where the order matters.

- Two sign-ups with one token make one account: the second, while the first holds the token's row, answers 503
  at once (`FOR UPDATE NOWAIT`), and after the first commits it is a replay or a 400, never a second account.
- Two sign-ups for one handle, in any case, from two numbers: one 201 and one 409, and the loser's token stays
  usable (its transaction rolled back).
- Two live tokens for one number (two verifies minutes apart): the second sign-up meets `users_msisdn_uq` and
  answers 400, never 500.
- The sweep against a replay inside its window: the token's row is never deleted under it.

A holder connection takes the row a request needs; the request is seen waiting in `pg_locks` (or failing at
once for NOWAIT); then the holder acts and lets go.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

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


async def test_two_tokens_one_number_one_account(api: ApiRig) -> None:
    """Two verifies of two codes leave two live tokens for one number: the second sign-up is a 400."""
    first = await signup_token(api, NEW)
    async with api.engine.begin() as conn:  # the resend wait is over
        await conn.execute(text("UPDATE otp_numbers SET resend_at = clock_timestamp()"))
    second = await signup_token(api, NEW)
    assert first != second
    one, two = await asyncio.gather(
        signup(api, signup_body(first, "Selam_42")), signup(api, signup_body(second, "Abebe_1"))
    )
    assert sorted([one.status_code, two.status_code]) == [201, 400], (one.text, two.text)
    loser = one if one.status_code == 400 else two
    assert loser.json()["code"] == "SIGNUP_TOKEN_INVALID"
    assert await _accounts(api.engine) == 1


async def test_sweep_during_replay(api: ApiRig) -> None:
    """A replay holds the token's row; the sweep (its window open) deletes nothing and doesn't wait on it."""
    token, key = await signup_token(api), uuid.uuid4()
    first = await signup(api, signup_body(token), key)
    assert first.status_code == 201
    async with api.engine.begin() as conn:  # the token is past its 15 minutes; its replay window is not
        await conn.execute(
            text(
                "UPDATE signup_tokens SET expires_at = clock_timestamp() - interval '1 minute', "
                "created_at = clock_timestamp() - interval '20 minutes'"
            )
        )
    async with api.engine.connect() as holder:  # as a replay running: the token row locked
        await holder.execute(text("SELECT 1 FROM signup_tokens FOR UPDATE"))
        swept = await purge_expired_logins(api.engine)
        await holder.rollback()
    assert swept.signup_tokens == 0
    replay = await signup(api, signup_body(token), key)
    assert replay.status_code == 201, replay.text

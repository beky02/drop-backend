"""B16d (plan §2 criterion 3): support's session revoke against a refresh of the same family and against the
user's own bid, forced where the order matters (B16c's style: a holder connection, the request seen waiting in
`pg_locks`, then the holder lets go).

- **A refresh first:** it holds the session row; the revoke's UPDATE waits behind it, then re-reads the row
  and revokes it, so the token the refresh just issued is dead after the revoke's commit.
- **The revoke first:** held at its last lock (the audit lock, after its UPDATE), a refresh of the session
  waits on the row and answers 401 once the revoke commits.
- **The user's bid:** a revoke in flight holds the `users` row `FOR NO KEY UPDATE` (and its sessions); the
  bid's foreign-key KEY SHARE on that row isn't blocked, so the bid is accepted while the revoke still waits.
- **A sign-in while the revoke waits** on a session row: the phone login's session insert passes the revoke's
  `users` lock and commits; the revoke's UPDATE, a statement of its own after the lock, ends it too.

No clock read or deadline here (B13a): the waits are counted in `pg_locks` by iterations, bounded on the
server by the 2 s `lock_timeout`.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import jwt
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.modules.audit.interface import AUDIT_LOCK_KEY
from tests._api import E164, ApiRig
from tests._bidders import live_drop, make_bidders, post_bid

pytestmark = pytest.mark.slow

WHY = "lost phone, reported by the owner"


async def _waiters(engine: AsyncEngine) -> int:
    async with engine.connect() as probe:
        return int(
            (
                await probe.execute(
                    text(
                        "SELECT count(*) FROM pg_locks WHERE NOT granted "
                        "AND locktype IN ('tuple', 'transactionid', 'relation', 'advisory') "
                        "AND (database IS NULL "
                        "OR database = (SELECT oid FROM pg_database WHERE datname = current_database()))"
                    )
                )
            ).scalar_one()
        )


async def _until_waiting(engine: AsyncEngine, n: int = 1) -> None:
    for _ in range(100):  # each wait is bounded on the server side (2 s lock_timeout)
        if await _waiters(engine) >= n:
            return
        await asyncio.sleep(0.01)
    pytest.fail(f"never saw {n} request(s) waiting on the holder's locks")


def _session_id(session: dict[str, Any]) -> uuid.UUID:
    return uuid.UUID(jwt.decode(session["accessToken"], options={"verify_signature": False})["sid"])


async def _revoke(api: ApiRig, user_id: uuid.UUID) -> httpx.Response:
    return await api.client.post(
        f"/v1/admin/users/{user_id}/sessions/revoke",
        json={"reason": WHY},
        headers=api.admin_headers("SUPPORT"),
    )


async def _refresh(api: ApiRig, session: dict[str, Any]) -> httpx.Response:
    return await api.client.post("/v1/auth/refresh", json={"refreshToken": session["refreshToken"]})


async def _hold_audit(holder: AsyncConnection) -> None:
    """As another audited write still running: every audit write waits for it (the global lock)."""
    await holder.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": AUDIT_LOCK_KEY})


async def _revoked(api: ApiRig, user_id: uuid.UUID) -> list[str | None]:
    async with api.engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT revoke_reason FROM auth_sessions WHERE user_id = :u ORDER BY id"), {"u": user_id}
        )
        return [r.revoke_reason for r in rows]


async def test_revoke_waits_for_a_refresh_and_ends_its_new_token(api: ApiRig) -> None:
    session = await api.consented_session()
    user_id = await api.user_id(session)
    async with api.engine.connect() as holder:  # the session row held, as a refresh further ahead would
        await holder.execute(
            text("SELECT 1 FROM auth_sessions WHERE id = :s FOR NO KEY UPDATE"), {"s": _session_id(session)}
        )
        refresh = asyncio.create_task(_refresh(api, session))
        await _until_waiting(api.engine, 1)  # the refresh is first in line for the row
        revoke = asyncio.create_task(_revoke(api, user_id))
        await _until_waiting(api.engine, 2)  # the revoke's UPDATE queues behind it
        await holder.rollback()
        refreshed, revoked = await refresh, await revoke
    assert refreshed.status_code == 200, refreshed.text  # rotated before the revoke decided
    assert revoked.status_code == 204, revoked.text
    rotated = refreshed.json()
    assert (await _refresh(api, rotated)).status_code == 401  # the new token died with its session
    assert (await api.client.get("/v1/me", headers=api.bearer(rotated))).status_code == 401
    assert await _revoked(api, user_id) == ["ADMIN"]
    async with api.engine.connect() as conn:  # `now` was read after the rotation committed (review MINOR 1)
        after = (
            await conn.execute(
                text(
                    "SELECT s.revoked_at >= max(t.issued_at) FROM auth_sessions s "
                    "JOIN refresh_tokens t ON t.session_id = s.id WHERE s.id = :s GROUP BY s.revoked_at"
                ),
                {"s": _session_id(session)},
            )
        ).scalar_one()
    assert after is True


async def test_a_refresh_waits_for_a_revoke_in_flight_then_is_401(api: ApiRig) -> None:
    session = await api.consented_session()
    user_id = await api.user_id(session)
    async with api.engine.connect() as holder:
        await _hold_audit(holder)
        revoke = asyncio.create_task(_revoke(api, user_id))
        await _until_waiting(api.engine, 1)  # the revoke updated the sessions, waits on the audit lock
        refresh = asyncio.create_task(_refresh(api, session))
        await _until_waiting(api.engine, 2)  # the refresh waits on the session row the revoke holds
        await holder.rollback()
        revoked, refreshed = await revoke, await refresh
    assert revoked.status_code == 204, revoked.text
    assert refreshed.status_code == 401, refreshed.text
    assert await _revoked(api, user_id) == ["ADMIN"]


@pytest.mark.usefixtures("paid_flags_on")
async def test_a_revoke_in_flight_never_blocks_the_users_bid(api: ApiRig) -> None:
    """The revoke's `users FOR NO KEY UPDATE` (never FOR UPDATE) lets the bid's KEY SHARE through: the bid is
    accepted while the revoke still waits; afterwards the bidder's token fails."""
    drop = await live_drop(api.engine)
    (bidder,) = await make_bidders(api.engine, api.jwt_keys, api.settings, drop, 1)
    async with api.engine.connect() as holder:
        await _hold_audit(holder)
        revoke = asyncio.create_task(_revoke(api, bidder.user_id))
        await _until_waiting(api.engine, 1)  # users locked, sessions updated, waiting on the audit lock
        assert await _revoked(api, bidder.user_id) == [None]  # not committed yet
        bid = await post_bid(api.client, bidder, drop, 1)
        assert bid.status_code == 201, bid.text  # not blocked by the revoke's row lock
        assert await _waiters(api.engine) == 1  # still only the revoke waits
        await holder.rollback()
        revoked = await revoke
    assert revoked.status_code == 204, revoked.text
    after = await post_bid(api.client, bidder, drop, 2)
    assert after.status_code == 401, after.text


async def test_a_sign_in_while_the_revoke_waits_is_ended_too(api: ApiRig) -> None:
    """Security review m1: a session committed while the revoke waits on another session's row (a refresh, a
    replay) is in the UPDATE's own snapshot, so the 204 leaves no session of the user live."""
    first = await api.consented_session()
    user_id = await api.user_id(first)
    assert (await api.otp_request()).status_code == 202  # the code is sent before the race
    code = api.sms.last_code(E164)
    async with api.engine.connect() as holder:  # the first session's row held, as a refresh in flight
        await holder.execute(
            text("SELECT 1 FROM auth_sessions WHERE id = :s FOR NO KEY UPDATE"), {"s": _session_id(first)}
        )
        revoke = asyncio.create_task(_revoke(api, user_id))
        await _until_waiting(api.engine, 1)  # the revoke waits on that row, past its users lock
        signed = await api.otp_verify(code)  # KEY SHARE on users: not blocked; commits its session
        assert signed.status_code == 200 and signed.json()["result"] == "SIGNED_IN", signed.text
        await holder.rollback()
        revoked = await revoke
    assert revoked.status_code == 204, revoked.text
    late = signed.json()["session"]
    assert (await _refresh(api, late)).status_code == 401
    assert (await api.client.get("/v1/me", headers=api.bearer(late))).status_code == 401
    assert await _revoked(api, user_id) == ["ADMIN", "ADMIN"]

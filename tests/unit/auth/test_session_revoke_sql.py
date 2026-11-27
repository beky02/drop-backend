"""B16d (plan §3.2, §8): support's revoke locks the user's row `FOR NO KEY UPDATE`, never `FOR UPDATE` (that
would hold the user's bid, join and session inserts, whose foreign-key checks take KEY SHARE on the row), and
revokes every session of the user not revoked yet with 0002's `ADMIN` reason. The race test shows a bid
passing a revoke in flight; the statements themselves are pinned here."""

from __future__ import annotations

from app.modules.auth import repo, sessions
from app.modules.users import repo as users_repo


def _sql(statement: object) -> str:
    return " ".join(str(statement).split())


def test_the_user_row_lock_is_no_key_update() -> None:
    sql = _sql(users_repo._LOCK_ACCOUNT_SQL)
    assert sql == "SELECT status, consent_version FROM users WHERE id = :id FOR NO KEY UPDATE"


def test_the_sessions_are_locked_before_the_clock_is_read() -> None:
    """Concurrency review MINOR 1: the rows first (a refresh holding one commits its rotation), then `now`."""
    assert _sql(repo._LOCK_USER_SESSIONS) == (
        "SELECT id FROM auth_sessions WHERE user_id = :u AND revoked_at IS NULL ORDER BY id FOR NO KEY UPDATE"
    )


def test_every_unrevoked_session_of_the_user_is_revoked() -> None:
    assert _sql(repo._REVOKE_USER_SESSIONS) == (
        "UPDATE auth_sessions SET revoked_at = :now, revoke_reason = :r "
        "WHERE user_id = :u AND revoked_at IS NULL"
    )
    assert sessions.ADMIN == "ADMIN"

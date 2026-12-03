"""B16g (plan §2, security review MINOR 2): the lost-answer retry's two statements, pinned.

The integration tests catch a dropped session scope, a dropped `id <> :p` and a dropped `used_at = :u`
arm; these pin what they can't see: the candidates are locked (`FOR NO KEY UPDATE`, under the session row)
in id order, and a replaced token is marked only while it is unused. The `used_at = :u` arm is also what
keeps a replaced successor from linking to the retry's token when the retry lands in the rotation's own
millisecond (the presented token is then a second candidate)."""

from __future__ import annotations

from app.modules.auth import repo


def _sql(statement: object) -> str:
    return " ".join(str(statement).split())


def test_the_candidates_are_the_sessions_other_unused_or_same_time_tokens_locked_in_id_order() -> None:
    assert _sql(repo._LOCK_RETRY_CANDIDATES) == (
        "SELECT id, issued_at, used_at FROM refresh_tokens "
        "WHERE session_id = :s AND id <> :p AND (used_at IS NULL OR used_at = :u) "
        "ORDER BY id FOR NO KEY UPDATE"
    )


def test_a_replaced_token_is_marked_used_at_its_own_issue_only_while_unused() -> None:
    assert _sql(repo._MARK_TOKEN_REPLACED) == (
        "UPDATE refresh_tokens SET used_at = issued_at WHERE id = :id AND used_at IS NULL"
    )

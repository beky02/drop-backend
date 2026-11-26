"""B16c (concurrency review MINOR 2): the sign-up token's lock is `FOR UPDATE NOWAIT`. A plain `FOR UPDATE`
would also end in a 503 (the 2 s `lock_timeout`, the same SQLSTATE), so a race test can't tell them apart: the
statement itself is pinned here. The number's other tokens are taken `SKIP LOCKED` (never waited for)."""

from __future__ import annotations

import inspect

from app.modules.auth import signup_repo


def test_the_token_lock_never_waits() -> None:
    sql = " ".join(str(signup_repo._LOCK_NOWAIT_SQL).split())
    assert sql.endswith("WHERE token_hash = :h FOR UPDATE NOWAIT")


def test_the_other_tokens_are_skipped_when_locked() -> None:
    assert "FOR UPDATE SKIP LOCKED" in inspect.getsource(signup_repo.void_others)

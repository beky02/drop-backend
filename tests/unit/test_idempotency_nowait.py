"""B21e: `idempotency.lock_key_nowait`, the in-progress rule's helper (request 020), without a database.

- It sends one statement, `pg_try_advisory_xact_lock`, in `lock_key`'s lock space with `lock_key`'s text: a
  same-key consent and a live join (which keeps the waiting `lock_key`) must exclude each other (criterion 3).
- Not granted → 503 `INTERNAL`, `Retry-After: 1`, the key's own detail, and nothing else sent.
The database side (the lock held until commit, the routes) is `tests/concurrency/test_key_in_progress.py`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection

from app.shared.errors import ErrorCode, ProblemError
from app.shared.idempotency import (
    IDEMPOTENCY_LOCK_NS,
    KEY_IN_PROGRESS,
    Scope,
    lock_key,
    lock_key_nowait,
)

OWNER = uuid.UUID("01900000-0000-7000-8000-000000000001")
KEY = "6F9619FF-8B86-D011-B42D-00C04FC964FF"  # upper case: the lock text is lower case, as the stored key


@dataclass
class _Result:
    value: Any

    def scalar_one(self) -> Any:
        return self.value


@dataclass
class _Conn:
    """Records each statement's SQL and parameters; a try-lock answers `granted`."""

    granted: bool = True
    sent: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    async def execute(self, statement: Any, params: dict[str, Any]) -> _Result:
        self.sent.append((str(statement), dict(params)))
        return _Result(self.granted)


def _conn(granted: bool = True) -> _Conn:
    return _Conn(granted)


@pytest.mark.parametrize("scope", ["user", "admin"])
async def test_the_try_lock_uses_lock_keys_space_and_text(scope: Scope) -> None:
    waits, tries = _conn(), _conn()
    await lock_key(cast(AsyncConnection, waits), OWNER, KEY, scope=scope)
    await lock_key_nowait(cast(AsyncConnection, tries), OWNER, KEY, scope=scope)
    [(wait_sql, wait_params)] = waits.sent
    [(try_sql, try_params)] = tries.sent  # one statement: no extra round trip
    assert "pg_advisory_xact_lock(:ns, hashtext(:k))" in wait_sql
    assert "pg_try_advisory_xact_lock(:ns, hashtext(:k))" in try_sql
    assert try_params == wait_params == {"ns": IDEMPOTENCY_LOCK_NS, "k": f"{scope}:{OWNER}:{KEY.lower()}"}


async def test_granted_returns_and_holds() -> None:
    conn = _conn(granted=True)
    await lock_key_nowait(cast(AsyncConnection, conn), OWNER, KEY)  # no error: the lock is this transaction's
    assert len(conn.sent) == 1


async def test_not_granted_is_503_at_once_with_retry_after() -> None:
    conn = _conn(granted=False)
    with pytest.raises(ProblemError) as raised:
        await lock_key_nowait(cast(AsyncConnection, conn), OWNER, KEY, scope="admin")
    err = raised.value
    assert (err.code, err.status, err.retry_after, err.detail) == (
        ErrorCode.INTERNAL,
        503,
        1,
        KEY_IN_PROGRESS,
    )
    assert err.extra == {}  # no key, no owner, nothing personal in the answer
    assert len(conn.sent) == 1  # nothing after the try

"""Review X2: a worker's transaction that met a busy row is run again, so telebirr's answer isn't lost to it.

Only for the worker: a webhook answers 503 and telebirr sends again.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Final

from sqlalchemy.exc import DBAPIError

from app.shared.db import LOCK_TIMEOUT_SQLSTATE, sqlstate_of

TRIES: Final = 3
PAUSE_S: Final = 0.05
# lock timeout, deadlock, serialization failure: the transaction wrote nothing and can simply run again
TRANSIENT: Final = frozenset({LOCK_TIMEOUT_SQLSTATE, "40P01", "40001"})


async def retry_busy[T](work: Callable[[], Awaitable[T]]) -> T:
    for attempt in range(1, TRIES):
        try:
            return await work()
        except DBAPIError as exc:
            if sqlstate_of(exc) not in TRANSIENT:
                raise
        await asyncio.sleep(PAUSE_S * attempt)
    return await work()

"""Per-process cache of drops seen in a final status (B06 plan D9: "drop is LIVE in cache", TDD §5.2).

Only `core.bidding.FINAL_STATUSES` are cached, and only from decisions made under the drop lock. A final
status never changes, so an entry never goes stale and never needs invalidating: a late tap after the close
is answered `NOT_LIVE` without touching the drop row. Anything else (SCHEDULED, PAUSED, LIVE, unknown) goes
to the lock, which decides. Bounded LRU.
"""

from __future__ import annotations

import uuid
from collections import OrderedDict
from typing import Final

from app.core.bidding import is_final

MAX_ENTRIES: Final = 10_000


class FinalStatusCache:
    def __init__(self, max_entries: int = MAX_ENTRIES) -> None:
        self._seen: OrderedDict[uuid.UUID, str] = OrderedDict()
        self._max = max_entries

    def __len__(self) -> int:
        return len(self._seen)

    def get(self, drop_id: uuid.UUID) -> str | None:
        status = self._seen.get(drop_id)
        if status is not None:
            self._seen.move_to_end(drop_id)
        return status

    def remember(self, drop_id: uuid.UUID, status: str) -> None:
        if not is_final(status):
            return
        self._seen[drop_id] = status
        self._seen.move_to_end(drop_id)
        while len(self._seen) > self._max:
            self._seen.popitem(last=False)


FINAL_SEEN: Final = FinalStatusCache()

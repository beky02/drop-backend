"""The owner's blocked words for handles (O13; B16c D1).

`handles.handle_reason` answers `NOT_ALLOWED` for a handle that, casefolded with its `_` removed,
**contains** one of these. Each entry is casefolded, has no `_`, and holds only characters a handle may (ASCII
Latin letters, Ethiopic letters, ASCII digits): `tests/unit/core/test_blocked_handles.py`. A change to this
list is a task with its tests (the frontend can't see it: `GET /config` serves only the pattern).

**Empty for the demo** (the owner, 26 Nov 2026): `NOT_ALLOWED` covers runs of 6 or more digits only.
"""

from __future__ import annotations

from typing import Final

BLOCKED_HANDLE_WORDS: Final[frozenset[str]] = frozenset()

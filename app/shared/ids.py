"""Identifiers. All primary keys are UUIDv7 (time-ordered, index-friendly)."""

from __future__ import annotations

import uuid

import uuid_utils


def uuid7() -> uuid.UUID:
    """A new UUIDv7 as a stdlib `uuid.UUID` (what asyncpg and Pydantic expect)."""
    return uuid.UUID(bytes=uuid_utils.uuid7().bytes)

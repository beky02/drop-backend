"""Readers for single fields of telebirr messages, notifies and answers alike (B09).

Everything telebirr sends is untrusted until it has the right shape: ids and numbers are bounded, and a
failure code is kept only if it looks like a code, because it ends up in finance cases and logs (rule 11:
free text there could be a name or a phone number).
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Final

MAX_REFERENCE_LEN: Final = 128
_CODE: Final = re.compile(r"[A-Z][A-Z_]{2,63}")  # no digits: a phone number can never pass as a code


def order_id(value: object) -> uuid.UUID:
    """A merch order or refund request id (ours, so a UUID). ValueError otherwise."""
    if type(value) is not str:
        raise ValueError("id must be a string")
    return uuid.UUID(value)


def reference(value: object) -> str | None:
    """A trade or refund number: printable, at most 128 characters. Empty or absent → None."""
    if value is None or value == "":
        return None
    if type(value) is not str or len(value) > MAX_REFERENCE_LEN or not value.isprintable():
        raise ValueError("reference is malformed")
    return value


def failure_code(value: object) -> str | None:
    return value if type(value) is str and _CODE.fullmatch(value) else None


def moment(value: object) -> datetime | None:
    """An ISO 8601 time with a zone. Anything else → None (the caller treats it as undated)."""
    if type(value) is not str:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None

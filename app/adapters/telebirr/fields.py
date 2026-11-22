"""Readers for single fields of telebirr messages, notifies and answers alike (B09).

Everything telebirr sends is untrusted until it has the right shape: ids and numbers are bounded, and a
failure code is kept only if it looks like a code, because it ends up in finance cases and logs (rule 11:
free text there could be a name or a phone number). A message has one reading only (B09 review X7): strict
UTF-8, no BOM, no key twice, so the bytes we store can't say something else to another reader.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from typing import Final

MAX_REFERENCE_LEN: Final = 128
_CODE: Final = re.compile(r"[A-Z][A-Z_]{2,63}")  # no digits: a phone number can never pass as a code


def _no_key_twice(pairs: list[tuple[str, object]]) -> dict[str, object]:
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("a key appears twice")
    return found


def load_json(text: str) -> object:
    """ValueError or RecursionError when it has no single reading."""
    value: object = json.loads(text, object_pairs_hook=_no_key_twice)
    return value


def load_object(raw: bytes) -> dict[str, object]:
    """A message's bytes as a JSON object. ValueError or RecursionError otherwise."""
    value = load_json(raw.decode("utf-8"))  # strict, and json refuses a BOM in text
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value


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

"""Readers for single fields of telebirr messages, notifies and answers alike (B09).

Everything telebirr sends is untrusted until it has the right shape: ids and numbers are bounded. A message
has one reading only (B09 review X7): strict
UTF-8, no BOM, no key twice, so the bytes we store can't say something else to another reader.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Final

MAX_REFERENCE_LEN: Final = 128


def _no_key_twice(pairs: list[tuple[str, object]]) -> dict[str, object]:
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("a key appears twice")
    return found


def load_json(text: str) -> object:
    """ValueError or RecursionError when it has no single reading."""
    value: object = json.loads(text, object_pairs_hook=_no_key_twice)
    return value


@dataclass(frozen=True, slots=True)
class RepeatedKeys:
    """An object inside a report with a key twice: it has no single reading, so it is a bad row."""

    pairs: tuple[tuple[str, object], ...]


def _keep_repeated(pairs: list[tuple[str, object]]) -> object:
    found = dict(pairs)
    return found if len(found) == len(pairs) else RepeatedKeys(tuple(pairs))


def load_rows(text: str) -> list[object]:
    """A report's rows. An ambiguous row stays one bad row and doesn't discard the others."""
    value: object = json.loads(text, object_pairs_hook=_keep_repeated)
    if not isinstance(value, list):
        raise ValueError("expected a list of rows")
    return value


def refunds_named(row: object) -> list[uuid.UUID]:
    """The order ids in a row we can't use, if any reading of it says REFUND (ADR-016)."""
    if isinstance(row, RepeatedKeys):
        pairs = row.pairs
    elif isinstance(row, dict):
        pairs = tuple(row.items())
    else:
        return []
    if ("kind", "REFUND") not in pairs:
        return []
    named: list[uuid.UUID] = []
    for key, value in pairs:
        if key == "id":
            try:
                named.append(order_id(value))
            except ValueError:
                continue
    return named


def load_object(raw: bytes) -> dict[str, object]:
    """A message's bytes as a JSON object. ValueError or RecursionError otherwise."""
    value = load_json(raw.decode("utf-8"))  # strict, and json refuses a BOM in text
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value


def order_id(value: object) -> uuid.UUID:
    """A merch order id (ours, so a UUID). ValueError otherwise."""
    if type(value) is not str:
        raise ValueError("id must be a string")
    return uuid.UUID(value)


def reference(value: object) -> str | None:
    """A trade number: printable, at most 128 characters. Empty or absent → None."""
    if value is None or value == "":
        return None
    if type(value) is not str or len(value) > MAX_REFERENCE_LEN or not value.isprintable():
        raise ValueError("reference is malformed")
    return value


def moment(value: object) -> datetime | None:
    """An ISO 8601 time with a zone. Anything else → None (the caller treats it as undated)."""
    if type(value) is not str:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None

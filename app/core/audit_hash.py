"""Hash chain for `audit_log` (TDD §8.2: "every admin action is in a hash-chained audit_log").

    hash_n = sha256(prev_hex_or_empty | canonical_json(row))

`row` is an object with the fields `actor_type, actor_id, action, entity, entity_id, data, ip, at`, written
as JSON with sorted keys, no spaces and real UTF-8 (unambiguous, unlike a `|` join of free text). `at` is
`iso_ms` (the column is ms-aligned). `data` must survive a jsonb round trip unchanged, so it may hold only
str, int, bool, None, lists and str-keyed objects: floats are rejected (jsonb would re-print them) and money
is integer santim anyway. Backend-only, so there is no golden file; the frontend never computes this.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Final

from app.core.hashchain import _HEX_256, _check_iso

SEP: Final = "|"

type JsonValue = str | int | bool | list[JsonValue] | dict[str, JsonValue] | None


def require_json(value: object, path: str = "data") -> None:
    """Raise TypeError unless `value` is made only of str/int/bool/None/list/str-keyed dict."""
    if value is None or isinstance(value, str | int):  # bool is an int
        return
    if isinstance(value, list):
        for i, item in enumerate(value):
            require_json(item, f"{path}[{i}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if type(key) is not str:
                raise TypeError(f"{path} keys must be str, got {type(key).__name__}")
            require_json(item, f"{path}.{key}")
        return
    raise TypeError(f"{path} must be JSON without floats, got {type(value).__name__}")


def canonical_json(value: JsonValue | Mapping[str, JsonValue]) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def audit_hash(
    prev: str | None,
    *,
    actor_type: str,
    actor_id: str | None,
    action: str,
    entity: str,
    entity_id: str | None,
    data: Mapping[str, JsonValue],
    ip: str | None,
    at_iso: str,
) -> str:
    """Hash of one audit row chained to `prev` (None only for the very first row)."""
    if prev is not None and (type(prev) is not str or not _HEX_256.fullmatch(prev)):
        raise ValueError("prev must be None or 64 lowercase hex characters")
    for name, text in (("actor_type", actor_type), ("action", action), ("entity", entity)):
        if type(text) is not str or not text:
            raise ValueError(f"{name} must be a non-empty str")
    for name, opt in (("actor_id", actor_id), ("entity_id", entity_id), ("ip", ip)):
        if opt is not None and type(opt) is not str:
            raise TypeError(f"{name} must be str or None")
    if not isinstance(data, dict):
        raise TypeError("data must be a dict")
    require_json(data)
    _check_iso(at_iso, "at_iso")
    row = {
        "action": action,
        "actor_id": actor_id,
        "actor_type": actor_type,
        "at": at_iso,
        "data": dict(data),
        "entity": entity,
        "entity_id": entity_id,
        "ip": ip,
    }
    payload = (prev or "") + SEP + canonical_json(row)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()

"""B21b (request 005, criterion 5): every time in every server message is RFC 3339 UTC with milliseconds.

The contract promises it in the WS root description and doesn't pin it with a `pattern` (B21b plan D7:
drop-frontend validates every message against the schema, and a pattern would refuse its hand-written
fixtures). The backend's tests pin it instead: `with_ms_times` is the schema's `$defs` with the millisecond
pattern on every `date-time` (a nullable one too: a pattern applies to strings only), and `tests/_gateway.py`
validates every frame every gateway test receives with it. The gateway test that makes every type is
`test_every_server_message_type_is_produced_and_valid`.
"""

from __future__ import annotations

import copy
import re
from typing import Any, Final

MS_TIME: Final = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$"
MS_TIME_RE: Final = re.compile(MS_TIME)


def _tighten(node: object) -> None:
    if isinstance(node, dict):
        if node.get("format") == "date-time":
            node["pattern"] = MS_TIME
        for value in node.values():
            _tighten(value)
    elif isinstance(node, list):
        for value in node:
            _tighten(value)


def with_ms_times(defs: dict[str, Any]) -> dict[str, Any]:
    """A copy of the WS schema's `$defs` whose every `date-time` also needs `YYYY-MM-DDTHH:MM:SS.mmmZ`."""
    out = copy.deepcopy(defs)
    _tighten(out)
    return out


def _resolve(defs: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in node:
        node = defs[str(node["$ref"]).rsplit("/", 1)[-1]]
    return node


def _times(defs: dict[str, Any], node: object, path: str, out: set[str]) -> None:
    if not isinstance(node, dict):  # `true` (a property another branch of `allOf` defines)
        return
    node = _resolve(defs, node)
    if node.get("format") == "date-time":
        out.add(path)
    for part in node.get("allOf", []):
        _times(defs, part, path, out)
    for name, prop in node.get("properties", {}).items():
        _times(defs, prop, f"{path}.{name}" if path else name, out)
    if isinstance(node.get("items"), dict):
        _times(defs, node["items"], f"{path}[]", out)


def time_fields(defs: dict[str, Any]) -> dict[str, set[str]]:
    """Every server message type → the paths of its `date-time` fields (`bid.at`, `recentBids[].at`)."""
    fields: dict[str, set[str]] = {}
    for ref in defs["ServerMessage"]["oneOf"]:
        definition = _resolve(defs, ref)
        found: set[str] = set()
        _times(defs, definition, "", found)
        fields[definition["properties"]["type"]["const"]] = found
    return fields

"""B09j: request bodies the server can't read, and how to walk every operation that takes JSON.

The operations come from the app's generated OpenAPI schema, never from a list: a new route with a JSON body
is walked by itself.
"""

from __future__ import annotations

import uuid
from typing import Any, Final

import httpx

from app.shared.errors import PROBLEM_MEDIA_TYPE

Schema = dict[str, Any]

# name → (body, the character where reading stops: `loc[1]` of the answer)
UNREADABLE: Final[dict[str, tuple[bytes, int]]] = {
    "malformed": (b'{"a": ', 6),
    "not JSON": (b"hello", 0),
    "not UTF-8": (b'{"a": 1\xff}', 7),
    "Latin-1": ('{"a": "caf\xe9"}'.encode("latin-1"), 10),
    "UTF-16": ('{"a": 1}'.encode("utf-16"), 0),
    "UTF-16 LE without BOM": ('{"a": 1}'.encode("utf-16-le"), 1),
    "UTF-16 BE without BOM": ('{"a": 1}'.encode("utf-16-be"), 0),
    "UTF-32": ('{"a": 1}'.encode("utf-32"), 0),
    "UTF-32 LE without BOM": ('{"a": 1}'.encode("utf-32-le"), 1),
    "UTF-32 BE without BOM": ('{"a": 1}'.encode("utf-32-be"), 0),
    "UTF-8 with BOM": (b'\xef\xbb\xbf{"a": 1}', 0),
    # B28b: 60,000 bytes, within the admin cap (128 KiB) and three times deeper than the reader takes (it
    # refuses at about 10,000 levels on Python 3.12); over the public cap (16 KiB holds 8,191 levels)
    "too deep": (b"[" * 30_000 + b"]" * 30_000, 0),
    "integer of 5000 digits": (b'{"a": ' + b"9" * 5000 + b"}", 0),
    "NaN": (b'{"a": NaN}', 0),
    "Infinity": (b'{"a": Infinity}', 0),
    "-Infinity": (b'{"a": -Infinity}', 0),
    "a name twice": (b'{"a": 1, "a": 2}', 0),
    "a name twice, nested": (b'{"b": [{"a": 1, "a": 1}]}', 0),
}


Answer = tuple[int, str, Any, Any]
METHODS: Final = frozenset({"get", "put", "post", "patch", "delete"})


def unreadable(pos: int) -> Answer:
    """The one answer to a body that can't be read (B09j R15, C1): malformed JSON's."""
    error = {"loc": ["body", pos], "msg": "JSON decode error", "type": "json_invalid"}
    return 422, PROBLEM_MEDIA_TYPE, "VALIDATION", [error]


def too_large() -> Answer:
    """B28b: the API's own answer to a body over its cap (contract 0.13.42), before it is read."""
    return 413, PROBLEM_MEDIA_TYPE, "VALIDATION", None


def answer(resp: httpx.Response) -> Answer:
    """Status, content type, `code` and `errors` (None where the body has none)."""
    body = resp.json() if resp.content else None
    found: dict[str, Any] = body if isinstance(body, dict) else {}
    return resp.status_code, resp.headers.get("content-type", ""), found.get("code"), found.get("errors")


def json_operations(schema: Schema) -> list[tuple[str, str]]:
    """(METHOD, path) of every operation whose request body takes `application/json`."""
    return [
        (method.upper(), path)
        for path, item in schema["paths"].items()
        for method, op in item.items()
        if method in METHODS and "application/json" in op.get("requestBody", {}).get("content", {})
    ]


def operation(schema: Schema, method: str, path: str) -> Schema:
    op: Schema = schema["paths"][path][method.lower()]
    return op


def concrete_path(schema: Schema, method: str, path: str) -> str:
    """The path with each parameter filled: an enum's first value, a fresh UUID, or "x"."""
    for param in operation(schema, method, path).get("parameters", []):
        if param["in"] != "path":
            continue
        spec = param["schema"]
        value = (
            spec["enum"][0] if "enum" in spec else str(uuid.uuid4()) if spec.get("format") == "uuid" else "x"
        )
        path = path.replace("{" + param["name"] + "}", str(value))
    return path


def scheme(schema: Schema, method: str, path: str) -> str | None:
    """`bearer`, `adminBearer` or None (no session)."""
    names = [name for entry in operation(schema, method, path).get("security", []) for name in entry]
    assert len(names) <= 1, (method, path, names)
    return names[0] if names else None

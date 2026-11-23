"""How every user and admin route reads a JSON request body (B09j): UTF-8 only, one reading, one answer.

FastAPI calls `Request.json()` for a route with a body parameter when the body is sent as JSON, before any
dependency runs. `JsonRoute` hands it a `JsonRequest`, whose `json()` is `read_json`. Each module's router is
built with `route_class=JsonRoute`, and `build_v1_router` refuses any route that isn't a `JsonRoute`. A
`charset` parameter is ignored, as Starlette ignores it. The payment webhook has no body
parameter: it reads `request.stream()` itself, so none of this applies to it.

Starlette's own `json()` passes the bytes to `json.loads`, which also reads UTF-16 and UTF-32 (and picks
them whenever byte 0 or 1 is NUL) and skips a byte-order mark. A proxy that reads UTF-8 would then see another
request. Here the body is decoded as strict UTF-8 first, and `json.loads` gets the text (RFC 8259 §8.1). It
also refuses what has two readings or isn't JSON: a name twice in one object (another reader may keep the
first; B09 refused it in telebirr's messages, review X7) and `NaN` / `Infinity`.

Every failure leaves as `json.JSONDecodeError`, which FastAPI turns into the 422 `json_invalid` of malformed
JSON, before the session is checked (contract 0.10.0, "Request bodies are exact"). Its `pos` is the character
where reading stopped, or 0 when the parser gives no place. Its message never quotes the body, and its
`doc` is always empty: FastAPI copies `doc` into `RequestValidationError.body` and its telemetry data, so
`json`'s own errors, which hold the decoded body, are raised again without it (review F4).
`errors._handle_validation` answers neither `input` nor the body.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import Request, Response
from fastapi.routing import APIRoute


def _not_json(constant: str) -> Any:
    """`parse_constant`: called for NaN, Infinity and -Infinity."""
    raise ValueError("not JSON: NaN or Infinity")


def _one_value_per_name(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("a name twice in one object")
    return out


def read_json(raw: bytes) -> Any:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        at = len(raw[: exc.start].decode("utf-8"))  # the prefix is valid UTF-8 by definition
        raise json.JSONDecodeError("not UTF-8", "", at) from None
    try:
        return json.loads(text, parse_constant=_not_json, object_pairs_hook=_one_value_per_name)
    except json.JSONDecodeError as exc:  # a syntax error or a byte-order mark: where it is, without the body
        raise json.JSONDecodeError(exc.msg, "", exc.pos) from None
    except (RecursionError, ValueError):  # too deep; NaN or Infinity, a name twice, more than 4300 digits
        raise json.JSONDecodeError("can't be read as JSON", "", 0) from None


class JsonRequest(Request):
    async def json(self) -> Any:
        if not hasattr(self, "_json"):
            self._json = read_json(await self.body())
        return self._json


class JsonRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def with_json_request(request: Request) -> Response:
            return await handler(JsonRequest(request.scope, request.receive))

        return with_json_request

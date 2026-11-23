"""How every user and admin route reads a JSON request body (B09j).

FastAPI calls `Request.json()` for a route with a body parameter when the body is sent as JSON, before any
dependency runs. `JsonRoute` hands it a `JsonRequest`, whose `json()` is `read_json`. Each module's router is
built with `route_class=JsonRoute` (`build_v1_router` refuses one without it).

For now `read_json` reads as Starlette does: `json.loads` on the bytes.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import Request, Response
from fastapi.routing import APIRoute


def read_json(raw: bytes) -> Any:
    return json.loads(raw)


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

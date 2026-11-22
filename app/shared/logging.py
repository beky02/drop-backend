"""Structured JSON logging (structlog) with request ids and PII redaction.

CLAUDE.md rule 11: never log tokens, PINs, full phone numbers or telebirr payloads with personal data.
The redaction processor is a safety net, not a licence — don't pass such values to the logger at all.
"""

from __future__ import annotations

import logging
import re
from collections.abc import MutableMapping
from typing import Any

import structlog
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.shared.ids import uuid7
from app.shared.redaction import REDACTED as REDACTED  # re-exported: tests and callers import it from here
from app.shared.redaction import scrub_field

REQUEST_ID_HEADER = "x-request-id"
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def redact_pii(_: Any, __: str, event_dict: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    for key in list(event_dict):
        event_dict[key] = scrub_field(key, event_dict[key])
    return event_dict


def configure_logging(level: str = "INFO", json: bool = True) -> None:
    shared: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        redact_pii,
    ]
    renderer: structlog.types.Processor = (
        structlog.processors.JSONRenderer() if json else structlog.dev.ConsoleRenderer()
    )
    structlog.configure(
        processors=[*shared, renderer],
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelName(level.upper())),
        logger_factory=structlog.PrintLoggerFactory(),  # resolves sys.stdout per logger
        cache_logger_on_first_use=False,
    )


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    logger: structlog.stdlib.BoundLogger = structlog.get_logger(name)
    return logger


class WebSocketRequestLineFilter(logging.Filter):
    """Drops uvicorn's per-connection WebSocket line: `'%s - "WebSocket %s" [accepted]'`, `... 403`, `... %d`.

    uvicorn logs it on `uvicorn.error` at INFO with the client address and the path *with its query string*,
    so for the live gateway it would print every user's IP and one-time `?ticket=…` (rule 11; B08 security
    review). `--no-access-log` doesn't cover WebSocket upgrades. Every other uvicorn line is kept.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        return not (isinstance(record.msg, str) and '"WebSocket %s"' in record.msg)


def quiet_websocket_request_lines() -> None:
    """Install `WebSocketRequestLineFilter` on uvicorn's logger (idempotent)."""
    logger = logging.getLogger("uvicorn.error")
    if not any(isinstance(f, WebSocketRequestLineFilter) for f in logger.filters):
        logger.addFilter(WebSocketRequestLineFilter())


class RequestIdMiddleware:
    """Pure ASGI middleware: accept a safe inbound `X-Request-ID` or mint a UUIDv7, bind it to
    the log context for the request, and echo it on the response."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        inbound = ""
        for name, value in scope.get("headers", []):
            if name == REQUEST_ID_HEADER.encode():
                inbound = value.decode("latin-1")
                break
        request_id = inbound if _SAFE_REQUEST_ID.match(inbound) else str(uuid7())

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((REQUEST_ID_HEADER.encode(), request_id.encode()))
                message["headers"] = headers
            await send(message)

        with structlog.contextvars.bound_contextvars(request_id=request_id):
            await self.app(scope, receive, send_with_id)

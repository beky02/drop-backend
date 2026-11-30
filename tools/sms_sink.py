"""Local SMS sink (dev/test only). Run: `uvicorn tools.sms_sink:app --port 9091`.

Keeps the last 200 messages in memory so tests and developers can read what would have been sent.
Never used outside dev and tests (production requires `SMS_MODE=afromessage`). B10: each SMS carries its
`purpose` (the notice kind); `POST /push` / `GET /push` hold what the mock push adapter sent
(`PUSH_MODE=mock`).
"""

from __future__ import annotations

from collections import deque
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="SMS sink (dev only)", docs_url=None, redoc_url=None)
_messages: deque[dict[str, Any]] = deque(maxlen=200)
_pushes: deque[dict[str, Any]] = deque(maxlen=200)


class Sms(BaseModel):
    to: str
    text: str
    locale: str = "am"
    purpose: str = ""


class Push(BaseModel):
    to: str
    title: str
    body: str
    deepLink: str | None = None  # noqa: N815 - the wire name


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok", "service": "sms-sink"}


@app.post("/messages", status_code=202)
async def receive(sms: Sms) -> dict[str, int]:
    _messages.append(sms.model_dump())
    return {"queued": len(_messages)}


@app.get("/messages")
async def list_messages() -> list[dict[str, Any]]:
    return list(_messages)


@app.post("/push", status_code=202)
async def receive_push(push: Push) -> dict[str, int]:
    _pushes.append(push.model_dump())
    return {"queued": len(_pushes)}


@app.get("/push")
async def list_pushes() -> list[dict[str, Any]]:
    return list(_pushes)


def clear() -> None:
    """Tests: start from an empty sink."""
    _messages.clear()
    _pushes.clear()

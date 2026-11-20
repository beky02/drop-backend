"""Local SMS sink (dev/test only). Run: `uvicorn tools.sms_sink:app --port 9091`.

Keeps the last 200 messages in memory so tests and developers can read what would have been sent.
Never used outside dev: the real gateway adapter arrives in B04/B10.
"""

from __future__ import annotations

from collections import deque
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="SMS sink (dev only)", docs_url=None, redoc_url=None)
_messages: deque[dict[str, Any]] = deque(maxlen=200)


class Sms(BaseModel):
    to: str
    text: str
    locale: str = "am"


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

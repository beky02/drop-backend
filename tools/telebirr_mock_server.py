"""Local fake telebirr (dev/test only). Run: `uvicorn tools.telebirr_mock_server:app --port 9090`.

B01 stub: `/healthz` only. B04 adds auth-code exchange (`test-<msisdn>`), create order,
`POST /simulate/pay/{order}` (signed notify to our webhook) and refunds.
"""

from __future__ import annotations

from fastapi import FastAPI

app = FastAPI(title="telebirr mock (dev only)", docs_url=None, redoc_url=None)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok", "service": "telebirr-mock"}

"""B04 criterion 6: no PII in logs across the whole auth / settings flow (CLAUDE.md rule 11).

Logging is configured at DEBUG with the real processors (redaction included). Everything written to stdout is
then searched for the MSISDN in every usual spelling, the KYC name, the auth code and both tokens.
"""

from __future__ import annotations

import re

import httpx
import pytest
import structlog
from sqlalchemy import text

from app.shared.logging import configure_logging, get_logger
from tests._api import MSISDN, ApiRig

pytestmark = pytest.mark.slow


def _msisdn_spellings(msisdn: str) -> list[str]:
    national = msisdn[3:]  # 912345642
    return [
        msisdn,
        f"+{msisdn}",
        f"0{national}",
        f"+251 {national[0]}{national[1:3]} {national[3:6]} {national[6:]}",
        national,
    ]


async def test_auth_flow_logs_contain_no_pii(api: ApiRig, capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("DEBUG", json=True)
    capsys.readouterr()
    log = get_logger("test")
    log.debug("flow_start")

    auth_code = f"test-{MSISDN}"
    session = await api.login()
    me = await api.me(session)
    await api.consent(session)
    for method, path, body in [
        ("PATCH", "/v1/me/preferences", {"locale": "en", "showMaskedPhone": True}),
        ("PUT", "/v1/me/limits", {"dailyLimitSantim": 20_000}),
        ("PUT", "/v1/me/limits", {"dailyLimitSantim": 25_000}),
        ("POST", "/v1/me/break", {"duration": "24h"}),
    ]:
        resp = await api.client.request(method, path, json=body, headers=api.write_headers(session))
        assert resp.status_code == 200, resp.text
    first = session["refreshToken"]
    rotated = (await api.client.post("/v1/auth/refresh", json={"refreshToken": first})).json()
    assert (
        await api.client.post("/v1/auth/refresh", json={"refreshToken": first})
    ).status_code == 401  # reuse
    assert (await api.client.post("/v1/auth/telebirr", json={"authCode": "test-nope"})).status_code == 401
    assert (
        await api.client.post("/v1/auth/telebirr", json={"authCode": f"{auth_code}-minor"})
    ).status_code == 403

    class Down(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError(f"down while sending {request.content!r}", request=request)

    api.telebirr.adapter._client._transport = Down()
    assert (await api.client.post("/v1/auth/telebirr", json={"authCode": auth_code})).status_code == 502
    log.debug("flow_end")

    async with api.engine.connect() as conn:
        name = (await conn.execute(text("SELECT display_name FROM users"))).scalar_one()
    out = capsys.readouterr().out
    assert '"event": "flow_end"' in out and '"event": "auth.login"' in out  # logging really was captured
    assert '"event": "auth.refresh_rejected"' in out and "REUSE_DETECTED" in out
    secrets = [
        *_msisdn_spellings(MSISDN),
        name,
        name.split()[0] + " ",  # the first name followed by the surname
        auth_code,
        session["accessToken"],
        session["refreshToken"],
        rotated["accessToken"],
        rotated["refreshToken"],
        me["displayName"],
    ]
    for secret in secrets:
        assert secret not in out, f"PII/secret leaked into logs: {secret[:6]}…"
    assert not re.search(r"(?<!\d)9\d{8}(?!\d)", out.replace(str(me["userId"]), ""))  # any 9-digit mobile
    structlog.reset_defaults()

"""`RealTelebirr`: `TelebirrPort` for Ethio Telecom's mini-app APIs (TELEBIRR_MODE=real).

The shape is final; the endpoints and field names are not. They come from the developer portal and the
mini-app merchant onboarding pack (`docs/telebirr.md` open questions Q1–Q4). Until then the network methods
raise `TelebirrUnavailable` naming the question to answer (a clean 502, not a crash), and production can't
start in mock mode
(`app.shared.config`). Signing and notify verification are real (RSA-PSS SHA-256, `signing.py`) and tested.

TODO(docs/telebirr.md Q1): fabric token + auth-code exchange endpoint and response fields.
TODO(docs/telebirr.md Q2): create-order endpoint, request fields, bridge payload, key format.
TODO(docs/telebirr.md Q3): notify field names, signature field and retry policy (verify_notify uses the mock
                           names until then).
TODO(docs/telebirr.md Q5): settlement report format and timing.
"""

from __future__ import annotations

import uuid
from datetime import date

import httpx
from cryptography.hazmat.primitives.asymmetric import rsa

from app.adapters.telebirr.notify import verify_notify_body
from app.shared.ports import (
    CreateOrderRequest,
    NotifyEvent,
    OrderPayload,
    OrderStatus,
    SettlementReport,
    TelebirrIdentity,
    TelebirrUnavailable,
)


class RealTelebirr:
    def __init__(
        self,
        *,
        base_url: str,
        app_id: str,
        short_code: str,
        merchant_private_key: rsa.RSAPrivateKey,
        telebirr_public_key: rsa.RSAPublicKey,
        timeout_s: float = 5.0,
        transport: httpx.AsyncBaseTransport | None = None,
        max_connections: int = 100,
    ) -> None:
        self._app_id = app_id
        self._short_code = short_code
        self._private_key = merchant_private_key
        self._public_key = telebirr_public_key
        # B09b (K2-8): as many connections as the caller has calls at once, so none spends its timeout in
        # httpx's pool
        limits = httpx.Limits(max_connections=max_connections, max_keepalive_connections=max_connections)
        self._client = httpx.AsyncClient(
            base_url=base_url, timeout=timeout_s, transport=transport, limits=limits
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def exchange_auth_code(self, auth_code: str) -> TelebirrIdentity:
        raise TelebirrUnavailable("not implemented yet: answer docs/telebirr.md Q1 first")

    async def create_order(self, request: CreateOrderRequest) -> OrderPayload:
        raise TelebirrUnavailable("not implemented yet: answer docs/telebirr.md Q2 first")

    async def query_order(self, merch_order_id: uuid.UUID) -> OrderStatus:
        raise TelebirrUnavailable("not implemented yet: answer docs/telebirr.md Q2 first")

    async def fetch_settlement(self, day: date) -> SettlementReport:
        raise TelebirrUnavailable("not implemented yet: answer docs/telebirr.md Q5 first")

    def verify_notify(self, body: bytes) -> NotifyEvent:
        return verify_notify_body(body, self._public_key, self._app_id)  # TODO(docs/telebirr.md Q3)

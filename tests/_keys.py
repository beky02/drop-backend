"""Ephemeral dev keys and telebirr-mock wiring for tests (no files in tools/keys/, no sockets).

`telebirr_keys` (session) generates the same set as `make keys` into a temp dir. `mock_telebirr(...)` builds
the mock server app and a `MockTelebirr` adapter whose HTTP calls go straight into it via `ASGITransport`.
Notifies the mock sends are captured by `NotifySink` unless the test passes its own client.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Request

from app.adapters.telebirr.mock import MockTelebirr
from app.adapters.telebirr.signing import load_private_key, load_public_key
from tools.dev_keys import ensure_keys
from tools.telebirr_mock_server import create_mock_app

APP_ID = "drop-test-app"
SHORT_CODE = "000000"


@dataclass(frozen=True)
class KeySet:
    dir: Path

    @property
    def jwt_private(self) -> Path:
        return self.dir / "dev_es256.pem"

    @property
    def jwt_public(self) -> Path:
        return self.dir / "dev_es256.pub"

    @property
    def admin_private(self) -> Path:
        return self.dir / "admin_dev_es256.pem"

    @property
    def admin_public(self) -> Path:
        return self.dir / "admin_dev_es256.pub"

    @property
    def merchant_private_path(self) -> Path:
        return self.dir / "merchant_dev_private.pem"

    @property
    def telebirr_public_path(self) -> Path:
        return self.dir / "telebirr_mock_public.pem"

    def merchant_private(self) -> rsa.RSAPrivateKey:
        return load_private_key(self.dir / "merchant_dev_private.pem")

    def merchant_public(self) -> rsa.RSAPublicKey:
        return load_public_key(self.dir / "merchant_dev_public.pem")

    def telebirr_private(self) -> rsa.RSAPrivateKey:
        return load_private_key(self.dir / "telebirr_mock_private.pem")

    def telebirr_public(self) -> rsa.RSAPublicKey:
        return load_public_key(self.dir / "telebirr_mock_public.pem")


@pytest.fixture(scope="session")
def telebirr_keys(tmp_path_factory: pytest.TempPathFactory) -> Iterator[KeySet]:
    directory = tmp_path_factory.mktemp("keys")
    ensure_keys(directory)
    yield KeySet(directory)


@dataclass
class NotifySink:
    """A stand-in for our webhook (B09): records every body the mock POSTs."""

    status_code: int = 200
    received: list[dict[str, Any]] = field(default_factory=list)
    raw: list[bytes] = field(default_factory=list)

    def app(self) -> FastAPI:
        sink = FastAPI()

        @sink.post("/{path:path}")
        async def receive(path: str, request: Request) -> Any:
            body = await request.body()
            self.raw.append(body)
            self.received.append(await request.json())
            from fastapi.responses import Response

            return Response(status_code=self.status_code)

        return sink

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app()), base_url="http://sink")


@dataclass
class MockTelebirrRig:
    server: FastAPI
    adapter: MockTelebirr
    sink: NotifySink

    def server_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.server),
            base_url="http://telebirr",
            headers={"x-drop-dev": "1"},  # the mock's /simulate switches need it (B09 review X9)
        )


def mock_telebirr(
    keys: KeySet, *, transport: httpx.AsyncBaseTransport | None = None, timeout_s: float = 5.0
) -> MockTelebirrRig:
    sink = NotifySink()
    server = create_mock_app(
        telebirr_private_key=keys.telebirr_private(),
        merchant_public_key=keys.merchant_public(),
        notify_client=sink.client(),
        env="test",
    )
    adapter = MockTelebirr(
        base_url="http://telebirr",
        app_id=APP_ID,
        short_code=SHORT_CODE,
        merchant_private_key=keys.merchant_private(),
        telebirr_public_key=keys.telebirr_public(),
        timeout_s=timeout_s,
        transport=transport or httpx.ASGITransport(app=server),
    )
    return MockTelebirrRig(server, adapter, sink)

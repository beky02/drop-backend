"""Real processes over TCP (B09b smoke, B13 flood): the API (uvicorn), the telebirr mock (uvicorn) and,
if asked, the worker (arq), against the Testcontainers Postgres and Redis. Lifted from
`tests/smoke/test_reconcile_smoke.py` (B13), unchanged but for `worker=`.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx

from tests._api import CONSENT_VERSION
from tests._db import DbUrls
from tests._engine import ROOT, wait_until
from tests._keys import APP_ID, KeySet

DEV = {"X-Drop-Dev": "1"}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


@contextmanager
def processes(
    urls: DbUrls, keys: KeySet, redis_url: str, logs: Path, *, worker: bool = True
) -> Iterator[tuple[str, str]]:
    api_port, mock_port = free_port(), free_port()
    api, mock = f"http://127.0.0.1:{api_port}", f"http://127.0.0.1:{mock_port}"
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "PYTHONPATH": str(ROOT),
        "DROP_ENV": "test",
        "DATABASE_URL": urls.app,
        "DATABASE_READONLY_URL": urls.readonly,
        "REDIS_URL": redis_url,
        "JWT_PRIVATE_KEY_PATH": str(keys.jwt_private),
        "JWT_PUBLIC_KEY_PATH": str(keys.jwt_public),
        "ADMIN_JWT_PUBLIC_KEY_PATH": str(keys.admin_public),
        "TELEBIRR_MODE": "mock",
        "TELEBIRR_APP_ID": APP_ID,
        "TELEBIRR_PRIVATE_KEY_PATH": str(keys.merchant_private_path),
        "TELEBIRR_PUBLIC_KEY_PATH": str(keys.telebirr_public_path),
        "TELEBIRR_BASE_URL": mock,
        "TELEBIRR_NOTIFY_URL": f"{api}/v1/webhooks/telebirr/payment",
        "MOCK_TELEBIRR_PRIVATE_KEY_PATH": str(keys.dir / "telebirr_mock_private.pem"),
        "MOCK_MERCHANT_PUBLIC_KEY_PATH": str(keys.dir / "merchant_dev_public.pem"),
        "CONSENT_VERSION": CONSENT_VERSION,
        "LOG_JSON": "true",
        "LOG_LEVEL": "INFO",
    }
    commands = {
        "mock": [
            "-m",
            "uvicorn",
            "tools.telebirr_mock_server:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(mock_port),
        ],
        "api": ["-m", "uvicorn", "app.entrypoints.api:app", "--host", "127.0.0.1", "--port", str(api_port)],
        "worker": ["-m", "arq", "app.entrypoints.worker.WorkerSettings"],
    }
    if not worker:
        del commands["worker"]
    logs.mkdir(parents=True, exist_ok=True)
    running: list[subprocess.Popen[bytes]] = []
    try:
        for name, args in commands.items():
            with (logs / f"{name}.log").open("wb") as out:
                running.append(
                    subprocess.Popen(  # our own interpreter and modules, fixed arguments
                        [sys.executable, *args], cwd=str(logs), env=env, stdout=out, stderr=subprocess.STDOUT
                    )
                )
        yield api, mock
    finally:
        for proc in running:
            proc.terminate()
        for proc in running:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


async def until_up(api: str, mock: str) -> None:
    async with (
        httpx.AsyncClient(base_url=api, timeout=10) as client,
        httpx.AsyncClient(base_url=mock, timeout=10, headers=DEV) as telebirr,
    ):

        async def up() -> bool:
            try:
                return (await client.get("/healthz")).status_code == 200 and (
                    await telebirr.get("/healthz")
                ).status_code == 200
            except httpx.TransportError:
                return False

        await wait_until(up, within=30, interval=0.2, what="the API and the mock")


async def consented(client: httpx.AsyncClient, phone: str = "251912345642") -> dict[str, str]:
    """Signed in through the mock's auth bridge, consent given: the Authorization header."""
    login = await client.post("/v1/auth/telebirr", json={"authCode": f"test-{phone}"})
    assert login.status_code == 200, login.text
    auth = {"Authorization": f"Bearer {login.json()['accessToken']}"}
    consent = await client.post(
        "/v1/me/consent",
        json={"version": CONSENT_VERSION, "isAdult": True},
        headers={**auth, "Idempotency-Key": str(uuid.uuid4())},
    )
    assert consent.status_code == 204, consent.text
    return auth

"""B12: the processes as at launch (TDD §1.4), for the ingress, load and chaos runs.

API processes (uvicorn with the production flags), gateways, engines (a leader and standbys) and the telebirr
mock, each a subprocess of this interpreter with an environment of its own (never the repo's `.env`) and a log
file of its own in `logs`. Every process logs JSON lines; the PII scan (`tests/_logscan.py`) reads them all
after a run. `Stack.close()` stops whatever is still running, pass or fail.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from tests._api import CONSENT_VERSION
from tests._db import DbUrls
from tests._engine import wait_until
from tests._keys import APP_ID, KeySet
from tests._processes import free_port

ROOT = Path(__file__).resolve().parents[1]
# On Linux a container reaches the host through the bridge (`host-gateway`), so the processes nginx talks to
# listen on every address there; Docker Desktop (macOS) forwards to the host's loopback.
LISTEN_HOST = "127.0.0.1" if sys.platform == "darwin" else "0.0.0.0"  # noqa: S104  # nosec B104 - test-only


@dataclass
class Proc:
    name: str
    popen: subprocess.Popen[bytes]
    log: Path
    port: int | None = None
    killed: bool = False  # by the test (`kill()`): a chaos fault, not a crash

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def alive(self) -> bool:
        return self.popen.poll() is None

    def signal(self, sig: int) -> None:
        if self.alive():
            self.popen.send_signal(sig)

    def kill(self) -> None:
        """SIGKILL: no shutdown code runs; the OS closes its sockets (Postgres ends its sessions)."""
        self.killed = True
        self.signal(signal.SIGKILL)
        self.popen.wait(timeout=10)

    def lines(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for raw in self.log.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                line = json.loads(raw)
            except ValueError:
                continue
            if isinstance(line, dict):
                out.append(line)
        return out

    def logged(self, event: str) -> bool:
        return any(line.get("event") == event for line in self.lines())


@dataclass
class Stack:
    urls: DbUrls
    keys: KeySet
    redis_url: str
    logs: Path
    env: Mapping[str, str] = field(default_factory=dict)  # for every process, over the defaults
    procs: list[Proc] = field(default_factory=list)
    mock: Proc | None = None

    def common_env(self) -> dict[str, str]:
        mock_url = self.mock.url if self.mock is not None else "http://127.0.0.1:9"
        return {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
            "PYTHONPATH": str(ROOT),
            "DROP_ENV": "test",
            "DATABASE_URL": self.urls.app,
            "DATABASE_READONLY_URL": self.urls.readonly,
            "GATEWAY_DATABASE_URL": self.urls.readonly,
            "REDIS_URL": self.redis_url,
            "JWT_PRIVATE_KEY_PATH": str(self.keys.jwt_private),
            "JWT_PUBLIC_KEY_PATH": str(self.keys.jwt_public),
            "ADMIN_JWT_PUBLIC_KEY_PATH": str(self.keys.admin_public),
            "TELEBIRR_MODE": "mock",
            "TELEBIRR_APP_ID": APP_ID,
            "TELEBIRR_PRIVATE_KEY_PATH": str(self.keys.merchant_private_path),
            "TELEBIRR_PUBLIC_KEY_PATH": str(self.keys.telebirr_public_path),
            "TELEBIRR_BASE_URL": mock_url,
            "TELEBIRR_NOTIFY_URL": "http://127.0.0.1:9/v1/webhooks/telebirr/payment",
            "MOCK_TELEBIRR_PRIVATE_KEY_PATH": str(self.keys.dir / "telebirr_mock_private.pem"),
            "MOCK_MERCHANT_PUBLIC_KEY_PATH": str(self.keys.dir / "merchant_dev_public.pem"),
            "CONSENT_VERSION": CONSENT_VERSION,
            "LOG_JSON": "true",
            "LOG_LEVEL": "INFO",
            **self.env,
        }

    def _spawn(self, name: str, args: list[str], env: Mapping[str, str], port: int | None) -> Proc:
        self.logs.mkdir(parents=True, exist_ok=True)
        log = self.logs / f"{name}.log"
        with log.open("ab") as out:
            popen = subprocess.Popen(  # our own interpreter and modules, fixed arguments
                [sys.executable, *args],
                cwd=str(self.logs),  # not the repo root: a child must never read its `.env`
                env={**self.common_env(), **env},
                stdout=out,
                stderr=subprocess.STDOUT,
            )
        proc = Proc(name, popen, log, port)
        self.procs.append(proc)
        return proc

    def start_mock(self) -> Proc:
        if self.mock is None:
            port = free_port()
            args = [
                "-m",
                "uvicorn",
                "tools.telebirr_mock_server:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ]
            self.mock = self._spawn("telebirr-mock", args, {}, port)
        return self.mock

    def api(
        self, name: str = "api", *, port: int | None = None, env: Mapping[str, str] | None = None, **more: str
    ) -> Proc:
        """An API process as the Dockerfile runs it (no proxy headers, no access log, uvicorn's own log
        level), so the PII scan reads what production would log (B12 security re-review L3)."""
        env = {**(env or {}), **more}
        self.start_mock()
        port = port or free_port()
        args = [
            "-m",
            "uvicorn",
            "app.entrypoints.api:app",
            "--host",
            LISTEN_HOST,
            "--port",
            str(port),
            "--no-proxy-headers",
            "--no-access-log",
            "--backlog",
            "4096",
        ]
        return self._spawn(name, args, env, port)

    def gateway(
        self,
        name: str = "gateway",
        *,
        port: int | None = None,
        env: Mapping[str, str] | None = None,
        **more: str,
    ) -> Proc:
        """A gateway with the flags `infra/README.md` gives (no proxy headers or access log, 4 KiB) and
        uvicorn's own log level, as in production."""
        port = port or free_port()
        args = [
            "-m",
            "uvicorn",
            "app.entrypoints.gateway:app",
            "--host",
            LISTEN_HOST,
            "--port",
            str(port),
            "--no-proxy-headers",
            "--no-access-log",
            "--ws-per-message-deflate",
            "false",
            "--ws-max-size",
            "4096",
            "--backlog",
            "4096",
        ]
        defaults = {"GATEWAY_VALIDATE_OUTGOING": "false", "GATEWAY_MAX_SOCKETS": "100000"}
        return self._spawn(name, args, {**defaults, **(env or {}), **more}, port)

    def engine(self, name: str = "engine", *, env: Mapping[str, str] | None = None, **more: str) -> Proc:
        """`python -m app.entrypoints.engine` with the production defaults (a 1 s tick and standby poll, the
        relay in the leader); `env` changes them."""
        return self._spawn(name, ["-m", "app.entrypoints.engine"], {**(env or {}), **more}, None)

    async def up(self, proc: Proc, *, path: str = "/healthz", within: float = 60) -> None:
        """Until `proc` answers 200 on `path` (an engine: until it logged `engine_started`)."""

        async def ready() -> bool:
            if not proc.alive():
                raise AssertionError(f"{proc.name} exited ({proc.popen.returncode}); see {proc.log}")
            if proc.port is None:
                return proc.logged("engine_started")
            try:
                async with httpx.AsyncClient(timeout=2) as client:
                    return (await client.get(f"{proc.url}{path}")).status_code == 200
            except httpx.TransportError:
                return False

        await wait_until(ready, within=within, interval=0.1, what=f"{proc.name} to start")

    def log_files(self) -> list[Path]:
        return sorted({proc.log for proc in self.procs})

    def close(self) -> list[str]:
        """SIGTERM to each, then SIGKILL to any still running after 10 s. Returns the processes that didn't
        stop cleanly: killed for hanging, or ended by anything but an exit of 0 or the SIGTERM itself. A
        process already gone (the test killed it, or `Run.died` has it) isn't one of them."""
        running = [proc for proc in self.procs if proc.alive()]
        for proc in running:
            proc.signal(signal.SIGTERM)
        unclean: list[str] = []
        for proc in running:
            try:
                proc.popen.wait(timeout=10)
            except subprocess.TimeoutExpired:
                unclean.append(f"{proc.name}: hung on SIGTERM")
                proc.kill()
                continue
            if proc.popen.returncode not in (0, -signal.SIGTERM):
                unclean.append(f"{proc.name}: exit {proc.popen.returncode}")
        return unclean

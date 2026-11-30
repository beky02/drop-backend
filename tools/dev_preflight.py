"""`make dev`'s check before Docker starts (B27): the settings load, and each key path names a readable file.

It loads `Settings` as the processes do (the environment over `.env`), so the script and the app can't
disagree. It prints variable names and paths (a dev key path is no secret), never a key's content and never a
setting's value from a validation error (other settings hold passwords: rule 11). Exit 0 when the stack can
start, 1 if not.

`--tls` (B27c, `DEV_TLS=1 make dev`): the dev CA cert, the leaf and its key (`tools/dev_tls.py`) are readable
files, both keys are owner-only, both certs are valid now, the leaf and its key make a pair the CA signed, and
`LIVE_WS_URL` is `wss://` on `localhost` or `127.0.0.1` (where the gateway listens) and the gateway's port.

A warning (not a stop): a loopback database URL on another port than `POSTGRES_HOST_PORT` (compose publishes
Postgres there; B27's four URLs are edited by hand). It names the variable and the ports, never the URL.
"""

from __future__ import annotations

import argparse
import os
import re
import ssl
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from cryptography import x509
from dotenv import dotenv_values
from pydantic import ValidationError
from pydantic_settings import SettingsError
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from app.shared.config import Settings
from tools import dev_tls
from tools.dev_keys import KEYS_DIR

FIX = "run `make keys`, or copy the line from .env.example"
# the API and the worker refuse to start without these two
REQUIRED = ("telebirr_private_key_path", "telebirr_public_key_path")
FIX_TLS = "`uv run --frozen python -m tools.dev_tls` makes it again (`DEV_TLS=1 make dev` runs it first)"
GATEWAY_PORT = 8001  # tools/dev.sh's `--port` for the gateway
SERVED_HOSTS = ("localhost", "127.0.0.1")  # the leaf also names ::1, but uvicorn binds 127.0.0.1 only
COMPOSE_POSTGRES_PORT = "5432"  # docker-compose.yml: `${POSTGRES_HOST_PORT:-5432}`
DATABASE_URLS = ("database_url", "database_migrator_url", "database_readonly_url", "gateway_database_url")


def _shown(path: object) -> str:
    """A path as printed: never what looks like a key pasted where its path belongs (rule 11)."""
    text = str(path)
    if "\n" in text or "-----BEGIN" in text or len(text) > 1024:
        return "<not a path: it looks like key content>"
    return text


def _readable(path: Path) -> bool:
    if _shown(path) != str(path):
        return False
    try:
        return path.is_file() and os.access(path, os.R_OK)
    except OSError:  # a name too long for the filesystem, say
        return False


def _load_cert(path: Path) -> x509.Certificate | None:
    try:
        return x509.load_pem_x509_certificate(path.read_bytes())
    except (OSError, ValueError):
        return None


def tls_problems(files: dev_tls.TlsFiles, live_ws_url: str, now: datetime) -> list[str]:
    """B27c: what stops `DEV_TLS=1 make dev`. Paths and variable names only, never a file's content or the
    URL."""
    found = [
        f"{path} is not a readable file: {FIX_TLS}"
        for path in (files.ca_cert, files.leaf_cert, files.leaf_key)
        if not _readable(path)
    ]
    found += [
        f"{path} is readable by group or others (a key must be 0600): {FIX_TLS}"
        for path in (files.ca_key, files.leaf_key)
        if path.is_file() and not dev_tls.owner_only(path)
    ]
    if not found:
        certs = {path: _load_cert(path) for path in (files.ca_cert, files.leaf_cert)}
        for path, cert in certs.items():
            if cert is None:
                found.append(f"{path} is not a PEM certificate: {FIX_TLS}")
            elif not cert.not_valid_before_utc <= now < cert.not_valid_after_utc:
                found.append(f"{path} has expired or isn't valid yet: {FIX_TLS}")
        try:  # as uvicorn will load them
            ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(  # a password key fails, never prompts
                files.leaf_cert, files.leaf_key, password=lambda: b""
            )
        except (ssl.SSLError, OSError, ValueError):
            found.append(f"{files.leaf_cert} and {files.leaf_key} are not a cert and its key: {FIX_TLS}")
        ca, leaf = certs[files.ca_cert], certs[files.leaf_cert]
        if ca is not None and leaf is not None and not dev_tls.signed_by(leaf, ca):
            found.append(f"{files.leaf_cert} is not signed by {files.ca_cert}: {FIX_TLS}")
    try:  # `wss://[x]:8001` raises in either step: a bad URL, never a traceback that shows its value
        url = urlsplit(live_ws_url)
        served = url.scheme == "wss" and url.hostname in SERVED_HOSTS and url.port == GATEWAY_PORT
    except ValueError:
        served = False
    if not served:
        found.append(
            f"LIVE_WS_URL must be wss://localhost:{GATEWAY_PORT}/v1/live with DEV_TLS=1 (localhost or "
            "127.0.0.1, the gateway's port): tools/dev.sh exports it"
        )
    return found


def port_warnings(settings: Settings, host_port: str) -> list[str]:
    """A loopback database URL whose port isn't where compose publishes Postgres: names and ports only."""
    expected = host_port or COMPOSE_POSTGRES_PORT
    shown = f"POSTGRES_HOST_PORT ({expected})" if host_port else f"POSTGRES_HOST_PORT (unset: {expected})"
    found: list[str] = []
    for name in DATABASE_URLS:
        try:
            url = make_url(getattr(settings, name))
        except (ArgumentError, ValueError):
            continue  # the process that uses it says why
        port = str(url.port or COMPOSE_POSTGRES_PORT)
        if url.host in dev_tls.HOSTS and port != expected:
            found.append(f"warning: {name.upper()}'s port {port} is not {shown}")
    return found


def check(
    load: Callable[[], Settings] = Settings,
    env_file: Path = Path(".env"),
    tls: dev_tls.TlsFiles | None = None,
    now: datetime | None = None,
) -> tuple[list[str], list[str]]:
    """(problems, warnings): a problem stops `make dev`, a warning is printed only."""
    # compose reads it as the settings do: the environment over `.env` (pydantic-settings' own reader)
    port = os.environ.get("POSTGRES_HOST_PORT") or dotenv_values(env_file).get("POSTGRES_HOST_PORT") or ""
    found: list[str] = []
    port_ok = not port or re.fullmatch(r"[0-9]{1,5}", port) is not None
    if not port_ok:
        found.append("POSTGRES_HOST_PORT must be a port number (e.g. 5433)")
    try:
        settings = load()
    except SettingsError as exc:  # a list setting's value isn't JSON; only the cause would hold the value
        return [*found, str(exc)], []
    except ValidationError as exc:
        # field and message only: `str(exc)` would print each input value
        return [
            *found,
            *(f"{'.'.join(map(str, err['loc'])) or 'settings'}: {err['msg']}" for err in exc.errors()),
        ], []
    for name in Settings._KEY_PATHS:
        var = name.upper()
        path = getattr(settings, name)
        if path is None:
            if name in REQUIRED:
                found.append(f"{var} is not set: {FIX}")
        elif not _readable(path):
            found.append(f"{var}={_shown(path)} is not a readable file: {FIX}")
    if tls is not None:
        found += tls_problems(tls, settings.live_ws_url, now or datetime.now(UTC))
    return found, port_warnings(settings, port) if port_ok else []


def problems(load: Callable[[], Settings] = Settings, env_file: Path = Path(".env")) -> list[str]:
    return check(load, env_file)[0]


def main(
    load: Callable[[], Settings] = Settings, tls: dev_tls.TlsFiles | None = None, now: datetime | None = None
) -> int:
    found, warned = check(load, tls=tls, now=now)
    for line in [*warned, *found]:
        print(f"make dev: {line}", file=sys.stderr)
    return 1 if found else 0


def _cli(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tls", action="store_true", help="DEV_TLS=1: check tools/dev_tls.py's files too")
    args = parser.parse_args(argv)
    return main(tls=dev_tls.TlsFiles.in_dir(KEYS_DIR) if args.tls else None)


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv[1:]))

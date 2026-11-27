"""`make dev`'s check before Docker starts (B27): the settings load, and each key path names a readable file.

It loads `Settings` as the processes do (the environment over `.env`), so the script and the app can't
disagree. It prints variable names and paths (a dev key path is no secret), never a key's content and never a
setting's value from a validation error (other settings hold passwords: rule 11). Exit 0 when the stack can
start, 1 if not.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable
from pathlib import Path

from dotenv import dotenv_values
from pydantic import ValidationError
from pydantic_settings import SettingsError

from app.shared.config import Settings

FIX = "run `make keys`, or copy the line from .env.example"
# the API and the worker refuse to start without these two
REQUIRED = ("telebirr_private_key_path", "telebirr_public_key_path")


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


def problems(load: Callable[[], Settings] = Settings, env_file: Path = Path(".env")) -> list[str]:
    # compose reads it as the settings do: the environment over `.env` (pydantic-settings' own reader)
    port = os.environ.get("POSTGRES_HOST_PORT") or dotenv_values(env_file).get("POSTGRES_HOST_PORT") or ""
    found: list[str] = []
    if port and not re.fullmatch(r"[0-9]{1,5}", port):
        found.append("POSTGRES_HOST_PORT must be a port number (e.g. 5433)")
    try:
        settings = load()
    except SettingsError as exc:  # a list setting's value isn't JSON; only the cause would hold the value
        return [*found, str(exc)]
    except ValidationError as exc:
        # field and message only: `str(exc)` would print each input value
        return [
            *found,
            *(f"{'.'.join(map(str, err['loc'])) or 'settings'}: {err['msg']}" for err in exc.errors()),
        ]
    for name in Settings._KEY_PATHS:
        var = name.upper()
        path = getattr(settings, name)
        if path is None:
            if name in REQUIRED:
                found.append(f"{var} is not set: {FIX}")
        elif not _readable(path):
            found.append(f"{var}={_shown(path)} is not a readable file: {FIX}")
    return found


def main(load: Callable[[], Settings] = Settings) -> int:
    found = problems(load)
    for line in found:
        print(f"make dev: {line}", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())

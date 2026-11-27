"""`make dev`'s check before Docker starts (B27): the settings load, and each key path names a readable file.

It loads `Settings` as the processes do (the environment over `.env`), so the script and the app can't
disagree. It prints variable names and paths (a dev key path is no secret), never a key's content and never a
setting's value from a validation error (other settings hold passwords: rule 11). Exit 0 when the stack can
start, 1 if not.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable

from pydantic import ValidationError

from app.shared.config import Settings

FIX = "run `make keys`, or copy the line from .env.example"
# the API and the worker refuse to start without these two
REQUIRED = ("telebirr_private_key_path", "telebirr_public_key_path")


def problems(load: Callable[[], Settings] = Settings) -> list[str]:
    try:
        settings = load()
    except ValidationError as exc:
        # field and message only: `str(exc)` would print each input value
        return [f"{'.'.join(map(str, err['loc'])) or 'settings'}: {err['msg']}" for err in exc.errors()]
    found: list[str] = []
    for name in Settings._KEY_PATHS:
        var = name.upper()
        path = getattr(settings, name)
        if path is None:
            if name in REQUIRED:
                found.append(f"{var} is not set: {FIX}")
        elif not path.is_file() or not os.access(path, os.R_OK):
            found.append(f"{var}={path} is not a readable file: {FIX}")
    return found


def main(load: Callable[[], Settings] = Settings) -> int:
    found = problems(load)
    for line in found:
        print(f"make dev: {line}", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())

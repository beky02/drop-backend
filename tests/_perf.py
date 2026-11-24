"""B13a: a perf test's numbers (stub: built next)."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

RUN = uuid.uuid4().hex


def report(name: str, figures: dict[str, Any], *, key: str | None = None, build: Path | None = None) -> Path:
    raise NotImplementedError

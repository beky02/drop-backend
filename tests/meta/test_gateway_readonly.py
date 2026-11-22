"""The gateway only reads and forwards (B08 plan D14; CLAUDE.md rule 6: commit first, broadcast second).

The relay in the engine process is the only publisher, and only committed outbox rows are published. So
nothing in `app/modules/live` or the gateway entrypoint may publish to Redis or write an outbox row; the
gateway's database role (`drop_readonly`) can't write anyway (`tests/integration/test_gateway_sessions.py`).
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCES = [
    *sorted((ROOT / "app" / "modules" / "live").glob("*.py")),
    ROOT / "app" / "entrypoints" / "gateway.py",
]
FORBIDDEN = re.compile(
    r"\.publish\(|\benqueue\(|\bchecked\(|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM", re.I
)


def test_live_module_never_publishes_or_writes() -> None:
    assert len(SOURCES) > 10
    found = [
        f"{path.relative_to(ROOT)}:{n}: {line.strip()}"
        for path in SOURCES
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if FORBIDDEN.search(line) and not line.lstrip().startswith("#")
    ]
    assert found == [], found


def test_the_gateway_reads_through_its_own_read_only_url() -> None:
    source = (ROOT / "app" / "entrypoints" / "gateway.py").read_text(encoding="utf-8")
    assert "settings.gateway_database_url" in source
    assert "settings.database_url" not in source  # never the app role's URL

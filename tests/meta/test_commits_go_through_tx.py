"""B12 (money review F8): every write an API request makes commits through `app.shared.db.tx()`.

A 503 promises that the request changed nothing, and the API keeps that promise with `db.committed_here()`,
which only `tx()` sets. A commit anywhere else (`.commit()`, `.begin()` as a context, AUTOCOMMIT) would be
invisible to it. So outside `app/shared/db.py` each such call is one of the uses below, each with its reason;
a savepoint (`begin_nested()`) lives inside a `tx()` and is fine.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CALL = re.compile(r"\.commit\(\)|\.begin\(\)|AUTOCOMMIT")
ALLOWED = {
    ("app/entrypoints/engine.py", ".commit()"): "the engine's leader-lock session, not a request",
    ("app/entrypoints/worker.py", ".commit()"): "the worker's lock session, not a request",
    ("app/modules/notifications/service.py", ".begin()"): "the notification worker's cursor, not a request",
    ("app/modules/topups/webhooks.py", "AUTOCOMMIT"): "one read outside any transaction (`_peek`)",
}


def _uses() -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for path in sorted((ROOT / "app").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel == "app/shared/db.py":
            continue
        for match in CALL.finditer(path.read_text(encoding="utf-8")):
            found.add((rel, match.group(0)))
    return found


def test_no_commit_outside_tx_but_the_listed_ones() -> None:
    unexpected = sorted(_uses() - ALLOWED.keys())
    assert not unexpected, (
        f"commits outside app.shared.db.tx(): {unexpected}. `committed_here()` wouldn't see them, so a later "
        "503 could claim nothing changed: write through tx(), or list the use here with its reason"
    )


def test_every_listed_use_still_exists() -> None:
    assert sorted(ALLOWED.keys() - _uses()) == [], "a listed use is gone: take it off the list"

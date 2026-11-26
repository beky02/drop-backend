"""B18a, paid bids only (request 018, O36), without a database: no path grants a token (criterion 3), and no
app code reads or writes `free_tokens` but the invariants, which check its history (criterion 4)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

from app.entrypoints.worker import WorkerSettings
from app.modules.flags.interface import FlagKey

APP: Final = Path(__file__).resolve().parents[2] / "app"
# SQL that touches the table: FROM / JOIN / INTO / UPDATE free_tokens
TOUCHES: Final = re.compile(r"\b(?:FROM|JOIN|INTO|UPDATE)\s+(?:public\.)?free_tokens\b", re.IGNORECASE)
HISTORY_ONLY: Final = {"modules/invariants/service.py"}


def test_worker_has_no_grant_job() -> None:
    names = {getattr(f, "__name__", str(f)) for f in WorkerSettings.functions}
    crons = {c.name for c in WorkerSettings.cron_jobs}
    assert not {n for n in names | crons if "token" in n.lower()}, (names, crons)


def test_the_flag_is_not_a_key() -> None:
    assert "FREE_TOKENS_ENABLED" not in {k.value for k in FlagKey}


def test_nothing_reads_free_tokens() -> None:
    touching = {
        str(path.relative_to(APP))
        for path in APP.rglob("*.py")
        if TOUCHES.search(path.read_text(encoding="utf-8"))
    }
    assert touching == HISTORY_ONLY
    assert not (APP / "modules" / "free_tokens").exists()

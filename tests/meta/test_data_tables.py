"""B13f (D2 = B, the owner, 26 Nov 2026): a change that only adds or removes a `DATA_TABLES` name runs the
migration tests and the tests naming those tables, not every DB test. So `DATA_TABLES` must be every table the
migrations create but the ones the cleanup reseeds: a missing line would leave rows between tests that only
the tests naming that table see, and the narrower selection wouldn't run every DB test to notice. Fast:
sources only, no database."""

from __future__ import annotations

import inspect
import re
from pathlib import Path

from tests import _db
from tools import selection as s


def _migrations() -> s.Tree:
    sources = {
        str(path.relative_to(s.ROOT)): path.read_text(encoding="utf-8")
        for path in sorted((s.ROOT / "migrations" / "versions").glob("*.py"))
    }
    return s.Tree(imports={}, slow={}, perf=(), sources=sources)


def test_data_tables_is_every_created_table_but_the_reseeded() -> None:
    assert s.data_tables_check(_db.DATA_TABLES, _migrations()) == []


def test_the_cleanup_reseeds_exactly_the_reseeded_tables() -> None:
    """`RESEEDED` is what `admin_truncate` deletes and reseeds, so the check can't drift from the cleanup."""
    deleted = set(re.findall(r"DELETE FROM (\w+)", inspect.getsource(_db.admin_truncate)))
    assert deleted == s.RESEEDED


def test_the_selection_reads_data_tables_as_the_cleanup_runs_it() -> None:
    """The `DATA_TABLES`-only rule compares the names as the source spells them: they must be what the
    `TRUNCATE` runs (or unreadable, which keeps B13e's wider rule)."""
    source = Path(_db.__file__).read_text(encoding="utf-8")
    names = s.data_table_names(source)
    assert names is None or names == frozenset(_db.DATA_TABLES)
    path = Path(_db.__file__).relative_to(s.ROOT)
    assert s.DATA_TABLES_AT[0] == path.as_posix()
    assert s.DATA_TABLES_AT[1] == "DATA_TABLES"
    assert hasattr(_db, s.CLEANUP)

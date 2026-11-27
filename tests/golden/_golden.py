"""Load contracts/golden/*.csv for parametrized tests.

Each file starts with one `# …` comment line (the generator's parameters), then a CSV header and rows.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

import pytest

from app.core.clock import Phase

GOLDEN = Path(__file__).resolve().parents[2] / "contracts" / "golden"
# hash_chain_cases.csv: its drop keeps the four phases it was hashed with (gen_golden HASH_CASE_PHASES):
# B26a's Last call joined the defaults, not this file (ADR-020 §2: genesis hashes stay as they are).
HASH_CASE_PHASES: tuple[Phase, ...] = (Phase(0, 300), Phase(1200, 180), Phase(2100, 60), Phase(2700, 30))


def _lines(name: str) -> list[str]:
    return (GOLDEN / name).read_text(encoding="utf-8").splitlines()


def header_comment(name: str) -> str:
    first = _lines(name)[0]
    assert first.startswith("# "), f"{name}: expected a '# …' comment on line 1"
    return first[2:]


def comment_value(name: str, key: str) -> str:
    """`key=value` from the header comment, e.g. drop_id=… in hash_chain_cases.csv."""
    m = re.search(rf"(?:^|\s){re.escape(key)}=([^\s;]+)", header_comment(name))
    assert m, f"{name}: {key}= not found in header comment"
    return m.group(1)


def rows(name: str) -> list[dict[str, str]]:
    lines = _lines(name)
    body = lines[1:] if lines and lines[0].startswith("#") else lines  # only line 1 is a comment
    return list(csv.DictReader(body))


def params(name: str, id_column: str) -> list[pytest.ParameterSet]:
    """One pytest param per CSV row, id'd by `id_column`."""
    return [pytest.param(r, id=r[id_column]) for r in rows(name)]

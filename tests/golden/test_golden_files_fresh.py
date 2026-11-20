"""contracts/golden/*.csv must be exactly what tools/gen_golden.py produces (never hand-edited)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

GOLDEN = Path(__file__).resolve().parents[2] / "contracts" / "golden"
GENERATOR = Path(__file__).resolve().parents[2] / "tools" / "gen_golden.py"


def test_golden_files_fresh(tmp_path: Path) -> None:
    out = tmp_path / "golden"
    subprocess.run([sys.executable, "-I", str(GENERATOR), "--out", str(out)], check=True, capture_output=True)

    committed = sorted(p.name for p in GOLDEN.glob("*.csv"))
    generated = sorted(p.name for p in out.glob("*.csv"))
    assert generated == committed, "generator and contracts/golden list different files"
    stale = [n for n in committed if (GOLDEN / n).read_bytes() != (out / n).read_bytes()]
    assert stale == [], f"stale or hand-edited golden files (run `make golden`): {stale}"

"""B11 review: the standalone verifier's arguments and output (in process; the subprocess runs are in
tests/integration/test_public_log_api.py and tests/meta/test_verifier_standalone.py)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.golden._golden import GOLDEN, comment_value, rows
from tools import verify_daily_root, verify_hash_chain

NAME = "hash_chain_cases.csv"
DROP, START = comment_value(NAME, "drop_id"), comment_value(NAME, "start_at")
LADDER, PHASES = "200,300,500,800,1000,1500,2000,2500,3000,4000", "[[0,300],[1200,180],[2100,60],[2700,30]]"
FINAL = rows(NAME)[-1]["expected_hash"]
LOG = str(GOLDEN / NAME)
TERMS = ["--drop", DROP, "--start", START, "--ladder", LADDER, "--phases", PHASES]


def test_without_final_ok_is_not_anchored(capsys: pytest.CaptureFixture[str]) -> None:
    assert verify_hash_chain.main([LOG, *TERMS]) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"OK 3 bids, final {FINAL} (not anchored")
    assert verify_hash_chain.main([LOG, *TERMS, "--final", FINAL]) == 0
    assert capsys.readouterr().out.strip() == f"OK 3 bids, final {FINAL}"


def test_terms_from_a_saved_drop_detail(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    detail = {
        "id": DROP,
        "startAt": START,
        "ladderSantim": [int(f) for f in LADDER.split(",")],
        "phases": [{"fromS": f, "resetS": r} for f, r in json.loads(PHASES)],
        "status": "AWARDED",  # the rest of the body is ignored
    }
    (tmp_path / "drop.json").write_text(json.dumps(detail), encoding="utf-8")
    assert verify_hash_chain.main([LOG, "--terms", str(tmp_path / "drop.json"), "--final", FINAL]) == 0
    assert capsys.readouterr().out.strip() == f"OK 3 bids, final {FINAL}"


@pytest.mark.parametrize(
    "args",
    [
        ["--terms", "x.json", "--drop", DROP],
        ["--drop", DROP],
        ["--terms", "missing.json"],
        [*TERMS[:-1], "[" * 100_000],
        [*TERMS[:-1], "[[0," + "9" * 5000 + "]]"],
        [*TERMS[:5], "200," + "9" * 5000, *TERMS[6:]],
    ],
    ids=["both", "partial", "missing-terms", "deep-phases", "huge-phases", "huge-ladder"],
)
def test_bad_arguments_exit_2(args: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert verify_hash_chain.main([LOG, *args]) == 2
    assert "bad arguments" in capsys.readouterr().err


def test_hostile_rows_fail_cleanly(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    lines = (GOLDEN / NAME).read_text(encoding="utf-8").splitlines()
    lines[3] = lines[3].replace(",1,", "," + "1" * 5000 + ",", 1)  # bid 1's bid_number
    (tmp_path / "log.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert verify_hash_chain.main([str(tmp_path / "log.csv"), *TERMS]) == 1
    assert capsys.readouterr().out.startswith("FAIL row 1: bid_number")


@pytest.mark.parametrize(
    "body", ["[" * 100_000, '{"date": 1' + "0" * 5000 + "}", "\ud800"], ids=["deep", "huge", "bad"]
)
def test_daily_root_tool_fails_cleanly(tmp_path: Path, body: str, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "root.json").write_text(body, encoding="utf-8", errors="surrogatepass")
    assert verify_daily_root.main([str(tmp_path / "root.json")]) == 1
    assert capsys.readouterr().out.startswith("FAIL")

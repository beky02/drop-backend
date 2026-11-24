"""B11: the standalone verifier accepts contracts/golden/hash_chain_cases.csv as it is (its `#` line and its
`expected_hash` column), so anyone can check the tool against the shared cases."""

from __future__ import annotations

from pathlib import Path

from tests._public_log import VERIFY_CHAIN, run_tool
from tests.golden._golden import GOLDEN, comment_value, rows
from tools import verify_hash_chain as tool

NAME = "hash_chain_cases.csv"
ARGS = [
    "--drop", comment_value(NAME, "drop_id"),
    "--start", comment_value(NAME, "start_at"),
    "--ladder", "200,300,500,800,1000,1500,2000,2500,3000,4000",
    "--phases", "[[0,300],[1200,180],[2100,60],[2700,30]]",
]  # fmt: skip


def test_tool_verifies_the_golden_chain(tmp_path: Path) -> None:
    (tmp_path / NAME).write_bytes((GOLDEN / NAME).read_bytes())
    final = rows(NAME)[-1]["expected_hash"]
    proc = run_tool(VERIFY_CHAIN, tmp_path, [NAME, *ARGS, "--final", final])
    assert (proc.returncode, proc.stdout.strip()) == (0, f"OK 3 bids, final {final}")


def test_tool_refuses_a_wrong_final(tmp_path: Path) -> None:
    (tmp_path / NAME).write_bytes((GOLDEN / NAME).read_bytes())
    proc = run_tool(VERIFY_CHAIN, tmp_path, [NAME, *ARGS, "--final", "0" * 64])
    assert proc.returncode == 1 and proc.stdout.startswith("FAIL row 3:")


def test_in_process_matches() -> None:
    terms = tool.parse_terms(ARGS[1], ARGS[3], ARGS[5], ARGS[7])
    result = tool.verify(tool.read_rows(str(GOLDEN / NAME)), terms)
    assert (result.ok, result.bids, result.final_hash) == (True, 3, rows(NAME)[-1]["expected_hash"])

"""`core.hashchain.verify_chain` (B11): a drop's whole chain from its frozen terms, row by row, with the first
failure named. The publisher, the nightly invariant and the public verifier apply the same rules."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from app.core.clock import Phase
from app.core.fees import DEFAULT_LADDER_SANTIM
from app.core.hashchain import ChainCheck, ChainRow, h0, hn, verify_chain
from tests.golden._golden import HASH_CASE_PHASES, comment_value, rows

GOLDEN = "hash_chain_cases.csv"
DROP = comment_value(GOLDEN, "drop_id")
START = comment_value(GOLDEN, "start_at")
GENESIS = h0(DROP, START, DEFAULT_LADDER_SANTIM, HASH_CASE_PHASES)


def golden_rows() -> list[ChainRow]:
    return [
        ChainRow(
            seq=int(r["seq"]),
            handle=r["handle"],
            bid_number=int(r["bid_number"]),
            accepted_at=r["accepted_at"],
            prev_hash=r["prev_hash"],
            hash=r["expected_hash"],
        )
        for r in rows(GOLDEN)
        if r["seq"] != "0"
    ]


def check(chain: list[ChainRow], genesis: str = GENESIS, **terms: Any) -> ChainCheck:
    args: dict[str, Any] = {
        "drop_id": DROP,
        "start_at_iso": START,
        "ladder_santim": DEFAULT_LADDER_SANTIM,
        "phases": HASH_CASE_PHASES,
        "genesis_hash": genesis,
        "rows": chain,
    }
    args.update(terms)
    return verify_chain(**args)


def rehash(chain: list[ChainRow], start: int) -> list[ChainRow]:
    """Recompute every link from `start` on (an edit that a forger carries forward)."""
    out = list(chain)
    prev = GENESIS if start == 0 else out[start - 1].hash
    for i in range(start, len(out)):
        r = dataclasses.replace(out[i], prev_hash=prev)
        r = dataclasses.replace(r, hash=hn(prev, DROP, r.seq, r.handle, r.bid_number, r.accepted_at))
        out[i] = r
        prev = r.hash
    return out


def test_golden_chain_verifies() -> None:
    result = check(golden_rows())
    assert result.ok
    assert result.final_hash == rows(GOLDEN)[-1]["expected_hash"]
    assert (result.bad_seq, result.reason) == (None, None)


def test_no_bids_final_is_genesis() -> None:
    result = check([])
    assert result.ok
    assert result.final_hash == GENESIS


def test_genesis_must_match_the_terms() -> None:
    result = check(golden_rows(), genesis="0" * 64)
    assert (result.ok, result.bad_seq, result.final_hash) == (False, 0, None)
    assert result.reason is not None and "genesis" in result.reason


@pytest.mark.parametrize(
    "terms",
    [
        {"drop_id": "0192f3a0-0000-7000-8000-000000000002"},
        {"start_at_iso": "2026-12-01T17:00:00.001Z"},
        {"ladder_santim": DEFAULT_LADDER_SANTIM[:9]},
        {"phases": (*HASH_CASE_PHASES[:3], Phase(2700, 31))},
    ],
    ids=["drop", "start", "ladder", "phases"],
)
def test_wrong_terms_fail_at_genesis(terms: dict[str, Any]) -> None:
    result = check(golden_rows(), **terms)
    assert (result.ok, result.bad_seq) == (False, 0)


@pytest.mark.parametrize(
    "terms",
    [
        {"drop_id": "0192F3A0-0000-7000-8000-000000000001"},
        {"start_at_iso": "2026-12-01T17:00:00Z"},
        {"ladder_santim": ()},
        {"phases": ()},
    ],
    ids=["upper-drop", "no-ms", "empty-ladder", "no-phases"],
)
def test_invalid_terms_fail_at_genesis(terms: dict[str, Any]) -> None:
    result = check(golden_rows(), **terms)
    assert (result.ok, result.bad_seq) == (False, 0)
    assert result.reason is not None and result.reason.startswith("terms")


def test_bad_genesis_text_fails() -> None:
    result = check(golden_rows(), genesis=GENESIS.upper())
    assert (result.ok, result.bad_seq) == (False, 0)


@pytest.mark.parametrize(
    ("index", "change", "reason"),
    [
        (0, {"seq": 2}, "seq"),
        (1, {"seq": 1}, "seq"),
        (2, {"seq": 5}, "seq"),
        (1, {"prev_hash": "0" * 64}, "prev_hash"),
        (1, {"hash": "f" * 64}, "hash"),
        (0, {"handle": "Abel_78"}, "hash"),
        (2, {"bid_number": 3}, "hash"),
        (1, {"accepted_at": "2026-12-01T17:01:03.002Z"}, "hash"),
        (1, {"handle": "Meron|19"}, "invalid"),
        (1, {"handle": "Meron 19"}, "invalid"),
        (1, {"bid_number": 11}, "invalid"),
        (1, {"accepted_at": "2026-12-01T17:01:03Z"}, "invalid"),
        (1, {"prev_hash": GENESIS.upper()}, "prev_hash"),
    ],
)
def test_each_edit_is_reported(index: int, change: dict[str, object], reason: str) -> None:
    chain = golden_rows()
    chain[index] = dataclasses.replace(chain[index], **change)  # type: ignore[arg-type]
    result = check(chain)
    assert (result.ok, result.final_hash) == (False, None)
    assert result.bad_seq == index + 1
    assert result.reason is not None and reason in result.reason


def test_time_going_back_fails_even_when_rehashed() -> None:
    chain = golden_rows()
    chain[2] = dataclasses.replace(chain[2], accepted_at="2026-12-01T17:01:03.000Z")  # before bid 2
    result = check(rehash(chain, 2))
    assert (result.ok, result.bad_seq) == (False, 3)
    assert result.reason is not None and "accepted_at" in result.reason


def test_equal_times_are_fine() -> None:
    """B15: after a step back of the database clock, bids carry the previous bid's millisecond."""
    chain = golden_rows()
    chain[2] = dataclasses.replace(chain[2], accepted_at=chain[1].accepted_at)
    assert check(rehash(chain, 2)).ok


def test_rehashed_edit_still_fails_against_the_genesis() -> None:
    """A forger who recomputes everything after an edit can't move the genesis: a dropped first bid shows."""
    chain = rehash(golden_rows()[1:], 0)
    result = check(chain)
    assert (result.ok, result.bad_seq) == (False, 1)
    assert result.reason is not None and "seq" in result.reason


@pytest.mark.parametrize("cut", ["delete", "swap", "duplicate"])
def test_row_order_edits_fail(cut: str) -> None:
    chain = golden_rows()
    if cut == "delete":
        del chain[1]
    elif cut == "swap":
        chain[0], chain[1] = chain[1], chain[0]
    else:
        chain.insert(1, chain[0])
    assert not check(chain).ok


def test_a_handle_bids_1_2_3_even_when_rehashed() -> None:
    """Security review S7: two bid 1s for one handle, or a skipped number, fail though every hash
    recomputes."""
    chain = golden_rows()
    chain[2] = dataclasses.replace(chain[2], bid_number=1)  # Abel_77's second bid called 1 again
    result = check(rehash(chain, 2))
    assert (result.ok, result.bad_seq) == (False, 3)
    assert result.reason is not None and "next one" in result.reason
    first = dataclasses.replace(golden_rows()[0], bid_number=2)  # a first bid called 2
    result = check(rehash([first], 0))
    assert (result.ok, result.bad_seq) == (False, 1)


def test_eleven_bids_of_one_handle_fail() -> None:
    rows: list[ChainRow] = []
    for n in range(1, 12):
        rows.append(ChainRow(n, "Abel_77", min(n, 10), f"2026-12-01T17:00:{n:02d}.000Z", "", ""))
    rows[10] = dataclasses.replace(rows[10], bid_number=10)
    result = check(rehash(rows, 0))
    assert (result.ok, result.bad_seq) == (False, 11)


def test_a_bid_before_the_start_fails_even_when_rehashed() -> None:
    chain = golden_rows()
    chain[0] = dataclasses.replace(chain[0], accepted_at="2026-12-01T16:59:59.999Z")
    result = check(rehash(chain, 0))
    assert (result.ok, result.bad_seq) == (False, 1)
    assert result.reason is not None and "start" in result.reason
    at_start = dataclasses.replace(golden_rows()[0], accepted_at=START)
    assert check(rehash([at_start, *golden_rows()[1:]], 0)).ok

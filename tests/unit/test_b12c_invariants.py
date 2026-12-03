"""B12c part A: the two invariants' rules without a database.

- `_deadline_now` (kind `deadline_not_last_bid`, B12 concurrency review L6): the deadline a drop with bids
  holds now, from its last bid and the resumes placed after it (B21i's placement). Random honest histories are
  in `tests/property/test_b21d_bid_chain_props.py::test_the_deadline_now_is_the_true_one`; the database runs
  in `tests/integration/test_invariants.py` (B12c's section).
- `spend_counter_mismatch` (B12 money review F6): only the refunds `wallet.refund_spend` books free a spend's
  limit room (plan D1), so its SQL names exactly `wallet.SPEND_REFUNDS`' refund types.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from app.modules.invariants.interface import SQL_CHECKS
from app.modules.invariants.service import Resume, _deadline_now
from app.modules.wallet.interface import SPEND_REFUNDS, SPEND_TYPES, LedgerType

T = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)  # the last bid's accepted_at
S = timedelta(seconds=1)
LAST = T + 300 * S  # its deadline_after


def test_no_resume_after_the_last_bid_keeps_its_deadline() -> None:
    assert _deadline_now(LAST, T, (), last_seq=6) == LAST


def test_a_resume_placed_after_the_last_bid_sets_the_deadline() -> None:
    """B21f's rows: `lastSeq` = the drop's `last_seq`, at or after the bid (its own millisecond included)."""
    assert _deadline_now(LAST, T, [Resume(T + 60 * S, T + 900 * S, 6, 0)], last_seq=6) == T + 900 * S
    assert _deadline_now(LAST, T, [Resume(T, T + 900 * S, 6, 0)], last_seq=6) == T + 900 * S


def test_a_resume_before_the_last_bid_adds_nothing() -> None:
    """Placed before it (`lastSeq` 5), even at a later time than the bid: it was the last bid's to beat."""
    assert _deadline_now(LAST, T, [Resume(T - 60 * S, T + 200 * S, 5, 0)], last_seq=6) == LAST
    assert _deadline_now(LAST, T, [Resume(T + 60 * S, T + 900 * S, 5, 0)], last_seq=6) == LAST


def test_a_resume_whose_time_disagrees_with_its_place_adds_nothing() -> None:
    """B21i: `lastSeq` = 6 but before bid 6's time: it extends nothing: a real one is flagged."""
    assert _deadline_now(LAST, T, [Resume(T - S, T + 900 * S, 6, 0)], last_seq=6) == LAST


def test_rows_from_before_b21f_are_placed_by_time() -> None:
    assert _deadline_now(LAST, T, [Resume(T + 60 * S, T + 900 * S, None, 0)], last_seq=6) == T + 900 * S
    assert _deadline_now(LAST, T, [Resume(T - S, T + 900 * S, None, 0)], last_seq=6) == LAST


def test_a_resume_in_the_last_bids_millisecond_before_it_adds_nothing() -> None:
    """Before B21f, by time alone: a resume in the bid's own millisecond may have preceded it. Then its
    deadline is at most the bid's `deadline_after` (a bid never shortens the clock), so the larger is the
    bid's."""
    assert _deadline_now(LAST, T, [Resume(T, T + 200 * S, None, 0)], last_seq=6) == LAST


def test_several_resumes_after_the_last_bid_the_last_one_counts() -> None:
    resumes = [Resume(T + 60 * S, T + 600 * S, 6, 0), Resume(T + 400 * S, T + 1200 * S, 6, 0)]
    assert _deadline_now(LAST, T, resumes, last_seq=6) == T + 1200 * S


def test_the_refunds_that_free_a_spend_are_refund_spends() -> None:
    """Plan D1: a DISPUTE_REFUND leaves its spend counted, as `refund_spend` gives no room back for it. The
    task that books dispute refunds changes `SPEND_REFUNDS` (or the give-back) and this invariant together."""
    sql = SQL_CHECKS["spend_counter_mismatch"][1]
    listed = re.findall(r"r\.type IN \(([^)]*)\)", sql)
    assert len(listed) == 1
    types = {t.strip().strip("'") for t in listed[0].split(",")}
    assert types == {str(t) for t in SPEND_REFUNDS}
    assert str(LedgerType.DISPUTE_REFUND) not in types
    assert SQL_CHECKS["spend_counter_mismatch"][0] == "error"


def test_the_charges_counted_are_the_spends() -> None:
    """Concurrency-clock review NIT 4: the SQL counts exactly the debits `wallet.spend` charges to the limits
    (`SPEND_TYPES`), so a new spend type points here first."""
    sql = SQL_CHECKS["spend_counter_mismatch"][1]
    assert set(re.findall(r"e\.type = '([A-Z_]+)'", sql)) == {str(t) for t in SPEND_TYPES}

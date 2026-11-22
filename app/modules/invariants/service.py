"""Ledger, projection and hash-chain invariants (TDD §4 "Invariants checked nightly", plus B03 additions).

Read-only. Run it inside `snapshot(engine)` (REPEATABLE READ, READ ONLY), ideally as `drop_readonly`, so
every check sees one consistent state even while bids are being accepted.

Violations carry kinds, counts and internal ids only (uuids of users, drops, bids, ledger rows): never
MSISDNs, names or payloads (rule 11).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.hashchain import hn, iso_ms
from app.modules.audit.interface import verify_chain
from app.shared.logging import get_logger

Severity = Literal["error", "warning"]
SAMPLE_SIZE: Final = 10

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Violation:
    kind: str
    severity: Severity
    count: int
    sample_ids: tuple[str, ...]


# kind → (severity, SQL returning one text id per offending entity)
SQL_CHECKS: Final[dict[str, tuple[Severity, str]]] = {
    # TDD: the sum of each user's ledger equals their wallet balance
    "wallet_ledger_mismatch": (
        "error",
        """
        WITH l AS (SELECT user_id, sum(amount_santim) AS s FROM ledger_entries GROUP BY user_id)
        SELECT coalesce(w.user_id, l.user_id)::text FROM wallets w FULL JOIN l ON l.user_id = w.user_id
        WHERE coalesce(w.balance_santim, 0) <> coalesce(l.s, 0)
        """,
    ),
    # entries are numbered 1..n by wallet_version (n = wallets.version) and each starts where the previous one
    # ended (the first at 0): no missing, inserted or edited rows. Ordered by version, not the wall clock.
    "ledger_chain_gap": (
        "error",
        """
        SELECT DISTINCT user_id::text FROM (
          SELECT user_id, wallet_version AS v, balance_before_santim AS b,
                 lag(balance_after_santim) OVER w AS prev, row_number() OVER w AS rn
          FROM ledger_entries WINDOW w AS (PARTITION BY user_id ORDER BY wallet_version)) x
        WHERE b <> coalesce(prev, 0) OR v <> rn
        UNION
        SELECT coalesce(w.user_id, l.user_id)::text FROM wallets w
        FULL JOIN (SELECT user_id, max(wallet_version) AS v FROM ledger_entries GROUP BY user_id) l
          ON l.user_id = w.user_id
        WHERE coalesce(w.version, 0) <> coalesce(l.v, 0)
        """,
    ),
    # TDD: registrations.bids_used equals the count of their bids
    "bids_used_mismatch": (
        "error",
        """
        SELECT r.drop_id::text || ':' || r.user_id::text FROM registrations r
        LEFT JOIN (SELECT drop_id, user_id, count(*) AS c FROM bids GROUP BY drop_id, user_id) b
          ON b.drop_id = r.drop_id AND b.user_id = r.user_id
        WHERE r.bids_used <> coalesce(b.c, 0)
        """,
    ),
    "bid_without_registration": (
        "error",
        """
        SELECT b.id::text FROM bids b
        LEFT JOIN registrations r ON r.drop_id = b.drop_id AND r.user_id = b.user_id
        WHERE r.drop_id IS NULL
        """,
    ),
    # TDD: awards.winning_bid_id is the bid with max(seq) in that drop (and its bidder is the winner)
    "award_winner_wrong": (
        "error",
        """
        SELECT a.drop_id::text FROM awards a
        LEFT JOIN LATERAL (SELECT id, user_id FROM bids b WHERE b.drop_id = a.drop_id
                           ORDER BY seq DESC LIMIT 1) w ON true
        WHERE w.id IS DISTINCT FROM a.winning_bid_id OR w.user_id IS DISTINCT FROM a.winner_user_id
        """,
    ),
    # TDD: every BID_DEBIT has exactly one bid (UNIQUE(bids.ledger_entry_id) gives "at most one")
    "bid_debit_link": (
        "error",
        """
        SELECT l.id::text FROM ledger_entries l LEFT JOIN bids b ON b.ledger_entry_id = l.id
        WHERE l.type = 'BID_DEBIT'
          AND (b.id IS NULL OR b.user_id <> l.user_id OR l.amount_santim <> -b.fee_santim
               OR l.ref_type <> 'BID' OR l.ref_id <> b.id)
        UNION ALL
        SELECT b.id::text FROM bids b JOIN ledger_entries l ON l.id = b.ledger_entry_id
        WHERE l.type <> 'BID_DEBIT'
        """,
    ),
    # every ENTRY_FEE_DEBIT belongs to exactly one registration (a paid registration can't vanish), and a
    # registration is REFUNDED exactly when its entry fee has an ENTRY_FEE_REFUND
    "entry_fee_orphan": (
        "error",
        """
        SELECT l.id::text FROM ledger_entries l
        LEFT JOIN registrations r ON r.entry_ledger_entry_id = l.id
        WHERE l.type = 'ENTRY_FEE_DEBIT' AND r.drop_id IS NULL
        UNION ALL
        SELECT r.drop_id::text || ':' || r.user_id::text FROM registrations r
        LEFT JOIN ledger_entries f ON f.reverses_entry_id = r.entry_ledger_entry_id
                                  AND f.type = 'ENTRY_FEE_REFUND'
        WHERE r.entry_ledger_entry_id IS NOT NULL AND (r.status = 'REFUNDED') <> (f.id IS NOT NULL)
        """,
    ),
    # a refund gives back exactly its debit, to the same user, from a matching debit type; a spend refund
    # (B07) also carries its debit's ref, so it names the same drop or bid
    "reversal_mismatch": (
        "error",
        """
        SELECT r.id::text FROM ledger_entries r JOIN ledger_entries o ON o.id = r.reverses_entry_id
        WHERE r.user_id <> o.user_id OR r.amount_santim <> -o.amount_santim
           OR (r.type IN ('ENTRY_FEE_REFUND', 'DROP_CANCEL_REFUND')
               AND (r.ref_type <> o.ref_type OR r.ref_id <> o.ref_id))
           OR NOT ((r.type = 'ENTRY_FEE_REFUND' AND o.type = 'ENTRY_FEE_DEBIT')
                OR (r.type = 'DROP_CANCEL_REFUND' AND o.type = 'BID_DEBIT')
                OR (r.type = 'DISPUTE_REFUND' AND o.type IN ('BID_DEBIT','ENTRY_FEE_DEBIT'))
                OR (r.type = 'RETURN_REVERSAL' AND o.type = 'RETURN_TO_TELEBIRR_DEBIT'))
        """,
    ),
    # a paid bid's fee is the ladder fee for its bid number (no overcharging)
    "bid_fee_wrong": (
        "error",
        """
        SELECT b.id::text FROM bids b JOIN drops d ON d.id = b.drop_id
        WHERE b.fee_santim IS DISTINCT FROM d.fee_ladder_santim[b.bid_number]
        """,
    ),
    # registrations.spent_santim = the sum of that user's BALANCE bid fees in the drop (entry fee excluded;
    # the contract's spentSantim is entry_fee_santim + spent_santim)
    "registration_spent_mismatch": (
        "error",
        """
        SELECT r.drop_id::text || ':' || r.user_id::text FROM registrations r
        LEFT JOIN (SELECT drop_id, user_id, sum(fee_santim) AS s FROM bids WHERE paid_with = 'BALANCE'
                   GROUP BY drop_id, user_id) b ON b.drop_id = r.drop_id AND b.user_id = r.user_id
        WHERE r.spent_santim <> coalesce(b.s, 0)
        """,
    ),
    # B05 (money review M1): an ACTIVE registration paid the drop's entry fee, no more, no less (an unpaid
    # registration on a paid drop shows up here too)
    "entry_fee_wrong": (
        "error",
        """
        SELECT r.drop_id::text || ':' || r.user_id::text FROM registrations r JOIN drops d ON d.id = r.drop_id
        WHERE r.status = 'ACTIVE' AND r.entry_fee_santim <> d.entry_fee_santim
        """,
    ),
    "entry_fee_link": (
        "error",
        """
        SELECT r.drop_id::text || ':' || r.user_id::text FROM registrations r
        JOIN ledger_entries l ON l.id = r.entry_ledger_entry_id
        WHERE l.type <> 'ENTRY_FEE_DEBIT' OR l.user_id <> r.user_id
           OR l.amount_santim <> -r.entry_fee_santim OR l.ref_type <> 'REGISTRATION' OR l.ref_id <> r.drop_id
        """,
    ),
    # the drops projection points at its last bid
    "drop_head_mismatch": (
        "error",
        """
        SELECT d.id::text FROM drops d
        LEFT JOIN LATERAL (SELECT seq, hash, user_id FROM bids b WHERE b.drop_id = d.id
                           ORDER BY seq DESC LIMIT 1) t ON true
        WHERE d.last_seq <> coalesce(t.seq, 0)
           OR d.last_bid_hash IS DISTINCT FROM t.hash
           OR d.leader_user_id IS DISTINCT FROM t.user_id
        """,
    ),
    # B06 (money review L5): a used token belongs to a FREE_TOKEN bid of its owner, and a token bid's token is
    # the bidder's and names that bid
    "free_token_link": (
        "error",
        """
        SELECT t.id::text FROM free_tokens t LEFT JOIN bids b ON b.id = t.used_bid_id
        WHERE t.used_bid_id IS NOT NULL
          AND (b.id IS NULL OR b.user_id <> t.user_id OR b.paid_with <> 'FREE_TOKEN'
               OR b.free_token_id IS DISTINCT FROM t.id)
        UNION ALL
        SELECT b.id::text FROM bids b JOIN free_tokens t ON t.id = b.free_token_id
        WHERE t.user_id <> b.user_id OR t.used_bid_id IS DISTINCT FROM b.id
        """,
    ),
    # B07: a drop that ended with bids has exactly one award, nothing else has one (TDD §5.3); a NO_WINNER
    # drop had no bids
    "award_missing": (
        "error",
        """
        SELECT d.id::text FROM drops d LEFT JOIN awards a ON a.drop_id = d.id
        WHERE (d.status IN ('AWARDED','FULFILLED','FORFEITED')) <> (a.drop_id IS NOT NULL)
           OR (d.status = 'NO_WINNER' AND d.last_seq <> 0)
        """,
    ),
    # B07: a drop that ended closed exactly at its deadline (TDD §5.3: closed_at = deadline_at), and the award
    # says the same
    "close_time_wrong": (
        "error",
        """
        SELECT d.id::text FROM drops d LEFT JOIN awards a ON a.drop_id = d.id
        WHERE d.status IN ('AWARDED','NO_WINNER','FULFILLED','FORFEITED')
          AND (d.closed_at IS NULL OR d.closed_at IS DISTINCT FROM d.deadline_at
               OR (a.drop_id IS NOT NULL AND a.closed_at <> d.closed_at))
        """,
    ),
    # B07: a CANCELLED drop gave everything back: every BID_DEBIT of its bids has its DROP_CANCEL_REFUND,
    # every registration is REFUNDED (entry_fee_orphan checks that each paid one has its ENTRY_FEE_REFUND),
    # every token bid has its token back
    "cancel_refund_missing": (
        "error",
        """
        SELECT b.drop_id::text FROM bids b JOIN drops d ON d.id = b.drop_id
        LEFT JOIN ledger_entries r
          ON r.reverses_entry_id = b.ledger_entry_id AND r.type = 'DROP_CANCEL_REFUND'
        WHERE d.status = 'CANCELLED' AND b.paid_with = 'BALANCE' AND r.id IS NULL
        UNION
        SELECT g.drop_id::text FROM registrations g JOIN drops d ON d.id = g.drop_id
        WHERE d.status = 'CANCELLED' AND g.status <> 'REFUNDED'
        UNION
        SELECT b.drop_id::text FROM bids b JOIN drops d ON d.id = b.drop_id
        LEFT JOIN free_tokens t ON t.restores_bid_id = b.id
        WHERE d.status = 'CANCELLED' AND b.paid_with = 'FREE_TOKEN' AND t.id IS NULL
        """,
    ),
    # B07: a POSTPONED drop gave every entry fee back (and never started: no bids)
    "postpone_refund_missing": (
        "error",
        """
        SELECT g.drop_id::text FROM registrations g JOIN drops d ON d.id = g.drop_id
        WHERE d.status = 'POSTPONED' AND g.status <> 'REFUNDED'
        UNION
        SELECT d.id::text FROM drops d WHERE d.status = 'POSTPONED' AND d.last_seq <> 0
        """,
    ),
    # B07: refunds of a spend only for a drop that was cancelled (bid and entry fees) or postponed (entry
    # fees); a dispute is a DISPUTE_REFUND (B11)
    "refund_without_cancel": (
        "error",
        """
        SELECT r.id::text FROM ledger_entries r
        JOIN ledger_entries o ON o.id = r.reverses_entry_id
        LEFT JOIN bids b ON b.ledger_entry_id = o.id
        LEFT JOIN drops d ON d.id = b.drop_id
        WHERE r.type = 'DROP_CANCEL_REFUND' AND d.status IS DISTINCT FROM 'CANCELLED'
        UNION ALL
        SELECT r.id::text FROM ledger_entries r
        JOIN ledger_entries o ON o.id = r.reverses_entry_id
        LEFT JOIN drops d ON d.id = o.ref_id
        WHERE r.type = 'ENTRY_FEE_REFUND' AND d.status IS DISTINCT FROM 'CANCELLED'
          AND d.status IS DISTINCT FROM 'POSTPONED'
        """,
    ),
    # B07 (ADR-009 amendment): every ADMIN_ADJUSTMENT has its two-admin approval for the same user and signed
    # amount (catches rows from before migration 0005 or written with its trigger off)
    "admin_adjustment_unapproved": (
        "error",
        """
        SELECT l.id::text FROM ledger_entries l
        LEFT JOIN admin_approvals a ON a.id = l.ref_id AND a.kind = 'ADMIN_ADJUSTMENT'
        WHERE l.type = 'ADMIN_ADJUSTMENT'
          AND (a.id IS NULL OR a.status <> 'APPROVED' OR a.user_id <> l.user_id
               OR a.amount_santim <> l.amount_santim OR a.approved_by = a.requested_by)
        """,
    ),
    # B07: a restored token replaces its owner's token bid in a cancelled drop, and is not used up front
    "restored_token_link": (
        "error",
        """
        SELECT t.id::text FROM free_tokens t
        LEFT JOIN bids b ON b.id = t.restores_bid_id
        LEFT JOIN drops d ON d.id = b.drop_id
        WHERE t.restores_bid_id IS NOT NULL
          AND (b.id IS NULL OR b.user_id <> t.user_id OR b.paid_with <> 'FREE_TOKEN'
               OR d.status IS DISTINCT FROM 'CANCELLED' OR t.grant_day IS NOT NULL)
        """,
    ),
    # B09: a PAID top-up was credited exactly, or (over the cap, plan D2) is being refunded whole and wasn't
    # credited; and nothing else was credited
    "topup_credit_missing": (
        "error",
        """
        SELECT o.id::text FROM topup_orders o
        LEFT JOIN ledger_entries l ON l.type = 'TOPUP_CREDIT' AND l.ref_id = o.id
        WHERE o.status = 'PAID'
          AND (o.credit_outcome IS NULL
               OR (o.credit_outcome = 'CREDITED'
                   AND (l.id IS NULL OR l.amount_santim <> o.amount_santim OR l.user_id <> o.user_id))
               OR (o.credit_outcome = 'OVER_CAP'
                   AND (l.id IS NOT NULL OR NOT EXISTS (
                          SELECT 1 FROM return_refunds r WHERE r.order_id = o.id AND r.kind = 'OVER_CAP'
                            AND r.amount_santim = o.amount_santim))))
        UNION
        SELECT l.id::text FROM ledger_entries l LEFT JOIN topup_orders o ON o.id = l.ref_id
        WHERE l.type = 'TOPUP_CREDIT' AND (o.id IS NULL OR o.status <> 'PAID')
        """,
    ),
    # B09: PAID rests on telebirr's signed word about that order
    "paid_without_evidence": (
        "error",
        """
        SELECT o.id::text FROM topup_orders o LEFT JOIN payment_events e ON e.id = o.paid_event_id
        WHERE o.status = 'PAID'
          AND (e.id IS NULL OR NOT e.signature_valid OR e.merch_order_id IS DISTINCT FROM o.id
               OR e.source NOT IN ('notify.payment', 'query')
               OR e.reported_state IS DISTINCT FROM 'PAID'
               OR e.reported_amount_santim IS DISTINCT FROM o.amount_santim)
        """,
    ),
    # B09: topup_orders.refunded_santim = what telebirr confirmed it refunded
    "refund_projection_mismatch": (
        "error",
        """
        SELECT o.id::text FROM topup_orders o
        LEFT JOIN (SELECT order_id, sum(amount_santim) AS s FROM return_refunds
                   WHERE status = 'SUCCEEDED' GROUP BY order_id) r ON r.order_id = o.id
        WHERE o.refunded_santim <> coalesce(r.s, 0)
        """,
    ),
    # B09: refunds of an order that didn't certainly fail never pass what was paid on it; same user
    "refund_over_order": (
        "error",
        """
        SELECT o.id::text FROM topup_orders o JOIN return_refunds r ON r.order_id = o.id
        GROUP BY o.id, o.amount_santim, o.user_id
        HAVING coalesce(sum(r.amount_santim)
                          FILTER (WHERE r.status <> 'FAILED' OR r.reported_paid_at IS NOT NULL), 0)
                 > o.amount_santim
            OR bool_or(r.user_id <> o.user_id)
        """,
    ),
    # B09: a return is exactly its refunds
    "return_total_mismatch": (
        "error",
        """
        SELECT w.id::text FROM wallet_returns w
        LEFT JOIN (SELECT return_id, sum(amount_santim) AS s FROM return_refunds GROUP BY return_id) r
          ON r.return_id = w.id
        WHERE w.amount_santim <> coalesce(r.s, 0)
        """,
    ),
    # B09 (plan D3): one debit per refund of a return, no other return debit, and a refund names its reversal
    "return_debit_link": (
        "error",
        """
        SELECT r.id::text FROM return_refunds r
        LEFT JOIN ledger_entries d ON d.type = 'RETURN_TO_TELEBIRR_DEBIT' AND d.ref_id = r.id
        WHERE r.kind = 'RETURN'
          AND (d.id IS NULL OR d.user_id <> r.user_id OR d.amount_santim <> -r.amount_santim)
        UNION
        SELECT d.id::text FROM ledger_entries d
        LEFT JOIN return_refunds r ON r.id = d.ref_id AND r.kind = 'RETURN'
        WHERE d.type IN ('RETURN_TO_TELEBIRR_DEBIT', 'RETURN_REVERSAL') AND r.id IS NULL
        UNION
        SELECT r.id::text FROM return_refunds r
        LEFT JOIN ledger_entries v ON v.type = 'RETURN_REVERSAL' AND v.ref_id = r.id
        WHERE v.id IS DISTINCT FROM r.reversal_entry_id
        """,
    ),
    # B09: a failed refund came back, unless telebirr said it paid after all, or it waits for room (plan
    # D23). One that has room and still waits after 5 minutes isn't waiting (review X4).
    "return_reversal_missing": (
        "error",
        """
        SELECT r.id::text FROM return_refunds r LEFT JOIN wallets w ON w.user_id = r.user_id
        WHERE r.kind = 'RETURN' AND r.status = 'FAILED' AND r.reported_paid_at IS NULL
          AND NOT EXISTS (SELECT 1 FROM ledger_entries v WHERE v.type = 'RETURN_REVERSAL' AND v.ref_id = r.id)
          AND NOT (
            EXISTS (SELECT 1 FROM finance_cases c WHERE c.subject_id = r.id AND c.kind = 'REVERSAL_BLOCKED')
            AND (coalesce(w.balance_santim, 0) + r.amount_santim > 200000
                 OR coalesce(r.finished_at > clock_timestamp() - interval '5 minutes', false)))
        """,
    ),
    # B09 (review R1): nobody is paid twice, at telebirr and in DROP balance, whoever told us it was paid
    "refunded_and_reversed": (
        "error",
        """
        SELECT v.id::text FROM ledger_entries v JOIN return_refunds r ON r.id = v.ref_id
        WHERE v.type = 'RETURN_REVERSAL'
          AND (r.status <> 'FAILED' OR r.reported_paid_at IS NOT NULL
               OR EXISTS (SELECT 1 FROM settlement_items i WHERE i.kind = 'REFUND' AND i.subject_id = r.id)
               OR EXISTS (SELECT 1 FROM finance_cases c
                          WHERE c.subject_id = r.id AND c.kind = 'REFUND_AFTER_FAILURE'))
        """,
    ),
    # refunds may legitimately pass the ETB 1,000 cap (plan K1); worth a look, not an alert
    "balance_above_cap": (
        "warning",
        "SELECT user_id::text FROM wallets WHERE balance_santim > 100000",  # = BALANCE_CAP_SANTIM (tested)
    ),
}


def _violation(kind: str, severity: Severity, ids: Sequence[str]) -> Violation | None:
    if not ids:
        return None
    return Violation(kind, severity, len(ids), tuple(sorted(ids)[:SAMPLE_SIZE]))


async def _bid_chain(conn: AsyncConnection) -> list[str]:
    """Drops whose bid chain doesn't verify: seq gaps, broken links, a hash that doesn't recompute, a
    `deadline_after` that goes down (a bid never shortens the clock), or (B06 concurrency review M1) an
    `accepted_at` that goes down or isn't before the deadline the previous bid left (ADR-002: the clock is
    read under the drop lock, so accepted bids are in time order and each was in time)."""
    rows = await conn.execute(
        text(
            "SELECT b.drop_id, b.seq, b.handle, b.bid_number, b.accepted_at, b.deadline_after, "
            "b.prev_hash, b.hash, "
            "d.genesis_hash "
            "FROM bids b JOIN drops d ON d.id = b.drop_id ORDER BY b.drop_id, b.seq"
        )
    )
    bad: set[str] = set()
    current: str | None = None
    expected_seq = 1
    prev_hash: bytes | None = None
    prev_deadline = None
    prev_accepted = None
    for drop_id, seq, handle, bid_number, accepted_at, deadline_after, prev_b, hash_b, genesis in rows:
        did = str(drop_id)
        if did != current:
            current, expected_seq, prev_hash = did, 1, None if genesis is None else bytes(genesis)
            prev_deadline = prev_accepted = None
        prev_b, hash_b = bytes(prev_b), bytes(hash_b)
        link_ok = seq == expected_seq and (prev_hash is None or prev_b == prev_hash)
        link_ok = link_ok and (prev_deadline is None or deadline_after >= prev_deadline)
        link_ok = link_ok and (prev_deadline is None or accepted_at < prev_deadline)
        link_ok = link_ok and (prev_accepted is None or accepted_at >= prev_accepted)
        prev_deadline, prev_accepted = deadline_after, accepted_at
        try:
            hash_ok = (
                hn(prev_b.hex(), did, int(seq), handle, int(bid_number), iso_ms(accepted_at)) == hash_b.hex()
            )
        except (TypeError, ValueError):
            hash_ok = False
        if not (link_ok and hash_ok):
            bad.add(did)
        expected_seq, prev_hash = int(seq) + 1, hash_b
    return sorted(bad)


async def check_all(conn: AsyncConnection) -> list[Violation]:
    """Run every invariant. Empty list = healthy."""
    out: list[Violation] = []
    for kind, (severity, sql) in SQL_CHECKS.items():
        ids = [str(r[0]) for r in await conn.execute(text(sql))]
        v = _violation(kind, severity, ids)
        if v is not None:
            out.append(v)
    for kind, ids in (
        ("bid_hash_chain", await _bid_chain(conn)),
        ("audit_hash_chain", [str(i) for i in await verify_chain(conn)]),
    ):
        v = _violation(kind, "error", ids)
        if v is not None:
            out.append(v)
    return out


def _sentry_alert(message: str) -> None:
    import sentry_sdk

    sentry_sdk.capture_message(message, level="error")  # no-op when Sentry isn't initialised


def report(violations: Sequence[Violation], alert: Callable[[str], None] = _sentry_alert) -> int:
    """Log every violation and send one alert if any is an error. Returns the number of error kinds."""
    errors = [v for v in violations if v.severity == "error"]
    for v in violations:
        (log.error if v.severity == "error" else log.warning)(
            "invariant_violation",
            kind=v.kind,
            severity=v.severity,
            count=v.count,
            sample_ids=list(v.sample_ids),
        )
    if errors:
        alert("invariant violations: " + ", ".join(f"{v.kind}={v.count}" for v in errors))
    else:
        log.info("invariants_ok", warnings=len(violations))
    return len(errors)

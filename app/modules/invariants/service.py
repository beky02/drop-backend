"""Ledger, projection and hash-chain invariants (TDD §4 "Invariants checked nightly", plus B03 additions).

Read-only. Run it inside `snapshot(engine)` (REPEATABLE READ, READ ONLY), ideally as `drop_readonly`, so
every check sees one consistent state even while bids are being accepted.

Violations carry kinds, counts and internal ids only (uuids of users, drops, bids, ledger rows): never
MSISDNs, names or payloads (rule 11).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal, NamedTuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.clock import Phase
from app.core.hashchain import daily_root, h0, hn, iso_ms
from app.core.money import Santim
from app.modules.audit.interface import verify_chain
from app.modules.public_log.interface import day_drops, overdue_days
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
                OR (r.type = 'DISPUTE_REFUND' AND o.type IN ('BID_DEBIT','ENTRY_FEE_DEBIT')))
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
    # every registration is REFUNDED (entry_fee_orphan checks that each paid one has its ENTRY_FEE_REFUND).
    # B18a: a token bid (history only) is owed nothing: cancels gave tokens back until 0.13.2, none after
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
        """,
    ),
    # B07: a POSTPONED drop gave every entry fee back (and never started: no bids). Only the old funding gate
    # made one; none since B25a (O6), the old rows stay checked
    "postpone_refund_missing": (
        "error",
        """
        SELECT g.drop_id::text FROM registrations g JOIN drops d ON d.id = g.drop_id
        WHERE d.status = 'POSTPONED' AND g.status <> 'REFUNDED'
        UNION
        SELECT d.id::text FROM drops d WHERE d.status = 'POSTPONED' AND d.last_seq <> 0
        """,
    ),
    # B25 (the owner, 1 Dec 2026; ledger-money review MINOR 1): a drop an admin postponed keeps its entries
    # (O6): it stays SCHEDULED or goes on, and is never POSTPONED (whose refunds `refund_without_cancel` and
    # `postpone_refund_missing` would back). B25 settled its funding gate (`funding_checked_at`); B25a removed
    # the gate, so only the status is checked (a moved drop has no `funding_checked_at` from now on). B12c
    # (B25a ledger-money NIT 4): named for what it checks since B25a (it was `moved_drop_gated`)
    "moved_drop_postponed": (
        "error",
        """
        SELECT d.id::text FROM drops d WHERE d.postponed_from_start_at IS NOT NULL AND d.status = 'POSTPONED'
        """,
    ),
    # B25a (ledger-money review MINOR 1): only the old funding gate made a drop POSTPONED, and it always wrote
    # its ENGINE `drop.postponed` audit row (append-only, hash-chained). A POSTPONED drop without one was set
    # by something else, and its entry refunds (which `refund_without_cancel` and `postpone_refund_missing`
    # accept for a POSTPONED drop) would break O6 unseen: only a cancel refunds
    "postponed_without_gate": (
        "error",
        """
        SELECT d.id::text FROM drops d WHERE d.status = 'POSTPONED'
          AND NOT EXISTS (SELECT 1 FROM audit_log a WHERE a.entity = 'drop' AND a.entity_id = d.id
                          AND a.action = 'drop.postponed' AND a.actor_type = 'ENGINE')
        """,
    ),
    # B07: refunds of a spend only for a drop that was cancelled (bid and entry fees) or postponed by the old
    # funding gate (entry fees; none since B25a, the old rows stay valid); a dispute is a DISPUTE_REFUND
    # (B11). B12c (B25d ledger-money NIT 6): a POSTPONED drop's entry refund only from the gate's own
    # transaction. The gate ran only while `funding_checked_at` was NULL, set it to its `now` (ms), booked its
    # refunds (`created_at` = `clock_timestamp()`), then wrote its ENGINE `drop.postponed` audit row (`at` =
    # the clock then, cut to the ms): each refund lies between the two (B12c ledger-money review MINOR 1: the
    # transaction had no time limit, so no fixed window would do)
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
          AND NOT coalesce(d.status = 'POSTPONED' AND r.created_at >= d.funding_checked_at
                           AND r.created_at < (SELECT min(a.at) FROM audit_log a WHERE a.entity = 'drop'
                                               AND a.entity_id = d.id AND a.action = 'drop.postponed'
                                               AND a.actor_type = 'ENGINE') + interval '1 millisecond', false)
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
    # B09, B09g: a PAID top-up was credited exactly, or waits for room and wasn't credited; and nothing else
    # was credited
    "topup_credit_missing": (
        "error",
        """
        SELECT o.id::text FROM topup_orders o
        LEFT JOIN ledger_entries l ON l.type = 'TOPUP_CREDIT' AND l.ref_id = o.id
        WHERE o.status = 'PAID'
          AND (o.credit_outcome IS NULL
               OR (o.credit_outcome = 'CREDITED'
                   AND (l.id IS NULL OR l.amount_santim <> o.amount_santim OR l.user_id <> o.user_id))
               OR (o.credit_outcome = 'WAITING' AND l.id IS NOT NULL))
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
    # B09g (ADR-016): money only comes in: nothing was returned or refunded to telebirr
    "money_out": (
        "error",
        """
        SELECT id::text FROM topup_orders WHERE refunded_santim <> 0
        UNION
        SELECT id::text FROM ledger_entries WHERE type IN ('RETURN_TO_TELEBIRR_DEBIT', 'RETURN_REVERSAL')
        UNION
        SELECT id::text FROM return_refunds
        UNION
        SELECT id::text FROM wallet_returns
        """,
    ),
    # B09g: a waiting payment is credited within a tick of room appearing. One that fits 5 minutes after the
    # wallet last moved means the worker isn't crediting
    "topup_waiting_with_room": (
        "error",
        """
        SELECT o.id::text FROM topup_orders o LEFT JOIN wallets w ON w.user_id = o.user_id
        WHERE o.credit_outcome = 'WAITING' AND o.paid_at < clock_timestamp() - interval '5 minutes'
          AND coalesce(w.balance_santim, 0) + o.amount_santim <= 100000
          AND NOT EXISTS (SELECT 1 FROM finance_cases c WHERE c.subject_id = o.id
                          AND c.kind IN ('SETTLEMENT_REFUND_UNEXPECTED', 'REFUND_NOTIFIED'))
          AND NOT EXISTS (SELECT 1 FROM ledger_entries l WHERE l.user_id = o.user_id
                          AND l.created_at > clock_timestamp() - interval '5 minutes')
        """,
    ),
    # B09g: telebirr told us it refunded the order, and we credited it afterwards: paid twice
    "topup_credited_after_refund": (
        "error",
        """
        SELECT l.ref_id::text FROM ledger_entries l
        JOIN finance_cases c ON c.subject_id = l.ref_id
         AND c.kind IN ('SETTLEMENT_REFUND_UNEXPECTED', 'REFUND_NOTIFIED')
        WHERE l.type = 'TOPUP_CREDIT' AND l.created_at > c.created_at
        """,
    ),
    # B10 (plan D13): the award, the claim and the drop say the same (they change in one transaction). Reads
    # only the prize_claims columns drop_readonly may see (0011: never the phone or the address).
    "claim_status_mismatch": (
        "error",
        """
        SELECT a.drop_id::text FROM awards a JOIN drops d ON d.id = a.drop_id
        LEFT JOIN prize_claims c ON c.drop_id = a.drop_id
        WHERE NOT coalesce(
             (c.drop_id IS NULL AND a.fulfilment_status = 'UNCLAIMED' AND d.status = 'AWARDED')
          OR (c.drop_id IS NULL AND a.fulfilment_status = 'FORFEITED' AND d.status = 'FORFEITED')
          OR (c.status = 'DELIVERED' AND a.fulfilment_status = 'FULFILLED' AND d.status = 'FULFILLED')
          OR (c.status = 'FORFEITED' AND a.fulfilment_status = 'FORFEITED' AND d.status = 'FORFEITED')
          OR (c.status NOT IN ('DELIVERED','FORFEITED') AND a.fulfilment_status = 'CLAIMED'
              AND d.status = 'AWARDED'), false)
        """,
    ),
    # B10: the 14-day job forfeits UNCLAIMED and UNREACHABLE awards within a minute; an hour late, it is stuck
    "award_unclaimed_past_deadline": (
        "warning",
        """
        SELECT a.drop_id::text FROM awards a LEFT JOIN prize_claims c ON c.drop_id = a.drop_id
        WHERE a.claim_deadline < clock_timestamp() - interval '1 hour'
          AND (a.fulfilment_status = 'UNCLAIMED' OR c.status = 'UNREACHABLE')
        """,
    ),
    # B12c (B12 money review F6): each user's `spend_counters` hold exactly the spends nothing gave back, on
    # the Addis day and month they were charged to (`spend` charges at the bid's `accepted_at`, the join's
    # `registered_at`; `refund_spend` gives back on the same keys). Only the refunds `refund_spend` books give
    # limit room back (`wallet.SPEND_REFUNDS`, tested): a DISPUTE_REFUND (none booked yet) leaves its spend
    # counted, as `refund_spend` does (plan D1; the task that books disputes decides their room and changes
    # both). One id per (user, period) that disagrees. A counter row at 0 with nothing charged (a refused
    # charge's row, a full refund) is clean
    "spend_counter_mismatch": (
        "error",
        """
        WITH charges AS (
          SELECT e.id, e.user_id, b.accepted_at AS charged_at, -e.amount_santim AS santim
          FROM ledger_entries e JOIN bids b ON b.ledger_entry_id = e.id
          WHERE e.type = 'BID_DEBIT'
          UNION ALL
          SELECT e.id, e.user_id, g.registered_at, -e.amount_santim
          FROM ledger_entries e JOIN registrations g ON g.entry_ledger_entry_id = e.id
          WHERE e.type = 'ENTRY_FEE_DEBIT'
        ), kept AS (
          SELECT c.user_id, c.charged_at AT TIME ZONE 'Africa/Addis_Ababa' AS local, c.santim FROM charges c
          WHERE NOT EXISTS (SELECT 1 FROM ledger_entries r WHERE r.reverses_entry_id = c.id
                            AND r.type IN ('ENTRY_FEE_REFUND', 'DROP_CANCEL_REFUND'))
        ), expected AS (
          SELECT user_id, 'D:' || to_char(local, 'YYYY-MM-DD') AS period, sum(santim) AS santim
          FROM kept GROUP BY 1, 2
          UNION ALL
          SELECT user_id, 'M:' || to_char(local, 'YYYY-MM'), sum(santim) FROM kept GROUP BY 1, 2
        )
        SELECT coalesce(c.user_id, x.user_id)::text || ':' || coalesce(c.period, x.period)
        FROM spend_counters c FULL JOIN expected x ON x.user_id = c.user_id AND x.period = c.period
        WHERE coalesce(c.spent_santim, 0) <> coalesce(x.santim, 0)
        """,
    ),
    # refunds may legitimately pass the ETB 1,000 cap (plan K1); worth a look, not an alert
    "balance_above_cap": (
        "warning",
        "SELECT user_id::text FROM wallets WHERE balance_santim > 100000",  # = BALANCE_CAP_SANTIM (tested)
    ),
    # B11 (review C9): a CANCELLED drop that had started is in a daily root by its `drop.cancelled` audit row;
    # without one it would be in no root, and `daily_root_mismatch` (which uses the same rule) couldn't tell
    "cancel_unaudited": (
        "error",
        """
        SELECT d.id::text FROM drops d
        WHERE d.status = 'CANCELLED' AND d.genesis_hash IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM audit_log a WHERE a.entity = 'drop' AND a.entity_id = d.id
                          AND a.action = 'drop.cancelled')
        """,
    ),
    # B11 (money review M2): the compliance pack puts an entry in a month by its `created_at`. Along a user's
    # ledger (wallet_version order) it never goes back, unless the DB clock stepped back (hence a warning) or
    # a row was written with a time of its own
    "ledger_time_backwards": (
        "warning",
        """
        SELECT l.id::text FROM ledger_entries l
        JOIN ledger_entries p ON p.user_id = l.user_id AND p.wallet_version = l.wallet_version - 1
        WHERE l.created_at < p.created_at
        """,
    ),
}


def _violation(kind: str, severity: Severity, ids: Sequence[str]) -> Violation | None:
    if not ids:
        return None
    return Violation(kind, severity, len(ids), tuple(sorted(ids)[:SAMPLE_SIZE]))


# B21d: every pause and resume of a drop, in the audit chain's order (rows are written under its advisory
# lock, held to commit, so a resume's row follows its own pause's). B21i: with B21f's `lastSeq` (both rows)
# and `resumedAt` (the resume)
_PAUSES_SQL = text(
    "SELECT entity_id, action, data->>'pausedAt', data->>'pausedMs', data->>'deadlineAt', "
    "data->>'lastSeq', data->>'resumedAt' FROM audit_log "
    "WHERE entity = 'drop' AND action IN ('drop.paused', 'drop.resumed') ORDER BY entity_id, id"
)


_SEQ: Final = re.compile(r"[0-9]+")  # a `lastSeq` as JSON writes it: ASCII digits, no sign (review NIT 5)


class Resume(NamedTuple):
    at: datetime  # its time: its pause's `pausedAt` plus its `pausedMs` (since B21f, also its `resumedAt`)
    deadline: datetime  # the deadline it set (`deadlineAt`)
    after_seq: int | None  # B21i: its `lastSeq`, the last bid before it; None: rows from before B21f


def _position(
    paused_seq: str | None, resumed_seq: str | None, resumed_at: str | None, at: datetime
) -> int | None:
    """B21i: a resume's place among the bids, from B21f's audit data: the drop's `last_seq` at its pause and
    at itself (`lastSeq`), which agree (no bid while paused), and its `resumedAt`, which is its time `at`
    (plan D2). None when the pair has none of them: rows from before B21f, placed by time alone. ValueError
    when they can't be read: one missing, not a non-negative integer in ASCII digits, or disagreeing."""
    if paused_seq is None and resumed_seq is None and resumed_at is None:
        return None
    if paused_seq is None or resumed_seq is None or resumed_at is None:
        raise ValueError("a pair with part of B21f's audit data")
    if not (_SEQ.fullmatch(paused_seq) and _SEQ.fullmatch(resumed_seq)):
        raise ValueError("a lastSeq that isn't a non-negative integer")
    seq = int(resumed_seq)  # ValueError past 4,300 digits
    if int(paused_seq) != seq or datetime.fromisoformat(resumed_at) != at:  # naive != aware: True
        raise ValueError("B21f's audit data disagrees")
    return seq


def _pair_resumes(rows: Iterable[Sequence[Any]]) -> dict[str, list[Resume]]:
    """B21d: each drop's resumes, from its `drop.paused` / `drop.resumed` rows in the chain's order
    (`_PAUSES_SQL`). A resume's time is the one it decided on (`lifecycle._resume`): its pause's `pausedAt`
    plus its `pausedMs`. Every row since B07 carries them, and the deadline it set (`deadlineAt`). B21i: since
    B21f, its place too (`_position`). A resume that can't be read (no pause before it, a field missing,
    malformed, naive or out of range, or a place that can't be read) extends nothing: its drop can then be
    flagged, never excused, and the nightly run goes on."""
    out: dict[str, list[Resume]] = {}
    paused: dict[str, tuple[str | None, str | None]] = {}  # (`pausedAt`, `lastSeq`)
    for drop_id, action, paused_at, paused_ms, deadline_at, last_seq, resumed_at in rows:
        did = str(drop_id)
        if action == "drop.paused":
            paused[did] = (paused_at, last_seq)
            continue
        pause_at, pause_seq = paused.pop(did, (None, None))
        if pause_at is None or paused_ms is None or deadline_at is None:
            continue
        try:
            at = datetime.fromisoformat(pause_at) + timedelta(milliseconds=int(paused_ms))
            deadline = datetime.fromisoformat(deadline_at)
            after_seq = _position(pause_seq, last_seq, resumed_at, at)
        except (ValueError, OverflowError):
            continue
        if at.tzinfo is None or deadline.tzinfo is None:  # `iso_ms` writes UTC: a naive time can't compare
            continue
        out.setdefault(did, []).append(Resume(at, deadline, after_seq))
    return out


def _deadline_in_force(
    prev_deadline: datetime,
    prev_accepted: datetime,
    accepted_at: datetime,
    resumes: Sequence[Resume],
    *,
    seq: int,
) -> datetime:
    """B21d: the deadline bid `seq`, accepted at `accepted_at`, had to beat: the previous bid's
    `deadline_after`, or the deadline of a resume between the two bids. A resume never shortens the clock
    (`resume_deadline`), so the larger is the last one's. A resume is between the two bids:
    - by time (every resume): it lies in [`prev_accepted`, `accepted_at`]. Both ends are inclusive, so a
      resume in a bid's own millisecond is never missed;
    - and by position (B21i plan D1, on rows since B21f): its `lastSeq` is `seq - 1`. A resume with
      `lastSeq = k` counts for bid k + 1 only, and only if its time agrees.

    On rows from before B21f, placed by time alone:
    - a resume before the previous bid counted here adds nothing: that bid's `deadline_after` is at least the
      resume's deadline (a bid never shortens the clock either);
    - a resume after this bid is counted only if its pause and itself fell in this bid's millisecond. It
      raises the bound of this bid alone, which an honest bid already meets: it can excuse only a forged one.
      By position it is the next bid's.
    """
    in_force = prev_deadline
    for at, deadline, after_seq in resumes:
        in_gap = after_seq is None or after_seq == seq - 1
        if in_gap and prev_accepted <= at <= accepted_at:
            in_force = max(in_force, deadline)
    return in_force


async def _bid_chain(conn: AsyncConnection) -> list[str]:
    """Drops whose bid chain doesn't verify: seq gaps, broken links, a hash that doesn't recompute, a
    `deadline_after` that goes down (a bid never shortens the clock), or (B06 concurrency review M1) an
    `accepted_at` that goes down or isn't before the deadline in force when the bid was accepted (ADR-002:
    the clock is read under the drop lock, so accepted bids are in time order and each was in time). The
    deadline in force is the previous bid's `deadline_after`, or (B21d) the deadline of a resume between the
    two bids: a drop paused longer than its time left, then bid on again, is in time. B21i: since B21f a
    resume is between two bids by its `lastSeq` and its time (`_deadline_in_force`), so a bid forged past a
    following resume isn't excused by it.

    Run it in `snapshot()`, as `check_all`. The bids are read first: even without the snapshot, a resume
    committed between the two reads is at or after every bid read by time (in the last one's millisecond, its
    `lastSeq` places it after), so it moves no deadline that was checked."""
    rows = await conn.execute(
        text(
            "SELECT b.drop_id, b.seq, b.handle, b.bid_number, b.accepted_at, b.deadline_after, "
            "b.prev_hash, b.hash, "
            "d.genesis_hash "
            "FROM bids b JOIN drops d ON d.id = b.drop_id ORDER BY b.drop_id, b.seq"
        )
    )
    resumes = _pair_resumes(await conn.execute(_PAUSES_SQL))
    bad: set[str] = set()
    current: str | None = None
    expected_seq = 1
    prev_hash: bytes | None = None
    prev_deadline = None
    prev_accepted = None
    drop_resumes: Sequence[Resume] = ()
    for drop_id, seq, handle, bid_number, accepted_at, deadline_after, prev_b, hash_b, genesis in rows:
        did = str(drop_id)
        if did != current:
            current, expected_seq, prev_hash = did, 1, None if genesis is None else bytes(genesis)
            prev_deadline = prev_accepted = None
            drop_resumes = resumes.get(did, ())
        prev_b, hash_b = bytes(prev_b), bytes(hash_b)
        link_ok = seq == expected_seq and (prev_hash is None or prev_b == prev_hash)
        link_ok = link_ok and (prev_deadline is None or deadline_after >= prev_deadline)
        if prev_deadline is not None and prev_accepted is not None:
            in_force = _deadline_in_force(
                prev_deadline, prev_accepted, accepted_at, drop_resumes, seq=int(seq)
            )
            link_ok = link_ok and accepted_at < in_force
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


_END_OF_TIME: Final = datetime.max.replace(tzinfo=UTC)


def _deadline_now(
    last_deadline: datetime, last_accepted: datetime, resumes: Sequence[Resume], *, last_seq: int
) -> datetime:
    """B12c (B12 concurrency review L6): the deadline a drop with bids holds now (`drops.deadline_at`): the
    one its next bid would have to beat, `_deadline_in_force` for bid `last_seq + 1` at the end of time.
    Three writers set `deadline_at`: the start, a bid (its `deadline_after`) and a resume (its `deadlineAt`);
    a pause, a close and a cancel leave it. After the first bid, so, it is the last bid's `deadline_after`,
    or the deadline of a resume after that bid (by its `lastSeq` = `last_seq` and its time, or, on rows from
    before B21f, by time alone). Neither shortens the clock, so the larger is the last one's. On rows from
    before B21f a resume in the last bid's own millisecond may have preceded it, and adds nothing: that bid's
    `deadline_after` is at least its deadline."""
    return _deadline_in_force(last_deadline, last_accepted, _END_OF_TIME, resumes, seq=last_seq + 1)


async def _deadlines(conn: AsyncConnection) -> list[str]:
    """B12c: drops with bids whose `deadline_at` isn't the deadline their last write set (`_deadline_now`).
    An early close at a stale deadline passes `close_time_wrong` (`closed_at = deadline_at`, true by
    construction); this catches the stale deadline. Drops without bids are skipped: their deadline follows
    from the start, and test harnesses (chaos, load) move a quiet drop's. A drop whose bid `last_seq` is
    missing is flagged (`drop_head_mismatch` too). Run it in `snapshot()`, as `check_all`: the drops and
    their resumes are two reads."""
    rows = await conn.execute(
        text(
            "SELECT d.id, d.last_seq, d.deadline_at, b.accepted_at, b.deadline_after FROM drops d "
            "LEFT JOIN bids b ON b.drop_id = d.id AND b.seq = d.last_seq WHERE d.last_seq > 0"
        )
    )
    resumes = _pair_resumes(await conn.execute(_PAUSES_SQL))
    bad: list[str] = []
    for drop_id, last_seq, deadline_at, accepted_at, deadline_after in rows:
        did = str(drop_id)
        unreadable = deadline_at is None or accepted_at is None or deadline_after is None
        if unreadable or deadline_at != _deadline_now(
            deadline_after, accepted_at, resumes.get(did, ()), last_seq=int(last_seq)
        ):
            bad.append(did)
    return sorted(bad)


async def _genesis(conn: AsyncConnection) -> list[str]:
    """B11: drops whose `genesis_hash` isn't `h0` of their frozen terms (start, ladder, phases): the public
    verifier, which recomputes it from `GET /drops/{dropId}`, would fail on every row."""
    rows = await conn.execute(
        text(
            "SELECT id, start_at, fee_ladder_santim, phases, genesis_hash FROM drops "
            "WHERE genesis_hash IS NOT NULL"
        )
    )
    bad: list[str] = []
    for drop_id, start_at, ladder, phases, genesis in rows:
        try:
            expected = h0(
                str(drop_id),
                iso_ms(start_at),
                tuple(Santim(int(f)) for f in ladder),
                tuple(Phase(int(p["from_s"]), int(p["reset_s"])) for p in phases),
            )
        except (TypeError, ValueError, KeyError):
            expected = None
        if expected != bytes(genesis).hex():
            bad.append(str(drop_id))
    return bad


async def _daily_roots(conn: AsyncConnection) -> list[str]:
    """B11: published days (YYYY-MM-DD) whose root doesn't hold: it doesn't recompute from its listed final
    hashes, `drop_count` isn't the number listed, a listed hash isn't its drop's head any more, or the drops
    that ended that day (`public_log.day_drops`) aren't exactly the ones listed."""
    roots = (
        await conn.execute(text("SELECT day, root_hash, drop_count FROM daily_roots ORDER BY day"))
    ).all()
    listed: dict[object, list[tuple[str, str, str | None]]] = {r.day: [] for r in roots}
    for day, drop_id, final, head in await conn.execute(
        text(
            "SELECT r.day, r.drop_id, r.final_hash, coalesce(d.last_bid_hash, d.genesis_hash) "
            "FROM daily_root_drops r JOIN drops d ON d.id = r.drop_id"
        )
    ):
        listed.setdefault(day, []).append(
            (str(drop_id), bytes(final).hex(), None if head is None else bytes(head).hex())
        )
    bad: list[str] = []
    for day, root_hash, count in roots:
        entries = listed[day]
        try:
            ok = daily_root([final for _, final, _ in entries]) == bytes(root_hash).hex()
        except ValueError:
            ok = False
        ok = ok and len(entries) == int(count) and all(final == head for _, final, head in entries)
        ok = ok and {d for d, _, _ in entries} == {str(e.drop_id) for e in await day_drops(conn, day)}
        if not ok:
            bad.append(day.isoformat())
    bad += sorted(str(day) for day in set(listed) - {r.day for r in roots})  # rows of a day with no root
    return bad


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
        ("deadline_not_last_bid", await _deadlines(conn)),
        ("audit_hash_chain", [str(i) for i in await verify_chain(conn)]),
        ("genesis_mismatch", await _genesis(conn)),
        ("daily_root_mismatch", await _daily_roots(conn)),
        ("daily_root_overdue", [d.isoformat() for d in await overdue_days(conn)]),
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

# Paid feature flags are enforced inside the database

**Status:** accepted · 21 Nov 2026 · settles decision 1 in `docs/tasks/B03/report.md` · implemented in **B04**

## Decision
A new migration (B04, `0002_…`; 0001 is not edited) adds `BEFORE INSERT` triggers that read
`public.feature_flags` and refuse money movement while the matching flag is OFF:

| Insert | Requires |
|---|---|
| `ledger_entries` with type `BID_DEBIT` or `ENTRY_FEE_DEBIT` | `PAID_BIDDING_ENABLED` |
| `topup_orders` (new order) | `TOPUP_ENABLED` |

Never gated: refunds into the balance (`ENTRY_FEE_REFUND`, `DROP_CANCEL_REFUND`, `DISPUTE_REFUND`),
`ADMIN_ADJUSTMENT`, and `TOPUP_CREDIT` itself. A fee must always be able to come back, and an order paid at
telebirr while the flag was ON must still be credited when its notify arrives, or its wait for room ends
(ADR-016), after the flag was turned OFF. `TEST_CREDIT` keeps its own environment guard.

Rules for the trigger functions: `SET search_path = pg_catalog, pg_temp`, schema-qualified table names,
**fail closed** (a missing flag row counts as OFF), a dedicated SQLSTATE that the app maps to `FLAG_OFF`.

## Why
- Rule 9: "with paid flags off, no ETB can move, even via direct API calls". Checking the flags only in
  callers relies on every future code path remembering to check.
- TDD §5.2 reads the flag before the transaction, and §11.2 caches flags for 5 s. A flag switched OFF
  mid-request (the kill switch) could still let a debit through. The trigger reads the committed flag
  inside the money transaction itself.
- The app role has only SELECT on `feature_flags` (B03 grants), so it can't turn a flag on to get past the
  trigger.

## Consequences
- The app keeps its cached pre-transaction check for cheap rejections and the right UX; the database is
  the authority. A trigger rejection must surface as `FLAG_OFF`, not a 500.
- One primary-key lookup per paid ledger insert on the bid hot path (well inside the 5 ms budget).
- Dev, seed and tests switch flags ON explicitly as the migrator (a dev-only helper that refuses in
  production). Tests must also cover the flags-OFF path: direct app-role inserts fail, while refunds still
  succeed.
- `FREE_TOKENS_ENABLED` and `PRIZE_FULFILLMENT_ENABLED` don't move ETB and stay app-enforced. B04 may add
  the same kind of trigger on `free_tokens` / `bids` (`paid_with = 'FREE_TOKEN'`) if it wants parity.

## Amendment: `ADMIN_ADJUSTMENT` needs an approval (21 Nov 2026) · implemented in B07 (migration 0005, ADR-013)
Settles decision 1 in `docs/tasks/B04/report.md` (money review MEDIUM). `ADMIN_ADJUSTMENT` stays outside the
flags (corrections must work with the flags off), but with only the B04 guards the app role could insert a
positive one and mint money.

- **B07**, in the migration that adds approval records, adds a `BEFORE INSERT` trigger on `ledger_entries`:
  an `ADMIN_ADJUSTMENT` needs an approved record signed by two different admins that names the same user and
  amount, and each approval backs at most one entry. Same rules as the other trigger functions (pinned
  `search_path`, schema-qualified names, fail closed).
- Until that migration exists, no code inserts `ADMIN_ADJUSTMENT`. Nothing in B04 does, and nothing may.
- Rejected: a separate DB role (it would still trust whatever admin path holds it) and leaving the guard to
  the API (rule 9 wants the database to refuse).

## Amendment: FREE_TOKEN bids are gated in the DB too (21 Nov 2026, B06 plan D5)
Migration 0004 adds `bids_free_token_flag`: `BEFORE INSERT ON bids WHEN (NEW.paid_with = 'FREE_TOKEN')`
runs `require_feature_flag('FREE_TOKENS_ENABLED')`. Tokens don't move ETB, but a flag switched OFF should stop
token bids at once, as it stops paid ones, whatever the 5 s pre-check cache says. The bid path also reads the
flag uncached inside its transaction before using a token, so a token request is refused (`FLAG_OFF`) rather
than silently paid from the balance. BALANCE bids need no trigger of their own: each needs a `BID_DEBIT`, which
the 0002 trigger already gates. `PRIZE_FULFILLMENT_ENABLED` stays app-enforced.

## Amendment: no returns to telebirr (22 Nov 2026, B09g, ADR-016)
The list above no longer has `RETURN_TO_TELEBIRR_DEBIT` or `RETURN_REVERSAL`: migration 0008 refuses both,
whatever the flags. "Users must always be able to get money back" now means into the DROP balance.

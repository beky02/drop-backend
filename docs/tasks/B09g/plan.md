# B09g — No returns to telebirr — plan

**Status: G1–G3 approved 22 Nov 2026.** The user asked for the change to the specification and the code, and
answered G1–G3 (`spec.md`). The details below were not shown to the user before the code: see `report.md`. **Branch:** `task/B09g` from `main` 3345470. `task/B09a` stays as it is, unmerged.
**Migration:** `0008_no_returns`. **Contract:** 0.7.0 → 0.8.0, breaking. **New dependencies:** none.
**Golden:** `refund_alloc_cases.csv` goes, through `tools/gen_golden.py`. drop-frontend uses that file too.

## Design
- **Waiting payment:** `status = PAID`, `credit_outcome = WAITING`. The only change after PAID is
  WAITING → CREDITED, with its credit in the same transaction (checked at commit).
- **Crediting:** the worker, every 10 s, per user: read the balance with no lock, skip if nothing fits, else
  wallet → orders, oldest first, each one that fits. The bid path is untouched.
- **Room:** `cap − balance − waiting − reserved`. An order reserves while PENDING and under 20 minutes old (15
  payable, 5 for a lost notify). Creates are serialised per user before the check. The committed sum is read
  before the balance, so a race can only refuse, never admit too much.
- **Wallet:** `waitingTopupSantim` replaces `refundableSantim`. `notCreditedReason: BALANCE_CAP` now means waiting.
- **Migration:** refuses if any return, refund or over-cap row exists. Retires `wallet_returns` and
  `return_refunds` (empty, no writes for the app) instead of dropping them, so nothing is destroyed and 0006 and
  0007 still downgrade.

## Criteria → tests
Files: **N** `tests/integration/test_b09g_no_returns.py`, **M** `tests/integration/test_b09g_migration.py`,
**C** `tests/concurrency/test_b09g_waiting.py`.

| # | Tests |
|---|---|
| 1 | N `test_money_out_routes_are_gone`, N `test_wallet_has_no_return_fields`, contract and route parity |
| 2 | N `test_over_limit_payment_asks_telebirr_for_nothing`, N `test_port_has_no_payout` |
| 3 | N `test_db_refuses_money_out` |
| 4 | N `test_over_limit_payment_waits`, N `test_waiting_is_shown` |
| 5 | N `test_credited_once_there_is_room`, N `test_waiting_credit_is_never_gated`, C `test_credited_once_under_races`, C `test_waiting_takes_no_wallet_lock` |
| 6 | N `test_open_topup_reserves_room`, N `test_retry_excludes_its_own_order`, N `test_room_comes_back`, C `test_concurrent_creates_share_no_room` |
| 7 | N `test_settlement_refund_is_a_case`, N `test_waiting_payment_refunded_at_telebirr_is_never_credited`, N `test_bad_row_keeps_the_rest` |
| 8 | M `test_upgrade_refuses_return_data`, M `test_downgrade_refuses_payment_data`, M `test_empty_downgrade_restores_0007` |
| 9 | golden freshness, contract drift, the report's search for leftovers |

## B09a's criteria now
| B09a | Now |
|---|---|
| 1–5, 8, 9 (success words, stored answers, R11, conservation) | moot: there is no refund to reverse |
| 6 (a bad settlement row) | carried: criterion 7 |
| 7 (guards, downgrade) | the downgrade is carried: criterion 8. The refund guards are moot |

## Conflicts between docs
| Conflict | Handling |
|---|---|
| PRD §1, S6, §6 and TDD §2.3 promise returns | Changed as decided. TDD becomes v1.3. |
| ADR-009 "users must always be able to get money back" | Amended: not to telebirr. ADR-016. |
| CLAUDE.md rule 3's lock order names `return_refunds`, and calls the TDD v1.2 | **Not edited** (the project's instructions): proposed to the user in the report. |

## Risks
- A waiting payment can stay waiting: a user who can't spend (excluded, suspended, closed), or whose leftover is
  smaller than any fee while the payment needs all the room. The case is the signal. B09f has the way out.
- An abandoned payment sheet holds its room for up to 20 minutes.
- Balances that can't be withdrawn need a legal and telebirr check before `TOPUP_ENABLED`, and new terms mean a
  new consent version.
- The frontend breaks on sync: it must drop returns and the golden file.

## Verify
`make verify` with a hard 35-minute timeout, on mains power. One `ledger-money` pass afterwards.

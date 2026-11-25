# B18a — Paid bids only (request 018), contract 0.13.2

**Status:** split from B18 at its plan gate (G1, the owner, 25 Nov 2026: B18 plan §1); spec written at B18's close.
Not approved yet: approved at its plan gate (D1–D4).
**Depends on:** B18
**Blocks:** the demo (README "Next up" since B18's gate: a demo blocker with B18); drop-frontend's sync of request 018
**Read first:** CLAUDE.md (rules 4, 5, 9), ADR-009 (its "FREE_TOKEN bids are gated in the DB too" amendment),
`../drop-frontend/docs/contract-requests/018-paid-bids-only.md`, `contracts/CHANGELOG.md` 0.13.1 (the B18a marks),
`docs/tasks/B18/plan.md` §1 (G1) and §6 (conflict 6), `docs/v2-joint-plan.md` O36; `app/modules/bids/service.py`,
`app/modules/free_tokens/`, `app/modules/users/router.py`, `app/modules/wallet/router.py`,
`app/modules/live/messages.py`, `app/modules/reports/`, `app/entrypoints/worker.py` (the daily grant job),
`tools/dev_flags.py`, `migrations/versions/0004_bids.py` (`bids_free_token_flag`)

## Goal
Free bids can never come back (O36): the server never grants or spends a free bid token, whatever the
`feature_flags` table says, and the contract marks the token fields deprecated with the fixed values they always
carry. Every bid is a paid bid from the balance.

## Scope
- **Contract 0.13.2, first** (patch, nothing breaking): the eight B18a marks listed in CHANGELOG 0.13.1 removed —
  `POST /drops/{dropId}/bids`, `Me.freeTokens`, `BidRequest.useFreeToken`, `BidAccepted.paidWith`,
  `Wallet.freeTokens`, `AdminDropReport.tokenBids`, `AdminDropReport.tokenFaceValueSantim`, WS `you.freeTokens`.
  `useFreeToken` optional, `deprecated: true`, ignored; `paidWith` always `BALANCE` (the enum kept, `FREE_TOKEN`
  documented as never sent); the `freeTokens` fields and the two report fields `deprecated: true`, always `0`; the
  WS `cancelled` text without "used free tokens are given back"; the compliance CSV's `free_tokens` rows per D3.
  CHANGELOG 0.13.2 answers 018 with request 018 item 7's mini-app and admin notes. `app.version` 0.13.2.
- **The bid path:** `useFreeToken` is never read. Every bid checks `PAID_BIDDING_ENABLED` (5 s cache) and debits
  `BID_DEBIT` from the balance, so with the flag OFF the database refuses it (ADR-009, rule 9). The token branch
  (`FREE_TOKENS_ENABLED` uncached, `free_tokens.use_one` with `SKIP LOCKED`) goes, per D4. Lock order unchanged
  (drop → registration → wallet → spend_counters).
- **No grants:** the worker's hourly daily-token job (`app/entrypoints/worker.py`, "PRD §7.3 daily free token")
  never grants; the tokens already granted in test or staging data per D2 (018 item 1: "voided").
- **The flag can't be turned on** (D1). The B18 spec says "the admin flags route refuses to turn
  `FREE_TOKENS_ENABLED` on", but no admin flags route exists: `feature_flags` is written by the migrator only (B18
  plan §6, conflict 6), and today `make flags-on` (`tools/dev_flags.py`, `FLAG_KEYS`) switches all four flags ON in
  dev and test, this one included. D1 settles what "refuses" means.
- **Me, Wallet, WS `you`, the admin drop report:** `freeTokens`, `tokenBids`, `tokenFaceValueSantim` are `0` without
  reading `free_tokens`.
- **ADR-009 amended:** `FREE_TOKENS_ENABLED` locked off (O36); 0004's `bids_free_token_flag` trigger stays (an applied
  migration is never edited, and it fails closed).
- **CLAUDE.md rule 9's wording** without `FREE_TOKENS_ENABLED`: the owner approves the text at the gate (BACKLOG §3).
- **Schema:** a new migration only if D1 or D2 asks for one; the head today is `0012_public_log_support`, so it would
  be `0013_<name>`. `bids` and `ledger_entries` stay insert-only: past `FREE_TOKEN` bids keep their rows.
- **Golden:** none (018: the ladder, the clock and the limits are unchanged).

## Acceptance criteria (draft, for the plan to confirm)
1. A bid with `useFreeToken` true, false or absent is a paid bid: one `BID_DEBIT`, `paidWith: BALANCE`, the fee
   from the ladder; a user who holds an unused token row pays from the balance all the same (integration tests).
2. With `PAID_BIDDING_ENABLED` OFF, a bid with `useFreeToken: true` answers `FLAG_OFF`, and a direct insert of the
   debit is refused by the database (ADR-009).
3. No path grants a token: the worker's job grants nothing with every flag ON (test), and per D1
   `FREE_TOKENS_ENABLED` can't be switched on the way D1 says (test).
4. `GET /me`, `GET /wallet` and WS `you` carry `freeTokens: 0`; the admin drop report `tokenBids: 0` and
   `tokenFaceValueSantim: 0`; the compliance CSV per D3 (contract tests against 0.13.2).
5. Contract 0.13.2: the eight marks gone, the fields `deprecated: true`, CHANGELOG 0.13.2 answers 018,
   `test_changelog_lists_every_mark` and `make openapi` green, `app.version` 0.13.2.
6. ADR-009's amendment written; CLAUDE.md rule 9 in the owner's approved words.

## Open decisions (the owner's, at the plan gate)
- **D1 — what "refuses `FREE_TOKENS_ENABLED`" means** (no admin flags route exists). A: a new migration makes the
  database refuse `enabled = true` for that row (even the migrator would need a migration), and `tools/dev_flags.py`
  drops it from `FLAG_KEYS`. B: a new migration deletes the row and the code drops `FlagKey.FREE_TOKENS_ENABLED`; a
  missing row counts as OFF, so 0004's trigger keeps refusing `FREE_TOKEN` bids (ADR-009: fail closed). C: no
  database change: no code reads the flag any more and `tools/dev_flags.py` refuses it.
- **D2 — the tokens already granted** (018: "voided"). A: a new migration expires every unused token. B: left in
  place; nothing reads or spends them any more.
- **D3 — the compliance CSV's `free_tokens` rows** (018 item 6: "removed or always zero, say which"). A: removed.
  B: kept, always zero.
- **D4 — the token code.** A: delete the grant, use and give-back code and the worker job (the table and its history
  stay); about 35 test files mention free tokens today. B: keep the code, unreachable, behind the locked flag (the
  smaller diff).

## Not in this task
- Removing the token fields from the contract (a later major version, 018), dropping the `free_tokens` table or the
  `FREE_TOKEN` value of `bids.paid_with` (history).

## Gates
The bid path changes (`app/modules/bids`), so timing is measured: `make perf AB=main` on AC power (B13), with
`make verify`. If [B13b](../B13b/spec.md) (the change-scoped gate) is merged first, B18a runs that gate instead,
with the perf selection it defines for the bid path. Reviews: ledger-money (the bid debit, the token paths removed,
the flag) and contract-keeper (0.13.2, the eight marks, the deprecations, CHANGELOG).

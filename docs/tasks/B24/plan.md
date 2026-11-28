# B24 plan — ledger presentation

**auto-approved** (chain mode, started by /pm). The plan-gate answers in §6 are **the owner's standing approval
(27 Nov 2026)** ("Yeah lets accept there recommendations"): the recommended answer is taken for each. P2 (`q` and a
typed drop code) is drop-frontend's call, not the owner's: asked of its PM session (§6).

Branch `task/B24` from main `abe303e` (contract 0.13.11, migration head 0016), in worktree `b24-38cd78`.
Alongside: B20a (join while live, its own worktree; owns `app/modules/{drops,bids,registrations}`). Shared files:
`contracts/openapi.yaml` (different sections), `info.version`, `contracts/CHANGELOG.md` and
`tests/contract/test_b17_v2_contract.py` (different rows). The first of the two to merge takes **0.13.12**, the
other 0.13.13. Scope brief: the project-lead's (`scope B24`): M (~1.5–2 h + gates), no migration, no perf path, no
split.

## 1. Design

Everything is in `app/modules/wallet` (router, schemas, service, repo, README) and `app/core/ledger_labels.py`.
Read only, in the route's REPEATABLE READ, READ ONLY `snapshot()`: no lock (the lock order is untouched), no clock
read, no deadline, no flag, no money moved, no setting, no migration. Nothing in `drops`, `bids` or `registrations`
changes (B20a's).

### 1.1 The read: one statement feeds the fields and the filter

The wallet's page query reads the presentation fields itself, with primary-key LEFT JOINs (`support`, `public_log`
and `reports` read `drops` the same way). **The reference is built once, in that SQL, and the `q` filter tests that
same column**, so the shown reference and the searched one can't drift (the lead's first risk).

```sql
SELECT * FROM (
  SELECT e.id, e.type, e.amount_santim, e.balance_after_santim, e.created_at, e.wallet_version,
         d.id AS drop_id, d.code AS drop_code, p.name AS product_name, b.bid_number,
         CASE
           WHEN b.id IS NOT NULL THEN 'DRP-' || substr(d.code, 4) || '-B' || lpad(b.bid_number::text, 2, '0')
           WHEN d.id IS NOT NULL THEN 'DRP-' || substr(d.code, 4) || '-E'
           WHEN e.type = 'TOPUP_CREDIT' THEN 'TB-' || upper(right(e.ref_id::text, 6))
           WHEN e.type = 'TEST_CREDIT' THEN 'DEMO-' || upper(right(e.ref_id::text, 6))
           WHEN e.type = 'ADMIN_ADJUSTMENT' THEN 'ADJ-' || upper(right(e.ref_id::text, 6))
         END AS reference
  FROM ledger_entries e
  -- a refund is about the debit it reverses (the same user's); as built after the ledger-money review
  -- (MINOR 3), every refund, not only a DISPUTE_REFUND, so the reference never rests on the caller's ref
  LEFT JOIN ledger_entries r ON r.id = e.reverses_entry_id AND r.user_id = e.user_id
  LEFT JOIN bids b
    ON coalesce(r.ref_type, e.ref_type) = 'BID' AND b.id = coalesce(r.ref_id, e.ref_id) AND b.user_id = e.user_id
  LEFT JOIN drops d ON d.id = CASE coalesce(r.ref_type, e.ref_type)
                                WHEN 'BID' THEN b.drop_id WHEN 'REGISTRATION' THEN coalesce(r.ref_id, e.ref_id) END
  LEFT JOIN products p ON p.id = d.product_id
  WHERE e.user_id = :u AND e.wallet_version < :before
) x
[WHERE x.type = ANY(:types)] [AND starts_with(x.reference, :prefix)]
ORDER BY x.wallet_version DESC LIMIT :limit
```

- Four fixed statements (with or without `types`, with or without `prefix`), as B23a's winners read: no SQL is
  built from input (bandit B608).
- The scan is the user's own rows on `UNIQUE (user_id, wallet_version)` (0001:210), newest first, stopping at 51.
  A filter that matches little walks more of that one user's rows (each drop adds at most 10 bids + an entry fee +
  their refunds). **No index**, so no migration (P9).
- `bids` joins on `b.user_id = e.user_id` too: a ledger line can never show another user's bid, even on a broken
  ref (bid_labels' rule, kept).
- `starts_with()`, not LIKE: `%` and `_` never act as wildcards (and the pattern refuses them anyway, §1.3).

### 1.2 What each entry carries (A9; the contract's `LedgerEntry`)

| type | group | reference | dropId, dropCode, productName | bidNumber |
|---|---|---|---|---|
| BID_DEBIT | BID | `DRP-<code 5>-B<nn>` | its bid's drop | its bid's |
| ENTRY_FEE_DEBIT | ENTRY | `DRP-<code 5>-E` | the drop (ref = registration = drop, B03 K3) | null |
| DROP_CANCEL_REFUND | REFUND | its bid's (one refund per bid, P1) | its bid's drop | its bid's |
| ENTRY_FEE_REFUND | REFUND | `DRP-<code 5>-E` | the drop | null |
| DISPUTE_REFUND | REFUND | the debit's it reverses | the debit's drop (P5) | the debit's bid's, or null |
| TOPUP_CREDIT | TOPUP | `TB-` + the order id's last 6 hex, upper case | null | null |
| TEST_CREDIT | TOPUP | `DEMO-` + its ref's last 6 hex | null | null |
| ADMIN_ADJUSTMENT | OTHER | `ADJ-` + the approval id's last 6 hex | null | null |

`label` stays as it is (the fallback; DISPUTE_REFUND's label still names no bid or product). The group map is pure,
in `app/core/ledger_labels.py` (`ledger_group`, `group_types`), and `?group=` becomes `type = ANY(group_types(g))`.

### 1.3 The filters

- `group`: one of `TOPUP | ENTRY | BID | REFUND | OTHER` (FastAPI enum; anything else 422 `VALIDATION`).
- `q`: `^[A-Za-z0-9-]{1,32}$` (422 `VALIDATION` otherwise: an empty `q`, a space, `%`, `_`, non-ASCII, 33
  characters). Pure `reference_prefix(q)` in core turns it into the prefix the reference must start with:
  upper case, and (P2, drop-frontend's answer) a whole drop code as `GET /drops/by-code/{code}` reads it
  (`DR-7K2Q9`, `dr-7k2q9`, `7K2Q9`, `DR7K2Q9`, look-alikes) becomes `DRP-7K2Q9`. *Planned also:* a `DR-` prefix
  as `DRP-` (`DR-7K`); dropped at drop-frontend's "nothing else". This never loses a plain prefix match: no
  prefix of a real reference reads as a code (every reference has a `-` at index 2–4); a property test proves it.
- Both keep the cursor (`nextCursor` is the last item's `wallet_version`): no entry skipped or repeated.

### 1.4 The contract (0.13.12, patch; 0.13.13 if B20a merges first)

Every element is `x-implemented: false` / `x-task: B24` today, so serving them is a patch:
- `GET /wallet/ledger`: `group` and `q` lose their marks; `q` gains the pattern; the description says how `q`
  reads; the 422 says "a malformed or empty cursor, an unknown `group`, or a `q` that isn't 1–32 letters, digits or
  `-`".
- `LedgerEntry`: the five fields lose their marks and **join `required`** (always sent; `dropCode`, `productName`,
  `bidNumber` null where the table says), `dropCode` gains `DropSummary.code`'s pattern, `reference` its rules
  (P4), `dropId`'s description adds DISPUTE_REFUND (P5: no server books one today, so no client sees a change).
- CHANGELOG entry with the frontend's sync note (marks table, the last marked query parameter goes, `LedgerEntry`
  mocks need the five fields); `tests/contract/test_b17_v2_contract.py` C42/C43 → `_here`.
- No `ErrorCode`, WS, golden or migration change.

### 1.5 Files

- `app/core/ledger_labels.py`: `LEDGER_GROUPS`, `ledger_group`, `group_types`, `reference_prefix` (tests first,
  100 %).
- `app/modules/wallet/repo.py`: the four page statements; `service.py`: `LedgerLine` (an entry and what it is
  about) and `ledger_page(…, types=, prefix=)`; `schemas.py`: the five fields; `router.py`: the two parameters, and
  it no longer calls `bids.bid_labels` / `drops.product_names` (one statement instead of three); `interface.py`
  exports `LedgerLine`; README.
- `contracts/openapi.yaml`, `contracts/CHANGELOG.md`.
- Tests (§2).

## 2. Acceptance criteria → tests

The spec has no criteria list; these are the lead's proposal, made testable.

| # | Criterion | Test(s) |
|---|---|---|
| 1 | Every type has its group (TEST_CREDIT → TOPUP, ADMIN_ADJUSTMENT → OTHER); the groups partition the 8 types | `tests/unit/core/test_ledger_labels.py::test_every_type_has_its_group`, `::test_groups_partition_the_types`, `::test_unknown_type_or_group_refused` |
| 2 | Each entry carries `group`, `reference`, `dropCode`, `productName`, `bidNumber` and `dropId` as §1.2 says, for every type booked the way production books it | `tests/integration/test_ledger_presentation_api.py::test_fields_for_each_type` |
| 3 | Refunds carry what they refund: a cancelled drop's DROP_CANCEL_REFUNDs show their own bids' `DRP-…-Bnn`, its ENTRY_FEE_REFUND `DRP-…-E`; a DISPUTE_REFUND shows its debit's reference and drop | `…::test_cancel_refunds_carry_what_they_refund`, `…::test_dispute_refund_follows_its_debit` |
| 4 | `?group=` keeps one group and pages on the cursor with no entry skipped or repeated | `…::test_group_filter_pages` |
| 5 | `?q=` keeps the entries whose reference starts with it, ignoring case, and pages on the cursor; `%`/`_` never match | `…::test_q_is_a_reference_prefix`, `…::test_q_pages`, `tests/unit/core/test_ledger_labels.py::test_reference_prefix_cases` |
| 6 | (P2) `q` reading a drop code finds that drop's entries; no plain prefix match is lost | `…::test_q_reads_a_drop_code`, `tests/unit/core/test_ledger_labels.py::test_no_prefix_of_a_reference_is_lost` (Hypothesis) |
| 7 | A bad `group` or `q` is 422 `VALIDATION` | `…::test_bad_filters_422` |
| 8 | Filters only ever show the caller's own entries (another user's bids in the same drop never appear, by any filter) | `…::test_filters_show_only_own_entries` |
| 9 | Responses (filtered, unfiltered, 422, 401) match the contract strictly; `label` unchanged | `tests/contract/test_b24_responses_match_contract.py::test_b24_bodies_match_contract`; existing `tests/integration/test_wallet_api.py` |
| 10 | The seven B24 marks are gone and the contract is a patch | `tests/contract/test_b17_v2_contract.py` (C42, C43 → `_here`), `tests/unit/test_contract_marks.py`, `make check` (drift) |
| 11 | (folded) `check()` fails when a `*Santim` value isn't a JSON integer | `tests/meta/test_contract_check_integers.py` (fast: `check()` on a crafted `GET /wallet` body with `100.0`) |

## 3. Gates and reviews

- **At the owner's word (27 Nov 2026: no `make gate` / `make perf` / `make verify` for now):** `make check`, the new
  test files (slow ones one session at a time with B20a: "starting X now" / "X ended"), and `make gate DRY=1` to
  show the selection. The real `make gate` is owed (BACKLOG §3, in the report's board changes).
- `make perf AB=main`: not required. `app/modules/wallet` is not on CLAUDE.md's perf-path list, no migration, the
  HTTP stack unchanged. **B13b MAJOR 3** (wallet as bid-transaction code with no perf path) **kept for B24**, as
  for B16d, B16e and B19b: B24 changes only the ledger's read statement, nothing `debit`/`credit`/`spend` run.
- Timing (B13a): no new clock read or deadline in tests.
- Reviews: **ledger-money** (the read, refund references, the group map, the integer check) and
  **contract-keeper** (marks, `required`, `q`'s pattern, the 422 text, the version race, the frontend note).
  Not concurrency-clock (no lock, no clock).

## 4. Backlog rows taken (BACKLOG §4)

- "### B24": "Ask drop-frontend whether `?q=` also matches a typed drop code …" — asked (P2).
- "Six specs' Gates still say `make verify` (B16b, B20, B21, B22, B24, B25 …)": B24's spec Gates reworded to
  `make gate` here; the row stays open for the other five (B20a edits the same row: the second to close rebases the
  count).
- "Integers in every contract check: `tests/contract/test_b05_responses_match_contract.check()` fails when a
  `*Santim` value isn't a JSON integer …": done in `check()`, for `*Santim` keys only (`fundingRatio` is the
  contract's one `number`, so a raising `parse_float` would break its route).

Left: the sign-up credit's redundant statements row (B24 doesn't touch `signup.py` or `credit`), the board tool's
draft-report row, the 0.13.9 sync row (§2; its `?group` example goes with this patch: the CHANGELOG says so).

## 5. Risks and doc conflicts

Conflicts (listed, not silently picked; each answered under P-numbers in §6):
1. The contract's `dropId` is "null for every other type" (DISPUTE_REFUND included), while `reference` and A9 say
   "a refund carries the reference it refunds": a DISPUTE_REFUND would show `DRP-…-Bnn` with no drop. → P5.
2. The contract and A9 give telebirr's reference as "`TB-…` in phase 2", while `reference` is a string on every
   entry: what a TOPUP_CREDIT carries before then is unsaid. → P4.
3. The spec's Gates say `make verify`; CLAUDE.md (B13b) says `make gate`. → the folded row (§4).

Risks:
- A broken ref (a BID_DEBIT with no bid) would give a null reference and fail the response model (500) for that
  user's page. The invariants job checks "every BID_DEBIT has exactly one bid" nightly; bids and drops are never
  deleted. Accepted: a 500 that the invariants alert explains, rather than a made-up reference.
- `bids.interface.bid_labels` loses its only caller (the router). It is B20a's module: left in place, a §4 row to
  remove it (`drops.product_names` keeps its claims caller).
- `check()` widens what `make gate` selects (10 files import it): only the DRY=1 selection is run here.
- Contract version race with B20a: whoever merges second renumbers **every** `grep -rn 0.13.12` hit: `info.version`,
  the CHANGELOG heading and its body (sync, Retires, Deploy order), and the docstrings and comments in
  `app/core/ledger_labels.py`, `app/modules/wallet/{router,schemas}.py`, `tests/contract/test_b17_v2_contract.py`,
  `tests/contract/test_b24_responses_match_contract.py`, `tests/integration/test_ledger_presentation_api.py`, the
  joint plan's A9 note, this plan and the report (contract-keeper MINOR 2).

## 6. Plan-gate answers (the owner's standing approval, 27 Nov 2026: the recommendation taken)

- **P1 — the reference of a DROP_CANCEL_REFUND that refunds several bids:** moot. `lifecycle._refund_drop` books one
  DROP_CANCEL_REFUND per BALANCE bid (ref = that bid, `reverses` = its BID_DEBIT, UNIQUE), so each carries its own
  bid's `DRP-…-Bnn`; the frontend folds them (F34 criterion 2).
- **P2 — `q` and a typed drop code (`DR-7K2Q9`):** asked drop-frontend's PM session (`local_0fc1d1ab…`, 28 Nov
  2026), recommending yes (§1.3). *Answer* (drop-frontend's BACKLOG F34 row, its commit `a121acf`, 28 Nov 2026): a
  reference prefix ignoring case, or a typed drop code read as by-code reads it (`DR-7K2Q9`, `7K2Q9`, `DR7K2Q9`),
  "nothing else". Built so: the planned `DR-` → `DRP-` prefix rule is dropped (contract-keeper MINOR 1).
- **P3 — where the reference is built:** one SQL expression in the page statement, used for both the field and the
  filter; the group map and `q`'s normalisation stay pure in core.
- **P4 — what `TB-`/`DEMO-`/`ADJ-` end with:** the last 6 hex characters, upper case, of the entry's **ref id**: the
  top-up order (so the phase-2 top-up sheet can show the same `TB-…` before the entry exists), the approval (what
  admins see), the demo credit's ref (sign-up: the account, once; the admin test credit: a fresh ref). Random bits
  of a UUIDv7 / v4, never its time prefix (the lead's risk). A TOPUP_CREDIT gets `TB-…` now, not only in phase 2
  (none exists while `TOPUP_ENABLED` is OFF).
- **P5 — DISPUTE_REFUND's drop fields:** follow the debit it reverses, `dropId` included (contract description
  updated; no route books a DISPUTE_REFUND yet). Deviates from the lead's "dropId stays": a `dropCode` with a null
  `dropId` on one row type is a trap for the client.
- **P6 — the five fields join `required`:** yes (always sent, nullable where absent), as DropResult's in 0.13.9.
- **P7 — `q`'s pattern plus `starts_with()`:** yes.
- **P8 — B13b MAJOR 3:** kept for B24 (§3).
- **P9 — an index for `q`:** none needed (per-user scan on the unique key); no migration.

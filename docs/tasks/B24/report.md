# B24 report — ledger presentation

Branch `task/B24` from main `abe303e` (contract 0.13.11, migration head 0016), in worktree `b24-38cd78`, run in
parallel with B20a (a handshake for every slow run). Plan auto-approved under **the owner's standing approval (27
Nov 2026)**; its §6 answers (P1–P9) are the recommended ones. Not pushed, not merged.

## 1. What changed

- **`GET /wallet/ledger`** (`app/modules/wallet`): every entry carries `group`, `reference`, `dropCode`,
  `productName` and `bidNumber`, and the route takes `?group=` and `?q=` on the existing `wallet_version` cursor.
  - **One page statement** (`repo._PAGE_HEAD`, four fixed variants: with or without `types`, with or without
    `prefix`) reads the page and what each line is about, with primary-key LEFT JOINs on `ledger_entries` (a
    DISPUTE_REFUND's reversed debit, the same user's), `bids` (the line's own user's only), `drops` and
    `products`, and **builds `reference` in SQL**. `?q=` filters that same column with `starts_with()` (never
    LIKE), so the reference shown and the one searched can't drift.
  - References: a bid `DRP-<code 5>-B<nn>`, an entry fee `DRP-<code 5>-E`, a refund what it refunds (one
    DROP_CANCEL_REFUND per bid, so each has its own bid's), a DISPUTE_REFUND its debit's, and `TB-` / `DEMO-` /
    `ADJ-` + the last 6 hex of the entry's ref id (the order, the demo credit's ref, the approval), upper case.
  - `service.LedgerLine` (exported) replaces `LedgerEntry` on the page; `service.ledger_page(…, types=,
    prefix=)`. The router no longer calls `bids.bid_labels` or `drops.product_names`: one statement instead of
    three. `label` is unchanged.
- **`app/core/ledger_labels.py`** (pure, 100 % covered): `LedgerGroup`, `LEDGER_GROUPS`, `ledger_group`,
  `group_types`, `REFERENCE_PATTERN`, `Q_PATTERN` / `Q_MAX_LEN` and `reference_prefix(q)` (upper case; a drop
  code read as `GET /drops/by-code/{code}` reads it → `DRP-<code>`; nothing else).
- **Contract 0.13.12** (patch): the seven B24 marks removed; the five fields join `required` (nullable where
  absent); `reference` and `dropCode` patterns; `q`'s pattern `^[A-Za-z0-9-]{1,32}$` and its whole-code reading;
  the 422 names the filters; `dropId` is also set on a DISPUTE_REFUND. CHANGELOG entry with the frontend's sync
  note. `tests/contract/test_b17_v2_contract.py` C42/C43 → `_here`. No `ErrorCode`, WS, golden CSV or migration
  change.
- **Folded:** `tests/contract/test_b05_responses_match_contract.check()` now fails when a `*Santim` value isn't a
  JSON integer (`_santim_are_integers`; `*Santim` keys only, since `fundingRatio` is the contract's one `number`).
  Every contract test that calls `check()` gets it.
- **Docs:** the spec's Gates read `make gate` (the folded row); `app/modules/wallet/README.md` (B24 section).

## 2. Criteria ↔ evidence

| # | Criterion | Evidence |
|---|---|---|
| 1 | Every type has its group; the groups partition the 8 types | `tests/unit/core/test_ledger_labels.py::test_every_type_has_its_group` (8), `::test_groups_partition_the_types`, `::test_unknown_type_or_group_refused` |
| 2 | Each entry's `group`, `reference`, `dropCode`, `productName`, `bidNumber`, `dropId`, by type | `tests/integration/test_ledger_presentation_api.py::test_fields_for_each_type` (6 types, exact tuples, the pattern, labels and amounts unchanged), `::test_bid_ten_is_b10` (`-B10`, and `-B1` finds only it) |
| 3 | Refunds carry what they refund | `::test_cancel_refunds_carry_what_they_refund` (two DROP_CANCEL_REFUNDs with their own bids' `-B01`/`-B02`, the ENTRY_FEE_REFUND `-E`; `q` = a reference finds the debit and its refund only), `::test_dispute_refund_follows_its_debit` (a bid's and an entry fee's) |
| 4 | `?group=` keeps one group and pages on the cursor | `::test_filters_page_on_the_cursor[group=TOPUP]`, `[group=BID]`, `[group=TOPUP&q=D]` (59 entries, the drop's in the middle; the filtered pages equal the unfiltered history filtered in Python, in order, no repeats, page sizes 50 + n) |
| 5 | `?q=` is a reference prefix ignoring case, and pages | `::test_q_is_a_reference_prefix` (9 exact cases + 5 oracle cases), `::test_filters_page_on_the_cursor[q=demo-]` (55 across two pages), `[q=DRP-]`, `[q=zzz]`; unit `::test_reference_prefix_cases` (20) |
| 6 | (P2) a whole typed drop code finds that drop's entries, nothing else; no plain prefix match lost | `::test_q_reads_a_drop_code` (5 spellings find it, another drop never; a partial code, a code with more after it and `DR-` find nothing); unit `::test_reference_prefix_cases`, `::test_no_prefix_of_a_reference_is_lost`, `::test_a_typed_code_finds_its_references`, `::test_prefix_is_upper_case_ascii` (Hypothesis) |
| 7 | A bad `group` or `q` is 422 `VALIDATION` naming the parameter | `::test_bad_filters_422` (12: `bid`, `REFUNDS`, empty, a space, `%`, `_`, `DRP-%`, `é`, 33 characters, a newline); unit `::test_reference_prefix_refuses_what_the_contract_refuses` (12) |
| 8 | Only the caller's own entries, by any filter | `::test_filters_show_only_own_entries` (two users with bids in one drop, both with a `-B01`: five filters, each sees only their own; a stranger finds nothing), `::test_a_broken_ref_never_shows_another_users_bid` (2 forgeries with the triggers off: never bob's drop or bid; a 500 that logs the entry id; `q` and `group` read without the line) |
| 9 | Bodies match the contract strictly (200 with all 8 types, each group, `q`, 422, 401) | `tests/contract/test_b24_responses_match_contract.py::test_b24_bodies_match_contract`; `tests/contract/test_b09e_schema.py` (the models' shapes = the contract's: parameters and the 200 schema) |
| 10 | The seven marks gone; a patch | `tests/contract/test_b17_v2_contract.py` (C42, C43 `_here`), `tests/unit/test_contract_marks.py`; `python -m tools.contract_marks` lists no B24 line; `make check` (drift) |
| 11 | (folded) `check()` refuses a non-integer `*Santim` | `tests/meta/test_contract_check_integers.py` (8: a `GET /wallet` body with `100.0` in each of 6 fields fails; lists, nesting, a bool, `fundingRatio`) |
| — | `label` unchanged | `tests/integration/test_wallet_api.py` (21, unchanged), `::test_fields_for_each_type`, `::test_dispute_refund_follows_its_debit` |

**Runs** (on battery, 15–20 %; load 2–4.6; no timing test among them):
- `make check` on `5c0c476` and again on `c8d5e98`: green — 3,458 passed, 1 skipped, 5 xfailed; import-linter 6
  kept.
- New slow files on `56c8a5d`: `test_ledger_presentation_api.py` + `test_b24_responses_match_contract.py`, 25
  passed (the first run found a test fault: one bidder can't bid twice running, `ALREADY_LEADING`; the helpers
  now add a rival, `56c8a5d`).
- Every contract file (they all go through the changed `check()`) + `test_wallet_api`, `test_demo_money_api`,
  `test_admin_users_api`, `test_cancel_refunds`: **244 passed**, 0 failed, 3 min 35 s.
- After the review fixes, on `c8d5e98`: `test_ledger_presentation_api.py` (27, with the `-B10` and the two
  forged-ref tests), `test_b24_responses_match_contract.py`, `test_wallet_api.py`, `test_cancel_refunds.py`: **57
  passed**, 1 min 12 s.
- `app/core/ledger_labels.py`: 100 % lines and branches. `bandit -r app/modules/wallet`: clean.

## 3. Reviews (on `56c8a5d`)

| Reviewer | BLOCKER | MAJOR | MINOR | NIT | Fixed in |
|---|---|---|---|---|---|
| ledger-money | 0 | 0 | 3 | 4 | `c8d5e98`: MINORs 1–3, NITs 1–2 |
| contract-keeper | 0 | 1 | 3 | 5 | `c8d5e98`: MAJOR 1, MINORs 1–3, NITs 1–3 |

concurrency-clock and security-privacy weren't run (no lock, no clock; no personal data added: `dropCode` and
`productName` are public, `q=` is already redacted in logs). No reviewer re-read `c8d5e98`; the slow files it
changed ran on it (§2).

**Fixed:**
- money MINOR 1: a line with no reference (only with the guards off) still fails the page with a 500 (a made-up
  reference would be worse), but now logs `wallet.ledger_line_unreadable` with its entry id and type (no personal
  data) for support; under `?q=` it is left out (a NULL never starts with anything), as the test pins.
- money MINOR 2: `::test_a_broken_ref_never_shows_another_users_bid` forges, with the triggers off, alice's
  BID_DEBIT naming bob's bid and alice's DISPUTE_REFUND giving back bob's entry fee (the case only
  `r.user_id = e.user_id` stops). Neither ever shows bob's drop or bid.
- money MINOR 3: the reversal join covers every refund, not only a DISPUTE_REFUND, so "a refund carries what it
  refunds" no longer rests on the ref its caller booked (same output today; one primary-key lookup per refund).
- money NIT 1: the integer test matches the rule's own message; NIT 2: `::test_bid_ten_is_b10`.
- contract MAJOR 1: the CHANGELOG's frontend note names `reference`'s and `dropCode`'s patterns, and the demo
  fixture they break (`DEMO-7K2Q9A`: `K`, `Q` aren't hex).
- contract MINOR 1: P2 was answered in drop-frontend's BACKLOG (F34 row, its `a121acf`): a whole code only. The
  planned `DR-` prefix rule (`DR-7K` → `DRP-7K`) is dropped from the code, the contract and the tests.
- contract MINOR 2: the plan's renumber list is every `grep -rn 0.13.12` hit; MINOR 3: the note says a free-text
  box must send only letters, digits and `-`, or show "no results" on the 422.
- contract NITs: "Frontend (admin)" and "Unchanged" lines; the joint plan's A9 as-built note; TDD's route row.

**Left:**
- money NIT 3: Crockford's look-alikes are read only in a whole code (`drp-7k2qo-e` finds nothing), as the
  contract describes; drop-frontend's answer covers no more.
- money NIT 4 (pre-existing since B09): `productName` and the label read `products.name` live, so renaming a
  product rewrites past history lines (references stay). A §4 row if history must be frozen.
- contract NIT: `app/modules/bids/README.md:86` still says `bid_labels` is for the wallet history (B20a's module;
  follow-up 2).
- contract NIT: any 5-character Crockford string reads as a drop code (`DRP7K` → `DRP-DRP7K`), as by-code reads
  it; harmless (no match lost).

## 4. Gates owed

At the owner's word (27 Nov 2026), no `make gate` / `make perf` / `make verify` ran.
- **`make gate`** on `task/B24` against `main` (base `abe303e`; after B20a's merge, against that). `make gate
  DRY=1` on `5c0c476`: 16 changed paths, **95 of 150 slow files, 1,387 of 2,365 slow tests**, "perf: no perf
  path changed". The wallet module reaches the bid concurrency files through `wallet.interface` and
  `invariants.interface`; the changed `check()` reaches every contract file. Of those, 268 ran here (§2: the 244
  include `test_b24_responses_match_contract`), and 57 again on `c8d5e98`.
- No `make perf`: no perf path changed (`app/modules/wallet` isn't one; `api.py` and the middlewares are
  unchanged). **B13b MAJOR 3** (wallet as bid-transaction code with no perf path) **kept for B24**, as for B16d,
  B16e and B19b: B24 changes only the ledger's read statement and the page's dataclass, nothing `debit`,
  `credit`, `spend` or `lock_wallet` run.

## 5. Decisions taken (the owner's standing approval, 27 Nov 2026)

P1 and P3–P9 as in the plan §6. **P2 (`q` and a typed drop code) was drop-frontend's call:** its answer (its
BACKLOG F34 row, `a121acf`, 28 Nov 2026) is a reference prefix ignoring case, or a whole drop code read as by-code
reads it, "nothing else". Built so; the planned `DR-` prefix rule was dropped before the merge (contract-keeper
MINOR 1).

## 6. Deviations

- The plan's `LedgerGroup` Literal lives in core (`app/core/ledger_labels.py`), not in `schemas.py`: the type flows
  from the group map to the response model, and no pinning test is needed.
- `reference` and `dropCode` carry their patterns in the pydantic model too (`test_b09e_schema` compares the
  generated schema with the contract), and `q` its explicit lengths beside the pattern.
- Test helpers bid in turns with a rival (a single bidder gets `ALREADY_LEADING`).
- The reversal join covers every refund (plan: DISPUTE_REFUND only), and the planned `DR-` prefix reading is
  dropped (both from the reviews, above).
- `docs/tdd.md`'s route row and `docs/v2-joint-plan.md`'s A9 (an as-built note) changed, outside the planned
  files.

## 7. Follow-ups

1. **`productName` read live** (money NIT 4): if past history lines must keep the name they were booked under,
   a snapshot of the name (a migration on `ledger_entries` or a product-name history). No task; the owner's call.
2. **`bids.interface.bid_labels` has no caller left** (the router read it; the page statement reads the bid
   itself). It is B20a's module, so B24 left it: remove it (and `BidLabel`, and `app/modules/bids/README.md:86`'s
   line) at the next task that touches `app/modules/bids` (`drops.product_names` keeps its claims caller).
3. **drop-frontend:** sync 0.13.12 (the CHANGELOG's frontend note: the marks table, the last marked query
   parameter, `LedgerEntry` mocks with the five fields and the two patterns (its `DEMO-7K2Q9A` fixture fails),
   the wallet mock's filters). V10 reads the fields.
4. **`q` in traces** is B23a's follow-up 2 (B12a's row): `q=` is redacted in logs (`app/shared/redaction.py`), not
   yet in span attributes. A ledger `q` is 1–32 letters, digits and `-`, so a typed phone number can reach it.

## Board changes for the merge

For /pm to apply at the merge. This session edits neither `docs/tasks/README.md` nor `BACKLOG.md`. These come from
the project-lead's close (read-only, 28 Nov 2026), with the reviews on `56c8a5d` and the fix `c8d5e98`.

**BACKLOG §1, add:**
- [ ] **B24** — reviews on `56c8a5d`: ledger-money 0 BLOCKER, 0 MAJOR, 3 MINOR, 4 NIT; contract-keeper 0, 1 MAJOR, 3
  MINOR, 5 NIT; concurrency-clock and security-privacy not run (no lock, no clock; a read of the caller's own rows).
  Fix `c8d5e98` (money MINORs 1–3, NITs 1–2; contract MAJOR 1, MINORs 1–3, NITs). No reviewer re-read it; `make
  check` 3,458 passed on `c8d5e98`, the changed slow files 57 passed on `c8d5e98`; `make gate` owed (§3). No BLOCKER
  or MAJOR open. Left: money NIT 3 (look-alikes read only in a whole code; documented), NIT 4 (`productName` read
  live: §4, the admin product route row); contract NITs `app/modules/bids/README.md:86` (§4 B21) and "any 5-character
  Crockford string reads as a drop code" (kept: `GET /drops/by-code` reads it so)

**BACKLOG §2, add:**
- [ ] drop-frontend syncs contract 0.13.12 (B24; 0.13.13 if B20a merges first). The generated marks table loses
  `GET /wallet/ledger ?group` / `?q` and the five `LedgerEntry` properties. No B24 mark is left, and no marked query
  parameter is left in the contract, so `implemented.test.ts`'s marked-query case needs a synthetic fixture, or goes.
  Every `LedgerEntry` mock carries `group`, `reference`, `dropCode`, `productName` and `bidNumber` (null where the
  CHANGELOG's table says). Mock values match the two new patterns: `reference`'s tails are upper-case hex, so the
  `DEMO-7K2Q9A` fixture in `mocks/areas/wallet/fixtures.ts` fails; `dropCode` follows `DropSummary.code`. The wallet
  mock serves `group`, `q` (a whole drop code read as by-code reads it) and their 422s. Filter only against a 0.13.12
  server (deploy: server first). F34's `q` question is answered as built (its PM was told the matching and the mock
  notes by B24's session, 28 Nov 2026). Told by /pm, <date> — B24 report §7, CHANGELOG 0.13.12 (contract-keeper
  MAJOR 1) — before V10's Transactions screen reads the fields

**BACKLOG §2, reword (the 0.13.9 sync row):**
- Current: "so `implemented.test.ts`'s marked-query case needs another marked parameter (e.g. `GET
  /wallet/ledger?group`)"
- New: "so `implemented.test.ts`'s marked-query case needs another marked parameter (none is left once it syncs
  0.13.12: a synthetic fixture, or the case goes; CHANGELOG 0.13.12)"

**BACKLOG §3, edit (no new row).** The owed `make gate` row:
- "B16d, B19a, B27, B16e, B19b, B23a and B26a: `make gate`" → "B16d, B19a, B27, B16e, B19b, B23a, B26a and B24:
  `make gate`"; "all seven merge without it" → "all eight merge without it".
- "`make gate DIFF=12a1bd2..f6b45b0` (main before B16d's merge to B26a's merge `f6b45b0`; B26a's gate falls inside
  it; its perf is B26a's row below)" → "`make gate DIFF=12a1bd2..<B24's merge>` (main before B16d's merge to B24's
  merge; B26a's and B24's gates fall inside it, and B20a's if it merges first; B26a's perf is B26a's row below)".
- After "`make gate DIFF=ebcdb1c..b35ab73` if run on its own", insert: "; B24's branch alone: 16 changed paths, 95 of
  150 slow files, 1,387 of 2,365 slow tests (`make gate DRY=1` on `5c0c476`, base `abe303e`): `make gate DIFF=<B24's
  merge>^1..<B24's merge>` if run on its own".
- "B16d, B27, B16e, B19b and B23a need none (no perf path, no migration; B23a: … bid-transaction files; B13b MAJOR 3
  kept;" → "B16d, B27, B16e, B19b, B23a and B24 need none (no perf path, no migration; B23a: … bid-transaction files;
  B24: `app/modules/wallet`'s ledger read, `app/core/ledger_labels.py` and the contract tests' `check()`, 'perf: no
  perf path changed'; B13b MAJOR 3 kept for both;".
- Ran instead, after "`test_result_api.py` 12),", insert: "B24's 25 new slow tests and 244 more (every contract file,
  `test_wallet_api`, `test_demo_money_api`, `test_admin_users_api`, `test_cancel_refunds`) green on `56c8a5d`, its
  changed slow files 57 passed on `c8d5e98`,".
- In the `make check` list, add "B24 3,458 passed on `c8d5e98`".
- "— B16d, B19a, B27, B16e, B19b, B23a and B26a reports" → "— B16d, B19a, B27, B16e, B19b, B23a, B26a and B24
  reports".

The B13b row on the owner's calls (MAJOR 3): after "**kept** for B19b (the owner's standing approval, 27 Nov 2026,
its D4: `app/modules/public_log` only, no perf path, quoted in its report §4)", append "; **kept** for B24 (the
owner's standing approval, 27 Nov 2026, its P8: the ledger's read statement and page dataclass in
`app/modules/wallet` only, nothing `debit`, `credit`, `spend` or `lock_wallet` run, quoted in its report §4)".

**BACKLOG §4:**
- **Remove `### B24`** and its row "Ask drop-frontend whether `?q=` also matches a typed drop code (`DR-7K2Q9` vs the
  reference `DRP-7K2Q9-…`) — B17 contract-keeper (left) — at B24's scope". Answered by drop-frontend (its BACKLOG F34,
  commit `a121acf`, and its PM's message, 28 Nov 2026) and built: CHANGELOG 0.13.12.
- **`### B21`, add:**
  - [ ] `bids.interface.bid_labels` and `BidLabel` (`app/modules/bids/labels.py`) have no caller since B24: the
    ledger's page statement reads the bid itself, and no test calls them. Remove them, their two exports in
    `app/modules/bids/interface.py` and the B09 line in `app/modules/bids/README.md:86` ("for wallet history
    labels"). `drops.product_names` keeps its claims caller — B24 report Follow-ups 2, B24 contract-keeper NIT (left)
    — the next task that changes `app/modules/bids` (B20a if it is still open when B24 merges, else B21)
- **`### B12a`, the `scrub_span` row:** "keep a typed by-code path and a `/winners?q=` search" → "keep a typed by-code
  path, a `/winners?q=` search and a `/wallet/ledger?q=` search (B24: 1–32 letters, digits and `-`, so a typed phone
  number fits)". After "B23a security-privacy MINOR 3's rest (report Follow-ups 2)", add "; B24 report Follow-ups 4".
- **No task yet:**
  - **Remove** "Integers in every contract check: `tests/contract/test_b05_responses_match_contract.check()` fails
    when a `*Santim` value isn't a JSON integer …". Done by B24: `_santim_are_integers` in `check()`, for `*Santim`
    keys only, tested by `tests/meta/test_contract_check_integers.py`.
  - **Reword** "Six specs' Gates still say `make verify` (B16b, B20, B21, B22, B24, B25; B16a's, B19's, B23's and
    B26's read as `make gate`; B19b's, B23a–e's, B26a's and B26b's specs say it)" → "Five specs' Gates still say
    `make verify` (B16b, B20, B21, B22, B25; B16a's, B19's, B23's and B26's read as `make gate`; B19b's, B23a–e's,
    B24's, B26a's and B26b's specs say it)". B20a's close edits the same row: whichever is applied second rebases
    the count.
  - **The admin product route row:** before " — B17 report, B19a report Follow-ups 2 and 6", insert "; with it,
    whether a product's name is frozen per drop: the ledger's `productName` (and its labels since B09) is read live
    from `products.name`, so renaming a product rewrites past history lines — B24 ledger-money NIT 4 (left)".

**At the merge (not a row):** if B20a merges first, B24 takes 0.13.13: renumber every `grep -rn 0.13.12` hit (plan
§5) and the §2 row above. `task/B20a`'s `info.version` is also 0.13.12. Expect a text conflict in
`tests/contract/test_b17_v2_contract.py` and `contracts/CHANGELOG.md` (different rows, the same file heads).

**README "Next up"** (the project-lead's block; Parked unchanged):

```
Updated 28 Nov 2026, main `<B24's merge>` (contract 0.13.12, migration head 0016). M1 left: B16b (the sender ID).
M2: B20a → B21 (B26b with V14). M3: B22 → B25; B23b–e.

- **In flight:** B20a — at its plan gate, own worktree (no migration; contract 0.13.13 after B24's merge; perf
  required, owed at your word); splits B20 into B20a–c.
- **Next:** [B23e](B23e/spec.md) — the share page `/d/{code}`: OG HTML, a 302 to the app, its ingress route, the
  share `url` and `shareHost`'s `x-pending` (M, ~2 h + gates, assumed). Your order's first part ready beside B20a.
- **Then:** B21 (spec exists) once B20a merges (M2's path); B20b (the tick, 0017 on `users`) and B20c (safer play,
  the guard) after B20a; [B23b](B23b/spec.md) after B26a's perf; [B23d](B23d/spec.md), [B23c](B23c/spec.md).
- **Alongside, own session:** none (B20a and B23e are the two sessions; they share only `openapi.yaml`,
  CHANGELOG and `test_b17_v2_contract.py`: the first merged takes 0.13.13).
- **Your asks:** Parked lines for B23 and B26 (split, like B19's; B20's at B20a's merge); B26a's `make perf
  AB=cf43158` on AC power (B23b and B20a's A/B wait); `.env`'s two empty lines, if still there.
- **Owed before launch:** BACKLOG §3 — demo: `make gate DIFF=12a1bd2..<B24's merge>`, B16's, B16/B16c/B16a/B18a/
  B19a/B26a perf, a full `make verify`, rule 11; staging: B19a's and B26a's deploys; pilot: B18 A/B, B21 knee;
  launch: handles; B12.
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.11 (0.13.11 with F37) and 0.13.12 (its `DEMO-7K2Q9A`
  fixture fails the pattern); V14 → B26b, B25; AfroMessage sender ID → B16b; request 021 (proposed) → B22.
```

**Next (the project-lead's pick):** B23e — the share page `/d/{code}` · M (~2 h + gates, assumed); then B21 once
B20a merges, B20b / B20c, B23b after B26a's perf.

**Owner asks:** merge `task/B24` (`make gate` owed, §3); Parked lines for B23 and B26; B26a's `make perf AB=cf43158`
on AC power; `.env`'s two empty key-path lines, if still there.

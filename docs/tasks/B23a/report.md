# B23a report — `GET /winners`

Branch `task/B23a` from main `ebcdb1c` (contract 0.13.9, migration head 0015), in worktree `b23a-0fb489`, run in
parallel with B26a (handshake for every slow run). Plan auto-approved under **the owner's standing approval (27 Nov
2026)**; its §6 answers (D1–D8) are the recommended ones. Not pushed, not merged.

## 1. What changed

- **`GET /winners?cursor&q=`** (`app/modules/public_log`: `router.list_winners`, `service.winners` /
  `decode_winners_cursor` / `winners_search` / `gross_spend`, `repo._WINNERS` / `limit_statements`): drops won
  (AWARDED, FULFILLED, FORFEITED: O23), newest `closed_at` first, ties by id descending, pages of 20, the 14-field
  `Winner`. One of four fixed statements (with or without the cursor, with or without `q`) joins the product, the
  award, its bid and the winner's registration.
  - `winnerHandle` = the handle hashed with the winning bid (= `DropResult.winnerHandle`, D2).
  - `winnerBidsUsed` / `winnerSpentSantim` = the registration's, through one `gross_spend` (also used by
    `DropResult` and `mine` now): entry fee + bid fees, gross, before any refund (BACKLOG §4's B19b row).
  - `winnerPhoneMask` through `users.public_identities`, read now (current opt-in, rule 11).
  - `deliveryPhotoUrl` always null (B23c); `awards.proof` is never read.
  - `q` (trimmed, 1–60, no Cc/Cf character) = the product name (ILIKE, `\ % _` escaped) or the exact code
    (`core.drop_codes.parse`, D3). It reads no `users` column: no search by phone (O23).
  - The cursor is canonical base64url JSON `{c: closed_at ms, i: id}`; any other spelling → 422. Not bound to
    `q` (D4).
  - Broken awards (no registration, a winning bid of another user or drop, no `closed_at`; only with the guards
    off, each reported by an invariant) are left out (D5).
  - Public (no auth dependency). A per-process cap of its own (`PUBLIC_LOG_MAX_IN_FLIGHT` in size, made on the
    first read, so `api.py` is unchanged) and a 2 s statement limit (`SET LOCAL` via `set_config(…, true)`); over
    either → 503 + `Retry-After: 1`.
- **Ingress** (`infra/deploy/nginx/templates/drop-public.conf.template`, its README): `location = /v1/winners` with
  the public log reads' per-address limit (`$drop_log_read_key`) and `error_log … emerg` (`?q=` is free text).
- **Redaction** (`app/shared/redaction.py`): a `q=` query value is scrubbed like `code=` (logs, Sentry).
- **Contract 0.13.11** (patch; CHANGELOG heading "0.13.x (B23a)" until the merge order is known). **Version rule:
  `info.version` never goes backwards on main, so whichever of B23a and B26a merges first takes 0.13.10.** If B26a
  merges first (the plan), only the heading becomes "0.13.11". If B23a merges first, change 0.13.11 → 0.13.10 in
  `contracts/openapi.yaml:4`, the CHANGELOG heading and its "0.13.11" mentions, `app/modules/public_log/README.md`,
  `tests/contract/test_b17_v2_contract.py` (three comments), `tests/contract/test_b23a_responses_match_contract.py`
  (docstring) and this report; B26a then takes 0.13.11. `/winners` and
  `Winner` unmarked and described; the 503; `Winner.code`'s pattern; `Winner.deliveryPhotoUrl` pending B23c; the
  rate-limit list names `GET /winners`; **every other B23 mark retagged** B23b / B23c / B23d / B23e (the split, D1).
  No `ErrorCode`, WS, golden CSV or migration change.
- **Specs:** `docs/tasks/B23a`–`B23e/spec.md` (the split), B23's spec marked as the umbrella, its Gates reworded to
  `make gate`.

## 2. Criteria ↔ evidence

| # | Criterion | Evidence |
|---|---|---|
| 1 | Only won drops listed | `test_b23a_winners_api.py::test_lists_won_drops_only` |
| 2 | Newest first, ties by id, pages, cursor walk | `::test_newest_first_and_pages`; `test_b23a_responses_match_contract.py::test_page_size_is_the_contract_s` (20 = `maxItems`) |
| 3 | Bad cursor / `q` → 422 naming the parameter | `test_b23a_winners.py::test_bad_cursor_is_422` (24 cases, incl. non-canonical spellings), `::test_bad_q_is_422` (11), `::test_cursor_round_trip_any` (Hypothesis); `test_b23a_winners_api.py::test_bad_params_422` (7) |
| 4 | 14 fields = the result's and the product's | `::test_item_fields_match_result_product_and_ledger`, `::test_missing_sizes_are_null` |
| 5 | Spend = entry fee + bid fees = ledger debits, integers | `::test_item_fields_match_result_product_and_ledger`, `::test_lists_won_drops_only` (all three statuses), `::test_a_winner_registered_elsewhere_is_listed_once` |
| 6 | Mask only while opted in, current choice | `::test_mask_follows_current_opt_in` |
| 7 | `q`: name or exact code; never a phone, handle or user id | `::test_q_name_and_code`, `::test_q_never_matches_a_phone`; unit `::test_search_pattern_and_code`, `::test_like_pattern_escapes`, `::test_a_phone_number_is_only_a_name_search` |
| 8 | No delivery photo, never the proof | `::test_no_delivery_photo_yet` |
| 9 | Authorization ignored | `::test_authorization_ignored` |
| 10 | Over the cap / past the time limit → 503 | `::test_winners_are_capped` (own cap, the log unaffected and back), `::test_a_slow_read_is_503` (the pooled connection keeps `statement_timeout = 0`) |
| 11 | Answers validate against the contract (200, 422, 503) | `test_b23a_responses_match_contract.py::test_b23a_bodies_match_contract` |
| 12 | Marks built / pending / retagged; none names B23 | `test_b17_v2_contract.py` (C30, C32–C36, `test_no_b23_mark_left`), `test_routes_match_contract.py`, `make openapi` ("contract drift: OK") |
| — | Broken awards left out | `::test_broken_awards_are_left_out` |
| — | Ingress routes it, limits it per address, logs `emerg` | `tests/ingress/test_ingress.py::test_public_log_reads_are_limited_per_address`, `::test_the_winners_location_logs_emerg_only`, `::test_everything_else_is_404_at_the_edge` (`/v1/winners/`, `/v1/winnersx`) |
| — | `q=` redacted | `tests/unit/test_observability.py::test_search_text_redacted` |

**Runs (27 Nov 2026, on battery: no timing claims):**
- `make check` on `7ed86e7`: 3,375 passed, 1 skipped, 5 xfailed; import-linter 6 kept. Only test files changed
  after it (`7f3ab96`).
- Slow files, each run with B26a's go: on `6c1aebb` the two B23a files, 19 passed. On `7ed86e7`: 164 passed,
  2 failed, both test faults, fixed in `7f3ab96`. The contract test held the old shared cap. The ingress allowlist
  rows spent nginx's per-address zone, which `fresh` doesn't flush. Then `tests/ingress/test_ingress.py` and the
  contract file passed again on `7f3ab96` (110). **On the final code all 166 are green:**
  `test_b23a_winners_api.py` 20, `test_b23a_responses_match_contract.py` 1, `test_ingress.py` 109,
  `test_b19b_results_api.py` 24, `test_result_api.py` 12.
- `make openapi`: contract drift OK; marks B23b 2, B23c 4, B23d 7, B23e 2, none B23.

## 3. Reviews (on `6c1aebb`)

| Reviewer | BLOCKER | MAJOR | MINOR | NIT | Fixed in |
|---|---|---|---|---|---|
| ledger-money | 0 | 0 | 1 | 5 | `7ed86e7`: finding 1 (the MINOR) in part (this route's int checks; the repo-wide check left), findings 2–6 (all five NITs) |
| security-privacy | 0 | 0 | 3 | 3 | `7ed86e7`: MINOR 1 (ingress), MINOR 2 (own cap + time limit; the index left), MINOR 3 in part (`q=` redacted), NITs 1–2, NIT 3 in part (`/winners`' join; `_AWARD` left) |
| contract-keeper | 0 | 2 | 2 | 4 | `7ed86e7`: MAJOR 1 (ingress), MAJOR 2 (the four frontend tests), MINORs 1–2, NITs 1–4 |

concurrency-clock wasn't run (no lock; the only clock-like change is a statement time limit on a read). No
reviewer re-read the fixes; the slow files above ran on them.

**Left (follow-ups, §7):**
- security MINOR 2's index: a migration;
- security MINOR 3's OTel span scrub and Sentry `query_string`: B12a's row, pre-existing;
- money MINOR 1's repo-wide integer check in `check()`;
- security NIT 3's `_AWARD` alignment: B19b's read, optional;
- the B12b mask row, which `/winners` shares through `public_identities`.

## 4. Gates owed

At the owner's word (27 Nov 2026), no `make gate` / `make perf` / `make verify` ran.
- **`make gate`** on `task/B23a` against `main` (base `ebcdb1c`; after B26a's merge, against that). `make gate DRY=1`
  on `7f3ab96`: 22 changed paths, **79 of 147 slow files, 1,238 of 2,331 slow tests**, "perf: no perf path changed".
  `app/shared/redaction.py` reaches some slow files through `auth.interface`, but no perf test.
- No `make perf`: the gate says "no perf path changed" (`public_log` isn't one, `api.py` is unchanged). But
  `app/shared/redaction.py` is imported by `app/shared/logging.py`, a named perf path, so every request's log scrub
  runs the changed regex. The gate's rule reads changed files, not what a perf path imports. The change is one
  alternation (`|q`): no slowdown expected, not measured, covered by B16c's owed HTTP A/B (BACKLOG §3).

## 5. Decisions taken (the owner's standing approval, 27 Nov 2026)

D1–D8 as in the plan §6, with D8 changed by the security review: `/winners` got its own cap of the same size and a
statement limit, so it no longer shares the bid log's. Request 022 (delivery status) is left out and stays proposed.
It publishes a winner's delivery state, a product call; the owner is asked at B23c's plan gate (the Winner's
delivery fields).

## 6. Deviations

- The plan said `/winners` shares the log's cap and that the per-IP limit "is the ingress's". The reviews found
  the ingress didn't route the path at all: B23a adds the route (a file outside `public_log`, in `infra/`) and its
  own cap.
- `app/shared/redaction.py` changed (one alternation: `q`), outside the planned files.
- `public_log.service._winner` and `mine` now call `gross_spend` (the same figure, one formula). B19b's result
  tests pass on it.
- Criterion 5 (the ledger) is folded into criterion 4's test, plus two more.

## 7. Follow-ups

1. **An index for `/winners`** (security MINOR 2, plan §5). The sort and `q`'s ILIKE run unindexed. A migration:
   `drops (closed_at DESC, id DESC) WHERE status IN ('AWARDED','FULFILLED','FORFEITED')`, and a trigram index on
   `products.name` if search grows. B12c, before the pilot. Its load scenario (the Winners tab rush) too.
2. **`q` in traces and Sentry** (security MINOR 3, rest). `scrub_span` copies span attributes unscrubbed, and
   OTel's `http.url` carries the unquoted query, `?q=` included. Sentry's raw `request.query_string` misses
   percent-encoded numbers. `q=` is now redacted wherever `scrub_text` runs, but not in span attributes. Add to
   B12a's row (by-code paths): scrub string attributes after `unquote_plus`, and drop or scrub
   `request.query_string`. **Before traces are on in any hosted environment** (MAJOR then, the reviewer says).
3. **The mask of a CLOSED / SUSPENDED winner** (B12b's row): `/winners` reads through `public_identities`, so
   B12b's ACTIVE-only filter covers it. B12b's test should add a `/winners` assertion.
4. **Integers in every contract check** (money MINOR 1, the repo-wide part): have
   `tests/contract/test_b05_responses_match_contract.check()` fail when a `*Santim` value isn't a JSON integer
   (e.g. `parse_float` that raises). No task yet.
5. **`DropResult`'s award join** (security NIT 3, optional): `_AWARD` lacks `b.user_id = a.winner_user_id`, as
   `/winners` now has. A broken row only. No task yet.
6. **drop-frontend:** sync 0.13.11 (the CHANGELOG's four tests and the mock). Request 011's status: part, the list
   (the photo B23c). 013 → B23e, 017's receipts → B23b. 022 stays proposed.

## Board changes for the merge

For /pm to apply at the merge (this session edits neither `docs/tasks/README.md` nor `BACKLOG.md`). The
project-lead's close (read-only, 27 Nov 2026), with the reviews on `6c1aebb`.

**BACKLOG §1, add:**
- [ ] **B23a** — reviews on `6c1aebb`: ledger-money 0 BLOCKER, 0 MAJOR, 1 MINOR, 5 NIT; security-privacy 0, 0, 3
  MINOR, 3 NIT; contract-keeper 0, 2 MAJOR, 2 MINOR, 4 NIT; concurrency-clock not run (no lock; one statement time
  limit on a read). Fixes `7ed86e7` (money MINOR 1's route half, NITs 2–6; security MINORs 1–2, MINOR 3 in part,
  NITs 1–3; contract MAJORs 1–2, MINORs 1–2, NITs 1–4) and `7f3ab96` (two test faults: the contract test's cap, the
  ingress zone). No reviewer re-read them; `make check` 3,375 passed on `7ed86e7`, the 166 slow tests green on the
  final code; `make gate` owed (§3). No BLOCKER or MAJOR open. Left: security MINOR 2's index (B12c), MINOR 3's
  span and Sentry half (B12a), NIT 3's `_AWARD` half (B23c); money MINOR 1's repo-wide half (§4, no task yet)

**BACKLOG §2, add:**
- [ ] drop-frontend syncs contract 0.13.11 (0.13.10 if B23a merges before B26a: §1's version rule): the generated
  marks table loses `GET /winners` and `Winner`, gains `Winner.deliveryPhotoUrl` (B23c), retags every other B23 mark
  to B23b–B23e; four tests (`implemented.test.ts`'s and `sync-contracts.test.mjs`'s `"GET /winners": "B23"` case,
  the winners mock's errors gain `503: ["INTERNAL"]`, `e2e/live-backend.smoke.ts` shows "Recent winners" against a
  server with a won drop); the winners mock matches a code exactly (read leniently), trims `q`, serves the 422s, the
  503 and `deliveryPhotoUrl: null`; F31 treats a 404 as "not yet"; deploy order: the server and the ingress first.
  Request 011: the list in contract (the photo consent B23c's); 013 → B23e, 017's receipts → B23b, 022 stays
  proposed — told by /pm, <date> — B23a report §7.6, CHANGELOG 0.13.11 — before its Winners tab reads the served
  list

**BACKLOG §3, edit:**
- **The owed `make gate` row** (no new row): "B16d, B19a, B27, B16e and B19b" → "B16d, B19a, B27, B16e, B19b and
  B23a"; "all five" → "all six"; `DIFF=12a1bd2..9ec9ae5` (… to B19b's merge) → `DIFF=12a1bd2..<B23a's merge>` (if
  B26a merges first, the range spans it too); add "B23a's branch alone: 79 of 147 slow files, 1,238 of 2,331 slow
  tests (`make gate DRY=1` on `7f3ab96`, base `ebcdb1c`): `make gate DIFF=<B23a's merge>^1..<B23a's merge>` if run
  on its own"; "B16d, B27, B16e and B19b need none" → "… B19b and B23a need none (B23a: `public_log`,
  `redaction.py`, the ingress; 'perf: no perf path changed'; none of B13b MAJOR 3's bid-transaction files)"; Ran
  instead, add "B23a's slow files, 166 passed on the final code (`test_b23a_winners_api.py` 20,
  `test_b23a_responses_match_contract.py` 1, `tests/ingress/test_ingress.py` 109, `test_b19b_results_api.py` 24,
  `test_result_api.py` 12), `make check` 3,375 passed on `7ed86e7` (`7f3ab96` changed two slow test files only)";
  add B23a to the reports named.
- **The B16c HTTP perf row**, append: "B23a's `app/shared/redaction.py` (one alternation, `|q`, in `_QUERY_SECRET`,
  which `app/shared/logging.py` runs on every request's log line) falls inside that A/B when it runs on main after
  B23a's merge, so it needs no run of its own (the gate's perf rule reads changed files, not what a perf path
  imports). No slowdown expected; not measured."

**BACKLOG §4:**
- **Remove `### B23`** and its rows "A missing image size" (done: B23a D7, said in the CHANGELOG;
  `MyDropRow.product.imageSmall` already reads "Null without one"), "`Winner.winnerSpentSantim` … `public_identities`"
  (built: `gross_spend`, criteria 5–6) and "011" (the list built; the rest moves below).
- **Add `### B23b`:**
  - [ ] 017, part: bid receipts (`MyDropState.bids`) — plan Appendix B — after B26a's gates
- **Add `### B23c`:**
  - [ ] 011, rest: the winner's photo consent (the list is served since B23a) — plan Appendix B
  - [ ] The delivery photo (moved unchanged): served from DROP's host only, re-encoded without metadata,
    unpublished within a minute of a withdrawn consent, never a proof URL — B17 security-privacy, 0.13.0's photo
    rules
  - [ ] 022: a public delivery status on `Winner` (proposed by drop-frontend): the owner's product call (it
    publishes a winner's delivery state), asked at B23c's plan gate; stays proposed until then — B23a plan D6,
    report §5
  - [ ] `DropResult`'s `_AWARD` join lacks `b.user_id = a.winner_user_id` (`/winners`' join has it); a broken row
    only (guards off) — B23a security-privacy NIT 3, report Follow-ups 5 — optional, with B23c's change to
    `public_log/repo.py`'s winners read
- **Add `### B23d`:**
  - [ ] `recipient_name` into the log redaction's keys (moved unchanged) — B17 security-privacy
  - [ ] B23d needs a migration: 0011's update guard refuses any `recipient_name` change ("this prize claim column
    never changes") and the column is `NOT NULL`; the editable name and `confirmedAt` need a new migration, after
    B26a's 0016 (never edit 0011) — the lead, at B23a's close — at B23d's scope
- **Add `### B23e`:**
  - [ ] 013: the https share page — plan Appendix B
  - [ ] `Config.links.shareHost`'s `x-pending` removed when the share page is served — B18 contract-keeper
- **B12a, replace the span-attributes row:**
  - [ ] `scrub_span` (`app/shared/observability.py`) copies span attributes unscrubbed, so `http.target`,
    `url.path` and OTel's `http.url` (its query unquoted) keep a typed by-code path and a `/winners?q=` search, and
    Sentry's raw `request.query_string` misses a percent-encoded number. Fix: `redaction.scrub` over string
    attributes after `unquote_plus`, and drop or scrub `request.query_string` — B19a security-privacy MINOR 1's
    optional half (report Follow-ups 4); B23a security-privacy MINOR 3's rest (report Follow-ups 2) — before traces
    or Sentry are on in any hosted environment, staging included (a MAJOR then, the reviewer says;
    `OTEL_EXPORTER_OTLP_ENDPOINT` defaults to empty)
- **B12b, the CLOSED/SUSPENDED mask row:** "(bid log, live view, and since 0.13.9 `winnerPhoneMask`)" → "(bid log,
  live view, `DropResult.winnerPhoneMask` since 0.13.9 and `Winner.winnerPhoneMask` since B23a, both through
  `public_identities`)"; add "its test asserts `GET /winners` too — B23a report Follow-ups 3".
- **B12c, add:**
  - [ ] An index for `GET /winners` (its sort and `q`'s ILIKE run unindexed): a migration, `drops (closed_at DESC,
    id DESC) WHERE status IN ('AWARDED','FULFILLED','FORFEITED')`, and a trigram index on `products.name` if search
    grows; a B12 load scenario for the Winners tab rush. `drops` is a bid-transaction table, so B13d's rule runs
    every perf test — B23a security-privacy MINOR 2's rest, plan §5, report Follow-ups 1 — before the pilot, after
    B26a's 0016
- **No task yet:** "Eight specs' Gates … (B16b, B20, B21, B22, B23, B24, B25, B26; B16a's and B19's read…)" →
  "Seven … (B16b, B20, B21, B22, B24, B25, B26; B16a's, B19's and B23's read as `make gate` at their plans; B19b's
  and B23a–e's specs say it)" (B26 drops off at B26a's merge: its branch rewords B26's Gates); add:
  - [ ] Integers in every contract check: `tests/contract/test_b05_responses_match_contract.check()` fails when a
    `*Santim` value isn't a JSON integer (e.g. a `parse_float` that raises); B23a's own test checks its fields —
    B23a ledger-money MINOR 1's repo-wide half, report Follow-ups 4 — the next task that changes that file (B24's
    `LedgerEntry` amounts fit, assumed)
  - The B13c row's server-side bounds: add "`/winners`' 2 s `statement_timeout` (B23a)".

**README "Next up"** (Parked and Owner's notes unchanged):

```
Updated <d Mon yyyy>, main `<B23a merge>` (contract <0.13.10 | 0.13.11>, migration head 0015). M1 left: B16b (the
sender ID). M2: B26a → B20 → B21 (B26b with V14). M3: B22 → B25; B23b–e; B24.

- **In flight:** B26a — plan gate, own worktree (migration 0016, the next contract patch): waits for you on the
  golden diff and the dropped hard-stop CHECK.
- **Next:** [B23e](B23e/spec.md) — the share page `/d/{code}` and its ingress route (M, ~2 h + gates, assumed).
  Your order (B23's parts); the only one ready with no migration beside B26a's 0016.
- **Then:** [B20](B20/spec.md) — join while live, once B26a merges (blocks B21, B22, B25); [B23b](B23b/spec.md) —
  receipts, after B26a's gates (perf); [B23d](B23d/spec.md), [B23c](B23c/spec.md) — migrations after 0016.
- **Alongside, own session:** none (B26a and B23e are the two sessions).
- **Your asks:** park B23 as split (a line like B19's); at B26a's gate, the golden diff (3 CSVs) and dropping
  `drops`' hard-stop CHECK; delete `.env`'s two empty key-path lines (main's `make check` is red until then).
- **Owed before launch:** BACKLOG §3 — demo: `make gate DIFF=12a1bd2..<B23a merge>`, B16's, B16/B16c/B16a/B18a/B19a
  perf, a full `make verify`, rule 11; staging: B19a's deploy; pilot: B18 A/B, B21 knee; launch: handles; B12.
- **Waiting on others:** drop-frontend's V5a sync of B26a's golden patch → B26a's merge; its 0.13.9 and B23a syncs;
  V14 → B26b, B25; AfroMessage sender ID → B16b; request 021 (proposed) → B22.
```

"Your asks" drops "B23's split at its gate, and request 022 in or later" (D1 taken under the standing approval; 022
waits at B23c's gate, §4) and adds "park B23". If /pm writes the board before the owner's merge yes, add "merge
`task/B23a` (`make gate` owed at your word, §3)". 022 leaves "Waiting on others" (an owner call, not an outside
wait). No spec needs a board edit; B23b's board line "waits for B23a, B26a (no spec)" clears when B26a merges.

**The lead's next pick:** B23e, the share page (M, ~2 h + gates, assumed): the only B23 part ready with no migration
beside B26a's 0016 (B23b waits on B26a's gates; B23c and B23d need migrations, B23d because of 0011's guard). Perf
only if it adds a router to `api.py`. It overlaps B26a in `app/shared/config.py`, the `Config` schema,
CHANGELOG/`info.version` and `test_b17_v2_contract.py`: run it as B23a ran. Then B20 (once B26a merges), B23b, B23d,
B23c. **Asks for the owner:** merge `task/B23a`; a Parked line "B23 — superseded: split into B23a (merged <sha>) and
B23b–B23e"; B26a's golden diff and CHECK; `.env`'s two empty lines.

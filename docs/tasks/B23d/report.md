# B23d report — the claim's typed recipient name (O16)

Branch `task/B23d` from main `b6c36a8` (contract 0.13.14, migration head 0016), in worktree `b23d-c3f939`, run in
parallel with B21a (a handshake for every slow run). Contract **0.13.16** (B21a takes 0.13.15 and merges first: the
CHANGELOG heading reads "0.13.x (B23d)" until then). Migration **0017**. Plan auto-approved under **the owner's
standing approval (27 Nov 2026)**; its §3 answers (D1–D13) are the recommended ones. Not pushed, not merged.

## 1. What changed

- **`POST /awards/{dropId}/claim {contactPhone, recipientName?}`** (`app/modules/claims`):
  - An account **without** a KYC name (made by phone) types the name on its first call (`CLAIM_NAME_RULE`; none →
    422 `NAME_REQUIRED`, outside the rule or `null` → 422 `VALIDATION`). Later calls replace it or, left out, keep it
    (D1), while `nameEditable`.
  - An account **with** a KYC name: `recipientName` sent → 422 `NAME_LOCKED` (D2); otherwise copied as before.
  - The state and the deadline are checked first (409 `INVALID_STATE`), then the name.
  - Audit rows carry `nameTyped` (`claim.details_confirmed`) and `nameChanged` (`claim.contact_changed`, now also
    written when only the name changed), never the name. The request hash covers what was sent (`ClaimIn.hashed`,
    `exclude_unset`): a B10 key still replays.
- **`Claim`** gains `nameEditable`, `detailsEditable`, `confirmedAt` in every answer (GET, POST, callback, the call
  desk's attempt and PATCH), worked out on the DB clock (`core.claims.details_editable`, `name_editable`: D9, D11).
  `recipientName` is never the text "None" (the view after a purge).
- **`core.claims`** (pure, tests first): `claim_name`, `NameRefusal`, `details_editable`, `name_editable`.
- **Migration 0017** (`prize_claims` only, plus `claim_contact_attempts` read by the backfill):
  - `name_typed boolean NOT NULL DEFAULT false`, `confirmed_at timestamptz NOT NULL` (backfilled as
    `LEAST(round_started_at, first call)`, with `prize_claims_guard` disabled around that one UPDATE and enabled
    again in the same transaction: D4), `recipient_name` nullable;
  - CHECKs `prize_claims_name_until_purge` (NULL exactly when a typed name was purged) and
    `prize_claims_typed_name_length` (3–60: D6);
  - `guard_prize_claim()` redefined (the same trigger): a claim starts with a name and `confirmed_at` at the DB
    clock; `name_typed` and `confirmed_at` never change; a KYC name never changes; a typed one only before
    DELIVERY_AGREED, and NULL only in the purge's own update. 0011's award guard, `awards_guard` and the fulfilment
    flag trigger are untouched (D5).
  - Downgrade: refuses while a typed name was purged, restores 0011's body verbatim, drops the columns and CHECKs.
- **The purge** sets a typed name to NULL with the phone; a KYC name stays (D7).
- **`app/shared/redaction.py`**: `recipient_name` / `recipientname` are sensitive keys (BACKLOG §4 B23d row).
- **`app/shared/errors.py`**: `NAME_REQUIRED`, `NAME_LOCKED`.
- **Contract 0.13.16**: B23d's six marks and the operation's pending change removed; the three fields required;
  the claim route's text says which call needs the name (D1), `nameEditable` names the deadline (D11); wording in
  `AdminClaimRow.recipientName`, `Config.claimName`, `idChecked`. CHANGELOG entry "0.13.x (B23d)".
- **Docs:** `app/modules/claims/README.md`.
- **After the reviews** (`8dcba4d`): `with_personal` fills the three fields when a key stored before B23d is
  replayed; 0017 gives `confirmed_at` a DB-clock default (ms) after the backfill, so "migrate, then the server"
  has no failure window; `ClaimIn.recipientName` carries its lengths into the generated schema; the contract
  states the checks' order (body rules → state → name) and that the name can't change from DELIVERY_AGREED on.

## 2. Criteria ↔ evidence

Plan §2's twelve criteria, each with its tests (all green on `8dcba4d`, §2.1):

| # | Criterion (short) | Evidence |
|---|---|---|
| 1 | Phone account: first claim needs a name (NAME_REQUIRED, nothing written); with one → DETAILS_CONFIRMED | `test_b23d_claim_name.py::test_phone_account_needs_a_name`, `::test_phone_account_claims_with_a_typed_name`; `test_phone_account_identity.py::test_phone_winner_confirm_needs_a_name_422` (now NAME_REQUIRED) |
| 2 | A name outside the rule → 422 VALIDATION, nothing written | `test_b23d_claim_name.py::test_a_name_outside_the_rule_is_422` (7 cases); `tests/unit/test_claim_schemas.py` (allows 7, refuses 14 incl. Ethiopic numerals, full-width digits, RLO, NBSP, zero-width space; null and non-strings); `tests/contract/test_b23d_request_schema.py` (schema and `ClaimIn` agree) |
| 3 | The typed name changes until DELIVERY_AGREED; left out, it is kept | `::test_the_typed_name_changes_until_delivery_agreed` (DETAILS_CONFIRMED, CALLING, UNREACHABLE → CALLBACK_REQUESTED, CALLBACK_REQUESTED; four `nameChanged` audit rows), `::test_a_later_call_without_a_name_keeps_it` |
| 4 | From DELIVERY_AGREED on and past the deadline, 409 before the name | `::test_from_delivery_agreed_every_call_is_409`, `::test_past_the_deadline_409_before_the_name` |
| 5 | KYC account: NAME_LOCKED, also the same name, also later | `test_claims_api.py::test_claim_copies_the_kyc_name` (NAME_LOCKED, nothing written; `nameTyped: false`; `confirmed_at = round_started_at`), `test_b23d_claim_name.py::test_a_kyc_name_is_locked_on_later_calls` |
| 6 | The three flags in every `Claim` | `tests/unit/core/test_claims.py::test_details_editable`, `::test_name_editable` (every status, both sides of the deadline, = `confirm`'s answer); the flags asserted on GET, POST, callback, the attempt and PATCH answers in `test_b23d_claim_name.py`; `test_b23d_responses_match_contract.py::test_b23d_bodies_match_contract` (every body validated, `nameEditable ⇒ detailsEditable`) |
| 7 | The typed name is never audited, logged or stored with a key; the redaction keys | `test_b23d_claim_name.py::test_the_typed_name_is_never_audited_or_logged` (stdout and stderr; audit, outbox, notifications, both key tables; the whole flow incl. PATCH and the purge; a positive safety-net line); `tests/unit/test_observability.py::test_recipient_name_is_redacted` (5 spellings) |
| 8 | The key keeps no name; a replay reads it now; another name on the key is 422 | `::test_replay_reads_the_name_now`, `::test_a_key_reused_with_another_name_is_422`; `tests/unit/test_claim_replay.py` (incl. a pre-B23d body); `test_admin_claims_api.py::test_admin_replay_reads_the_personal_fields_now` (the stored name is null, was `""`) |
| 9 | The purge NULLs a typed name with the phone; a KYC name stays; never "None" | `::test_purge_deletes_a_typed_name_with_the_phone` (and its replay); `test_claim_jobs.py` (B10's purge tests, KYC name kept) |
| 10 | 0017's guard and CHECKs as the app role; no `drop_readonly` grant | `test_b23d_migration.py`: 8 head tests (KYC name, `name_typed`/`confirmed_at` frozen, typed name only before DELIVERY_AGREED, NULL only with the purge, a purge keeping it refused, 3–60, `confirmed_at` at the DB clock, a name at insert) and `::test_an_insert_without_confirmed_at_takes_the_db_clock`; `test_b10_db_guards.py::test_readonly_role_cannot_select_contact_phone` (+ the two columns) |
| 11 | Backfill (an ended claim too), guard re-enabled; downgrade restores 0011 exactly, refuses a purged typed name | `test_b23d_migration.py::test_upgrade_backfills_and_downgrade_restores_0011` (`pg_get_functiondef` equal; `LEAST` of the round and the first call), `::test_downgrade_refuses_a_purged_typed_name`, `::test_the_guard_is_enabled_at_head`; `test_migrations.py` (columns, round trip, base leaves nothing) |
| 12 | Contract 0.13.16, no B23d mark, drift OK | `make openapi`: drift OK, no B23d in the marks; `test_b17_v2_contract.py` (C33, `test_no_b23d_mark_left`); `make check` |

### 2.1 Runs (at the owner's word: `make check`, the migration's own tests, the new and changed files)

- **`make check`** on `8dcba4d`: **3,658 passed**, 1 skipped, 5 xfailed (other tasks' unbuilt routes); ruff, mypy,
  import-linter (6 kept), golden. On `7be903d`: 3,637 passed.
- **`make openapi`**: drift OK; marks per task B20b 3, B20c 6, B21 15, B22 17, B23b 2, B23c 4, B25 14, B26b 5.
- **`python -m tools.timing_scan`**: exit 0, no B23d entry (times are compared with DB values: B13a).
- **Slow, first run** (on `7be903d` + the test fixes in `c7ddfe8`, B21a's handshake through /pm): `test_b23d_*`
  34 passed after three test fixes (`tgenabled` is `"char"`, read as bytes: cast to text; a test bidder's KYC name
  breaks the claim rule: set a valid one). Then 11 related files (`test_migrations`, `test_claims_api`,
  `test_phone_account_identity`, `test_b10_db_guards`, `test_claim_jobs`, `test_admin_claims_api`, `test_db_roles`,
  `test_no_pii_in_logs`, contract `test_b23d`/`test_b10` responses, `test_claim_concurrency`): **267 passed, 1
  failed** (`test_admin_replay_reads_the_personal_fields_now` expected the stored copy's `""`: now null), fixed and
  passed alone.
- **Slow, final run** (on `8dcba4d`, B21a's go): RESULT_FINAL

## 3. Reviews

Both on `29bf307` (read alongside the uncommitted test edits of `c7ddfe8`); fixes in `8dcba4d`; no reviewer re-read
them. ledger-money and concurrency-clock not run: no money path, no new lock (the claim keeps drop → award → claim;
`confirmed_at` is `_claim_now`'s value, guarded in the database).

- **security-privacy: 0 BLOCKER, 0 MAJOR, 2 MINOR, 7 NIT.** Verified: no path puts the typed name into a log line,
  Sentry, a span, audit_log, outbox, notifications, a stored key response, a problem body or a repr; the purge and
  0017's CHECKs leave `prize_claims` the only clear-text copy; no `drop_readonly` grant; the name rule blocks
  digits of every script, `@`, `:`, `/`, zero-width and bidi characters.
  - MINOR 1 (the request hash, D10): a plain sha256 of `{contactPhone, recipientName}` lets someone with the DB
    or a backup confirm a purged name by dictionary. **Left in BACKLOG §4 B12b** (the HMAC with a secret outside
    the DB), with a gate: before any phone-account winner claims in a hosted environment. Dropping the name from
    the hash would replay a same-key request with another name (rule 5).
  - MINOR 2 (D7's asymmetry): a KYC copy is kept indefinitely, and `users.display_name` is overwritten on a KYC
    refresh, so the old name may live only in `prize_claims`. B10's behaviour, stated in the contract. **A BACKLOG
    row for the owner** (below).
  - NIT 1 (a host-like name, `www.example.com`, passes the rule): recorded in
    `test_claim_schemas.py::test_a_name_that_looks_like_a_host_is_allowed`; a server-only refusal is a follow-up
    (§7).
  - NIT 2 (the PII test): fixed (stderr too, PATCH and the purge in the flow, logging reset in `finally`).
  - NIT 3 (the plan's stale test path): fixed.
  - NIT 4 (after a downgrade a typed name is never purged): written into 0017's docstring (with what to do).
  - NIT 5 (Postgres server log carries a failing row's DETAIL), NIT 6 (claims stuck open past the deadline; agent
    notes may hold a name): pre-existing; §7.
  - NIT 7 (old stored keys): fixed with contract MINOR 2.
- **contract-keeper: 0 BLOCKER, 0 MAJOR, 5 MINOR, 11 NIT.** Confirmed D1, D2, D11, D12, the check order in the
  code, the three fields on every answer (the admin replays too), the hash of a body without the name, the
  CHANGELOG's counts, ErrorCode = the enum, golden and WS untouched, non-breaking for drop-frontend (its awards
  fixture needs the three fields; `problem.ts` already knows the two codes).
  - MINOR 1 (the contract said 409 comes "before the name" also for a bad name: the body's rules come first):
    fixed in the route text, the 409 text, the CHANGELOG and plan criterion 4.
  - MINOR 2 (a key stored before 0.13.16 replays without the three required fields): fixed (`with_personal`
    fills them from the claim now; `tests/unit/test_claim_replay.py`).
  - MINOR 3 (between migrate and deploy the old server's INSERT has no `confirmed_at`: a 500): fixed with a
    DB-clock default (`test_an_insert_without_confirmed_at_takes_the_db_clock`); the CHANGELOG's deploy line says
    so.
  - MINOR 4 (PATCH's DELIVERED line said "the KYC name"), MINOR 5 (the contract said the name could change on
    the phone with the call desk): fixed.
  - NITs fixed: the response test's coverage (a replay, after the purge, an unclaimed forfeit, a KYC 200, a 422
    VALIDATION, `nameEditable ⇒ detailsEditable`); the request schema vs `ClaimIn` moved to a fast module; the
    CHANGELOG's pending line, a Retires line, the mock bullet; "until `claimDeadline`" on GET; `recipientName`'s
    description leads with the account type; `ClaimIn`'s lengths in the generated schema; the plan's test path;
    the README's lines. Left: README's "four fields" (for the lead, below); the version rule at the merge (§5).

## 4. Gates owed

At the owner's word (27 Nov 2026), no `make gate` / `make perf` / `make verify` ran.
- **`make gate`** on `task/B23d` against `main`. `make gate DRY=1` on `8dcba4d`: 28 changed paths, **107 of 158
  slow files, 1,774 of 2,506 slow tests**, "new migration 0017_claim_typed_name.py: touches
  claim_contact_attempts, prize_claims", **"perf: no perf path changed"**. The width comes from
  `app/shared/errors.py` and `app/shared/redaction.py` (imported everywhere), not from the migration: 0017 names
  no bid table (no `awards`, `users`, `audit_log`, `feature_flags`), and redefining `guard_prize_claim()` links
  only `prize_claims` (B13d's rule; the project-lead's scope read it the same way). Of those, the 12 files in §2.1
  ran here.
- **No `make perf`:** no perf path changed (no bid path, engine, gateway, webhook or HTTP-stack file; the
  redaction change is one set entry, which the tool does not count as a perf path).

## 5. Decisions taken (the owner's standing approval, 27 Nov 2026)

D1–D13 as in the plan §3, and the five doc conflicts of plan §8 answered as listed there. Changed in review:
- **D4** gained a DEFAULT: `confirmed_at` defaults to the DB clock (ms) after the backfill (contract MINOR 3).
- **The check order** is the body's rules, then the state, then the name (contract MINOR 1): a KYC account that
  echoes a KYC name outside `claimName` gets VALIDATION, not NAME_LOCKED. The frontend should not send the name
  for a KYC account at all (the CHANGELOG says so).
- **Version:** B21a (`task/B21a`, 0.13.15) merges first. At B23d's merge, after merging `main`: the CHANGELOG
  heading "0.13.x (B23d)" → "0.13.16". `info.version` is already 0.13.16. If B23d merged first instead, every
  "0.13.16" in the branch becomes 0.13.15 (contract-keeper's list: `openapi.yaml` `info.version` and the claim
  route, the CHANGELOG entry, `errors.py`, `claims/schemas.py`, the two contract test files).

## 6. Deviations

- **`stored_json`'s `recipientName`** is now null (it was `""`, from when the field was a non-null string); a
  replay overwrites it either way. `test_admin_claims_api.py` follows.
- **Outside the planned files:** `tests/integration/test_admin_claims_api.py` (that assertion),
  `tests/unit/test_claim_replay.py`, `tests/contract/test_b23d_request_schema.py` (both from the reviews).
  `tests/_claims.py` gained `claim(..., name=)` and `as_phone_account` (moved from
  `test_phone_account_identity.py`).
- **Plan criterion 9's test** lives in `test_b23d_claim_name.py`, not `test_claim_jobs.py` (the plan's table says
  so since `29bf307`).

## 7. Follow-ups

1. **The request hash's HMAC** (security MINOR 1): BACKLOG §4 B12b's row now covers the typed name; gate it before
   any phone-account winner claims in a hosted environment.
2. **The KYC copy's retention** (security MINOR 2): purge the KYC copy too at 90 days (the handover evidence is
   `proof.idChecked` and `agentId`), or write the evidence purpose and its retention into TDD §8.2. An owner
   decision.
3. **A server-only refusal of host-like names** (`www.`, a TLD-like `.xx` tail) in `ClaimIn` (security NIT 1),
   and the admin console must never render the name as a link. Small; no contract regex change.
4. **Hosted DB `log_error_verbosity = terse`** (security NIT 5): a CHECK failure's DETAIL holds the row. For the
   runbook (B12a/B12b).
5. **Claims stuck open past the deadline** (security NIT 6): an invariant alert for DETAILS_CONFIRMED / CALLING /
   CALLBACK_REQUESTED past `claimDeadline` (today only UNCLAIMED and UNREACHABLE), and an agent-UI hint not to
   type names into notes or reasons.
6. **drop-frontend:** sync 0.13.16 as the CHANGELOG's frontend note says (the awards fixture's three fields, the
   marks table, E1's name field, the claim mock's order).
7. **TDD §0 / §4.1:** note O16 beside "the name must stay locked to the telebirr KYC name" (plan §8 conflict 5:
   still true for KYC accounts; phone accounts type it).

## Board changes for the merge

For /pm to apply at the merge (this session edits neither `docs/tasks/README.md` nor `BACKLOG.md`): PROJECT_LEAD_CLOSE

# B23d plan — the claim's typed recipient name (O16)

**auto-approved** (`/task B23d auto`, started by /pm in parallel mode beside B21a). The D-answers below are the
recommended ones, taken under **the owner's standing approval (27 Nov 2026)**: "Yeah lets accept there
recommendations". None is money, a golden file, a breaking contract change or a removed protection (the typed
name's redaction holds and is tested), and every doc ambiguity below has a recommendation.

Branch `task/B23d` from `main` `b6c36a8` (contract 0.13.14, migration head 0016). Contract **0.13.16**: B21a takes
0.13.15 and merges first; the CHANGELOG heading stays "0.13.x (B23d)" until then. Migration **0017** (B20b takes
0018 after it).

## 1. What it does
A winner whose account was made by phone (no telebirr KYC name, B16c) can claim the prize by typing the
recipient's name, and change it until a delivery is agreed (O16, A7).

- `POST /awards/{dropId}/claim {contactPhone, recipientName?}`:
  - **A phone account** (no KYC name): the first call needs `recipientName` (3–60 Latin or Ethiopic letters,
    spaces and `. ' -`, starting with a letter: `core.text_rules.CLAIM_NAME_RULE`, `GET /config` `claimName`);
    missing → 422 `NAME_REQUIRED`, not the rule → 422 `VALIDATION`. Later calls may send a new name (changed) or
    leave it out (kept: D1).
  - **A KYC account:** `recipientName` sent → 422 `NAME_LOCKED`; the name is copied from KYC as before.
  - The checks' order: the body's rules (422 `VALIDATION`), then the state (from DELIVERY_AGREED on, and past
    `claimDeadline`, every call is 409 `INVALID_STATE`), then the name.
- `Claim` gains `nameEditable`, `detailsEditable` and `confirmedAt` (all required); `recipientName` is null while
  UNCLAIMED for a phone account and after the 90-day purge of a typed name.
- A typed name is personal data like the contact phone: never in the audit log or a log line (`recipient_name`
  joins the redaction's keys as the safety net), left out of the Idempotency-Key's stored copy, and deleted (NULL)
  with the phone 90 days after the claim ended.
- Migration 0017 on `prize_claims` only: `name_typed`, `confirmed_at`, `recipient_name` nullable, and 0011's
  `guard_prize_claim()` redefined so a typed name may change before a delivery is agreed and go with the purge.

## 2. Acceptance criteria → tests
The spec has no numbered criteria; these are its scope lines, made testable.

| # | Criterion | Test(s) |
|---|---|---|
| 1 | A phone account's first claim without `recipientName` is 422 `NAME_REQUIRED` and writes nothing; with a name it is DETAILS_CONFIRMED with that name, `nameEditable` true, `confirmedAt` set. | `tests/integration/test_b23d_claim_name.py::test_phone_account_needs_a_name`, `::test_phone_account_claims_with_a_typed_name`; `tests/integration/test_phone_account_identity.py::test_phone_winner_confirm_needs_a_name_422` (now `NAME_REQUIRED`) |
| 2 | A name outside the rule (too short, too long, digits, other scripts, leading space, `null`, not a string) is 422 `VALIDATION`, nothing written. | `test_b23d_claim_name.py::test_a_name_outside_the_rule_is_422`; `tests/unit/test_claim_schemas.py::test_recipient_name_rule_allows`, `::test_recipient_name_rule_refuses`, `::test_recipient_name_null_or_not_a_string_is_refused` |
| 3 | The typed name changes on a later call while DETAILS_CONFIRMED, CALLING, CALLBACK_REQUESTED or UNREACHABLE; a later call without it keeps it (D1). | `test_b23d_claim_name.py::test_the_typed_name_changes_until_delivery_agreed`, `::test_a_later_call_without_a_name_keeps_it` |
| 4 | From DELIVERY_AGREED on, every call is 409 `INVALID_STATE`, checked after the body's rules (a name outside the rule is still 422 `VALIDATION`) and before the name (a missing or locked name is still 409); past `claimDeadline` too. | `test_b23d_claim_name.py::test_from_delivery_agreed_every_call_is_409`, `::test_past_the_deadline_409_before_the_name` |
| 5 | A KYC account sending `recipientName` gets 422 `NAME_LOCKED` (also the same name, also on a later call); without it the KYC name is copied as before. | `tests/integration/test_claims_api.py::test_claim_copies_the_kyc_name` (now `NAME_LOCKED`), `test_b23d_claim_name.py::test_a_kyc_name_is_locked_on_later_calls` |
| 6 | `nameEditable`, `detailsEditable`, `confirmedAt` in every `Claim` (GET, POST, callback, the call desk's answers), by status, name source and deadline. | `tests/unit/core/test_claims.py::test_details_editable`, `::test_name_editable`; the flags asserted in every `test_b23d_claim_name.py` test (GET, POST, callback, the call desk's attempt and PATCH answers); `tests/contract/test_b23d_responses_match_contract.py::test_b23d_bodies_match_contract` |
| 7 | The typed name is never in an audit row, an outbox or notification row, a stored key response or a log line; audit rows carry `nameTyped` / `nameChanged` booleans only. `recipient_name`, `recipientName` and `recipientname` keys are redacted. | `test_b23d_claim_name.py::test_the_typed_name_is_never_audited_or_logged`; `tests/unit/test_observability.py::test_recipient_name_is_redacted` |
| 8 | The Idempotency-Key's stored copy holds no name; a replay returns the stored answer with the name read now (after the purge: null). A reused key with another name is 422. | `test_b23d_claim_name.py::test_replay_reads_the_name_now`, `::test_a_key_reused_with_another_name_is_422` |
| 9 | The 90-day purge sets a typed name to NULL with the phone; a KYC name stays (B10). The view and the call desk then show `recipientName: null` (never "None"). | `test_b23d_claim_name.py::test_purge_deletes_a_typed_name_with_the_phone` |
| 10 | 0017's guard (as the app role), and `drop_readonly` can read neither new column: a KYC name never changes; a typed name changes only before a delivery is agreed and never to NULL except with the purge; `name_typed` and `confirmed_at` never change; a claim starts with `confirmed_at` at the DB clock; a typed name is 3–60 characters. | `tests/integration/test_b23d_migration.py`: `test_a_kyc_name_never_changes`, `test_name_typed_and_confirmed_at_never_change`, `test_a_typed_name_changes_only_before_delivery_agreed`, `test_a_typed_name_is_deleted_only_with_the_purge`, `test_a_purge_that_keeps_a_typed_name_is_refused`, `test_a_typed_name_is_3_to_60_characters`, `test_a_claim_starts_confirmed_at_the_database_clock`, `test_a_claim_starts_with_a_name`; `tests/integration/test_b10_db_guards.py::test_claim_columns_that_never_change` (KYC name, unchanged), `::test_readonly_role_cannot_select_contact_phone` (+ `name_typed`, `confirmed_at`) |
| 11 | 0017 upgrade on a database with claims (an ended one too) backfills `name_typed` false and `confirmed_at`, and `prize_claims_guard` is enabled again after it; downgrade restores 0011's guard exactly (its `pg_get_functiondef`) and refuses while a typed name was purged (NULL); round trip clean. | `tests/integration/test_b23d_migration.py::test_upgrade_backfills_and_downgrade_restores_0011`, `::test_downgrade_refuses_a_purged_typed_name`, `::test_the_guard_is_enabled_at_head`; `tests/integration/test_migrations.py` (columns) |
| 12 | Contract 0.13.16: B23d's marks removed, the three fields required, the CHANGELOG entry; drift OK; C33 updated. | `make check` (drift, contract tests), `tests/contract/test_b17_v2_contract.py` (C33, `test_no_b23d_mark_left`), `tests/contract/test_b23d_responses_match_contract.py::test_claim_request_schema` |

## 3. Decisions (the owner's standing approval, 27 Nov 2026)

- **D1, a later call without `recipientName` → keeps the typed name (A).** `NAME_REQUIRED` only when the claim
  has no name yet (the first call of a phone account). The contract says "missing → 422 NAME_REQUIRED" without
  saying which call; G7's "a new number" and a phone-only change shouldn't have to resend the name. The contract
  text is made explicit (not breaking: it accepts what the strict reading refused). B: required on every call
  (simpler to state, but a phone-only form breaks).
- **D2, a KYC account sending a name → 422 `NAME_LOCKED` always**, also the same name and on later calls (the
  contract: "`recipientName` sent → 422 NAME_LOCKED"). Checked after the state (409 first).
- **D3, the columns (A).** `name_typed boolean NOT NULL DEFAULT false` (every existing claim is KYC: B16c refused
  phone accounts with 422), `confirmed_at timestamptz NOT NULL` (backfilled), `recipient_name` nullable, NULL only
  for a purged typed name (`CHECK ((recipient_name IS NULL) = (name_typed AND contact_purged_at IS NOT NULL))`),
  a typed name 3–60 characters (`CHECK`). B: a `name_source` text column (more spelling, same rules).
- **D4, `confirmed_at` of existing claims → `LEAST(round_started_at, first call)`**, written with
  `prize_claims_guard` disabled around that one UPDATE (0011's guard refuses any update of an ended claim but the
  purge; the project-lead's scope) and enabled again in the same transaction (tested: `tgenabled = 'O'`). The exact time is only in
  `audit_log` (`claim.details_confirmed`), a bid-transaction table: naming it would make B13d run every perf test,
  and claims exist only in dev and test databases (nothing is launched). Both values are at or after the
  confirmation, equal to it when no callback came before the first call. Said in 0017's docstring.
- **D5, the guard → `CREATE OR REPLACE FUNCTION guard_prize_claim()` (the same trigger), awards untouched.** 0011's
  `guard_award()`, `awards_guard` and `prize_claims_fulfilment_flag` stay as they are; 0017's SQL names only
  `prize_claims` and `claim_contact_attempts` (the backfill), and its function body names no table, so B13d's
  rule doesn't reach a bid table (checked with `make gate DRY=1`, quoted in the report). The downgrade restores
  0011's body verbatim (a copy in 0017, checked against `pg_get_functiondef` before the upgrade).
- **D6, the DB checks a typed name's length, not its pattern.** Postgres regular expressions and Python's `re`
  differ in corners (B10 security review M2: a CHECK the app's rule passes would be a 500); the rule is the
  app's (`core.text_rules`, one source with `GET /config`). Length is exact in both.
- **D7, the purge NULLs a typed name, a KYC name stays** (B10 kept the KYC name: it is the account's own, in
  `users` anyway; the contract: "a typed name is deleted with `contactPhone`").
- **D8, audit → booleans only.** `claim.details_confirmed` gains `nameTyped`; `claim.contact_changed` gains
  `nameChanged` (and is written when only the name changed). Never the name.
- **D9, the flags are read on the DB clock.** `detailsEditable` = the winner's events are open (`core.claims`:
  UNCLAIMED or before a delivery is agreed, and before `claimDeadline`); `nameEditable` = that, and the name is
  typed (or the account has no KYC name while UNCLAIMED). `GET /awards/{dropId}` reads `db_now_ms` in its
  snapshot; a write's answer uses the write's time. A replay returns the stored flags (rule 5) with only the
  personal fields read now (B10).
- **D11, `nameEditable` implies `detailsEditable` (no name change past `claimDeadline`).** The contract's
  `nameEditable` says "until DELIVERY_AGREED" and leaves the deadline out; the POST says "Not after
  `claimDeadline`" (doc conflict 1 below). Its description gains "and before `claimDeadline`".
- **D12, a name outside the rule → 422 `VALIDATION`** ("another field"), not `NAME_REQUIRED` (which means "none
  sent").
- **D13, no new `drop_readonly` grant.** Neither new column is needed by the read-only role (the invariants read
  status columns only); 0011 revoked the table-level SELECT, so new columns stay hidden by default.
- **D10, the Idempotency-Key's request hash covers the name** (sha256 of the body, as for the phone since B10;
  0011 revoked `request_hash` from `drop_readonly`). The key tables keep no name in clear (`stored_json`).
  For security-privacy to confirm; BACKLOG §4 B12b's HMAC row covers it (the lead adds "and the typed name" at
  the close). The hash is of what was sent (`exclude_unset`): a B10 key's hash is unchanged.

## 4. Files
- `migrations/versions/0017_claim_typed_name.py` (new).
- `app/core/claims.py`: `details_editable`, `name_editable` (pure; tests first).
- `app/modules/claims/`: `schemas.py` (`ClaimIn.recipient_name`), `service.py` (the name decision, the flags,
  `confirmed_at`, the view's NULL name, the audit booleans, `stored_json`), `repo.py` (the columns, the insert,
  the update, the purge), `router.py` (passes the name), `README.md`.
- `app/shared/errors.py`: `NAME_REQUIRED`, `NAME_LOCKED`.
- `app/shared/redaction.py`: `recipient_name` in `_SENSITIVE_KEYS`.
- `contracts/openapi.yaml` (the claim route, `Claim`, `ErrorCode`'s `x-unimplemented-values`, `AdminClaimRow`'s
  and `claimName`'s wording), `contracts/CHANGELOG.md` ("0.13.x (B23d)").
- Tests: listed in §2. `tests/contract/test_b17_v2_contract.py` (C33) only after telling B21a.
- Docs: `docs/tasks/B23d/report.md`.
- Not touched (B21a's): `app/entrypoints/gateway.py`, `app/modules/live`, `core/live.py`, `ratelimit.py`,
  `ws-events.schema.json`. Not touched (board): `docs/tasks/README.md`, `BACKLOG.md`.

## 5. Backlog rows taken (BACKLOG §4 "### B23d")
- `recipient_name` into the log redaction's keys (B17 security-privacy) → criterion 7.
- B23d needs a migration (0011's guard refuses a name change; the column is `NOT NULL`) → 0017, criteria 10–11.

## 6. Gates and reviews
- At the owner's word (27 Nov 2026): `make check`, 0017's own tests (`test_b23d_migration.py`,
  `test_migrations.py`) and the new and changed slow test files, each slow run announced to B21a first.
  `make gate` is owed (its `DRY=1` selection quoted in the report). No perf path is touched (no bid path, engine,
  gateway, webhook or HTTP stack file; 0017 names no bid table: D5).
- Reviewers: **security-privacy** (personal data, redaction, the purge), **contract-keeper**. Not ledger-money: no
  money path.

## 7. Risks
- The guard copy in the downgrade drifting from 0011 → tested against `pg_get_functiondef` taken before 0017.
- `str(None)` → "None" in the view after a purge → criterion 9.
- The contract's shared files with B21a (`openapi.yaml`, CHANGELOG head, `test_b17_v2_contract.py`): different
  sections; the version set after B21a merges.

- B13d's perf rule holds only while 0017's SQL names no bid table (no `awards`, `users`, `audit_log`,
  `feature_flags`; no `REFERENCES`), never touches `guard_award`, `awards_guard`, `require_feature_flag` or
  `prize_claims_fulfilment_flag`, and has no statement the tool reads as global (dynamic `EXECUTE`, `ALTER
  DEFAULT PRIVILEGES`, `CREATE TYPE/DOMAIN`). `make gate DRY=1` checks it.
- B13a: `confirmed_at` is asserted against values read from the database (equal to `round_started_at` at the
  insert), never a wall-clock window.

## 8. Doc conflicts (each with its recommendation, taken under the standing approval)
1. **Contract, internal:** `Claim.nameEditable` "until DELIVERY_AGREED" (no deadline) against `detailsEditable` and
   the POST ("Not after `claimDeadline`") → D11.
2. **Contract, the POST:** "missing → 422 NAME_REQUIRED" against "can be changed by calling again" (a later call
   without the name) → D1.
3. **Contract:** a name that breaks the rule: VALIDATION or NAME_REQUIRED → D12.
4. **0011 and B10's design** say `recipient_name` never changes and an ended claim changes only by the purge of
   the phone and the place; the contract (B17) and the spec say a typed name is editable and deleted with the
   phone. 0017 changes that rule on purpose (the spec, BACKLOG §4 B23d); 0017's docstring and the claims README
   say so. The asymmetry (a KYC copy is kept past the purge, a typed name is not: D7) is for security-privacy.
   TDD §8.2 and §4.1 say nothing more about name retention (checked: §8.2 deletes contact phones 90 days after
   delivery; B10 added the forfeit).
5. **TDD v1.1 §0** ("E1 lets the winner edit their name … must stay locked to the telebirr KYC name", and §4.1's
   `recipient_name … not editable`) against **O16** (typed at the claim, editable until delivery is agreed). Not
   picked here: O16 is the owner's later decision (the V2 joint plan, 25 Nov 2026, "decided"), for accounts with
   **no** KYC name (phone login, ADR-018). A KYC name stays locked exactly as the TDD says (D2), and a typed name
   is checked against an ID at handover the same way (the contract's `idChecked`). The report asks the lead to
   note O16 beside TDD §0's row at the close (no TDD edit in this task).

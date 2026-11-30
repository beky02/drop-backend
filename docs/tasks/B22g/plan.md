# B22g plan: `AckTrue` on every route that takes a `true`, and `gross_spend` in `my_state` / `member_state`

**auto-approved** (chain mode: /pm started `/task B22g auto`, 30 Nov 2026). The recommended answers below are taken
under **the owner's standing approval (27 Nov 2026, "Yeah lets accept there recommendations")**. No owner decision is
open.

Branch `task/B22g`, cut from `main` at `b1b932d` (contract 0.13.29, migration head 0021). Spec:
[spec.md](spec.md). Scope brief: the project-lead (mode `scope B22g`): READY TO PLAN yes, size S, no doc conflict.

## 1. What changes

1. **`AckTrue` moves to `app/shared/schemas.py`** (a `StrictBool` that must be true, schema
   `{type: boolean, const: true}`), unchanged from B20b's.
   - `app/modules/registrations/schemas.py`: `JoinIn.acknowledge_non_refundable` imports it from there (its local
     `_true` and `AckTrue` go; nothing else imports them: P1).
   - `app/modules/users/schemas.py`: `ConsentIn.is_adult: AckTrue` (was `Literal[True]`).
   - `app/modules/auth/schemas.py`: `SignupIn.is_adult: AckTrue` (was `Literal[True]`).
   - `app/modules/notifications/schemas.py`: `ReadIn.mark_all: AckTrue | None` in place of `_StrictTrue` (its `_true`,
     `_StrictTrue` and the stale "B22d moves both" comment go).
2. **`registrations/service.py` `my_state` and `member_state`**, and (after the ledger-money review's MINOR)
   **`bids/you.py` `bidder_you`**, the bidder's own `you`, return
   `spent_santim=gross_spend(entry, int(row.spent_santim))` (from `app.core.fees`) instead of
   `Santim(entry + int(row.spent_santim))`. Same figure; one formula with My drops, `DropResult` and `Winner`.
   `core.fees.gross_spend`'s docstring names `MyDropState.spentSantim` and the `you` event among its users.

No migration. No contract change (§3). No golden change. No new dependency.

## 2. Criteria → tests

| Criterion (spec) | Test(s) |
|---|---|
| `1`, `1.0`, `"true"` are refused for all four fields (the models) | `tests/unit/test_ack_true.py::test_only_a_json_true_is_taken` (each model × `1`, `1.0`, `"true"`, `false`, `0`, `null`, `"1"`, `[true]`), `::test_true_is_taken` |
| no request body uses `Literal[True]` again (a guard) | `tests/unit/test_ack_true.py::test_no_request_body_takes_literal_true` (every `ApiInput` subclass under `app.modules`) |
| the generated schema of each field is the contract's `{type: boolean, const: true}` | `tests/unit/test_ack_true.py::test_the_schema_is_the_contracts` (each field against `contracts/openapi.yaml`); main's and the branch's generated OpenAPI compared byte for byte (contract-keeper); `make openapi` (routes only: no drift) |
| `POST /me/consent`: `isAdult` `1`, `1.0`, `"true"` → 422 `VALIDATION`, nothing written | `tests/integration/test_consent_gate.py::test_consent_wrong_body_422` (+ `1`, `1.0`; `"true"` was there; asserts `consentVersion` stays null) |
| `POST /auth/signup`: `isAdult` `1`, `1.0`, `"true"` → 422 `VALIDATION`, nothing written | `tests/integration/test_signup_api.py::test_bad_body_is_422_validation` (+ the three; asserts the token is unused) |
| the join: `acknowledgeNonRefundable` `1`, `1.0`, `"true"` → 422, nothing written | `tests/integration/test_join_tick.py::test_the_body_is_exact` (+ `1.0`; `1` and `"true"` were there; snapshot counts and no tick) |
| the read body: `all` `1`, `1.0`, `"true"` → 422, nothing written | `tests/integration/test_inbox_api.py::test_a_true_must_be_a_json_true` (new: each value with the caller's real row as `upTo`; the row stays unread) |
| `GET /drops/{id}/me` and the `you` event give the same figures | the existing suites: `tests/integration/test_join_api.py`, `test_bids_api.py`, `tests/contract/test_b06_responses_match_contract.py` and the other `spentSantim` / `you` tests the grep finds |

## 3. Contract

None: no bump, no CHANGELOG entry. All four fields are already `{type: boolean, const: true}` in
`contracts/openapi.yaml`, and `info.description` (lines 36–37) already says a wrong JSON type, "`1` for a boolean", is
422 `VALIDATION` (announced as Breaking in 0.2.0: `contracts/CHANGELOG.md`, the 0.2.0 entry). **The 422 for `1` / `1.0` is the contract's existing rule, not a
breaking change:** the server was out of step with its contract on `isAdult` and now conforms. A generated client
sends `true`; drop-frontend has nothing to do.

B23c (alongside, contract 0.13.30) is unaffected: this task has no bump.

## 4. Backlog rows taken (BACKLOG §4 "### B22g")

- Row 1: `gross_spend` in `my_state` / `member_state` (B22b ledger-money NIT 4, in part) → scope 2.
- Row 2: `AckTrue` on `isAdult` ×2, the join and the read body's `all` → scope 1.
- At close, the B22b / B22e §1 "Left" pointers to "§4 B22g" are settled.

Left in the backlog, no row: `ProofIn.id_checked` (`claims/schemas.py`, `PATCH /admin/claims`) is a plain `bool` on a
strict `ApiInput` with a model validator, so it already refuses `1`, `1.0` and `false`; `claims/` is B23c's area.

## 5. Plan answers (the owner's standing approval, 27 Nov 2026)

- **P1:** no re-export of `AckTrue` from `registrations/schemas.py` (nothing imports it from there).
- **P2:** the read body gets a route-level test of its own (`test_a_true_must_be_a_json_true`) with a real row as
  `upTo`, so "nothing is written" is checked, beside the unit cases in `tests/unit/test_inbox_schemas.py`.
- **P3:** a unit guard over every `ApiInput` subclass refuses a new `Literal[True]` (cheap; the bug's root).

## 6. Locking, clock, flags, timing

- No lock, lock order, clock read or flag change. A schema 422 is raised before the handler: no consent or audit
  row, no registration, ledger or idempotency row, no used sign-up token, no read mark.
- `gross_spend` raises `ValueError` on a negative input; the database CHECKs (`0001_initial.py`: `spent_santim >= 0`,
  `entry_fee_santim BETWEEN 0 AND 5000`) and 0003's guard (neither goes down once paid) make it unreachable.
  Where it runs (corrected after the ledger-money review, NIT 1): `my_state` under `GET /drops/{id}/me`'s read
  snapshot; `member_state` in the outbid player's `you`, built in its own small transaction after the bid commits
  (a raise is logged as `bids.you_event_failed`, the bid stands), and in the gateway's snapshot `you`; and, added
  after the review's MINOR, `bids/you.py` `bidder_you`, inside the bid transaction (a raise there would roll the bid
  back, nothing charged; unreachable as above, and ladder fees are > 0). Santim integers throughout (rule 1).
- No new clock read or deadline in a test (B13a): no `perf` marker, no `timed_in_verify` entry.

## 7. Gates (the owner's word, 30 Nov 2026)

- Run: `make check`; the new and changed test files and the `spentSantim` / `you` suites, with
  `-o faulthandler_timeout=600`, output to a file; `make openapi`.
- **Owed, not run:** `make gate`, and `make perf AB=main` on the join and the bid (`app/modules/registrations` is a perf
  path: B13). The change there is a function call and a schema type.

## 8. Review panel

- **contract-keeper:** no drift; the 422s are the contract's existing rule.
- **security-privacy:** the 18+ tick on consent and sign-up; nothing consumed on a 422.
- **ledger-money:** `gross_spend` in `MyState` on the bid path; the unreachable `ValueError`.
- concurrency-clock: not needed (no lock or clock change).

## 9. Risks and conflicts

- Until this merges, the 18+ tick passes with `1` / `1.0` (a generated client never sends them). The fix closes it.
- Perf owed on a perf path (one function call per `member_state`).
- **Doc conflicts:** none.
- **Peer B23c:** no shared file. `app/shared/schemas.py` is the only file both could touch; I tell B23c I add
  `AckTrue` there.

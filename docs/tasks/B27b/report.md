# B27b — report

**Dev data on demand: `make dev` migrates, `make seed-drop` makes a fresh drop.** Branch `task/B27b`, cut from
main 2a0e1bf, main 4d0c940 merged in. D1 = A, D2 = A, D3 = A: the owner's standing approval (27 Nov 2026).
No contract, migration (head 0016), golden or dependency change.

## What changed
- **`tools/dev.sh`** runs `tools/dev_migrate.py` after `docker compose up --wait` and before the four
  processes. It loads `.env` in a subshell, as `make migrate` does, because 0001 reads `DROP_ENV` from the
  process environment only. `set -e` stops the script if the step fails.
- **`tools/dev_migrate.py`** (new) runs `alembic upgrade head` as the migrator. It never downgrades. It stops
  with a message when:
  - `DROP_ENV` isn't dev or test;
  - the `deployment` row, if there is one, isn't dev or test;
  - the database is at a revision this checkout doesn't have. The message names the revision.

  It prints revisions only, never a URL or password. A `%` in the URL is escaped for ConfigParser, so an encoded
  password is kept and never quoted in an error.
- **`tools/seed_drop.py`** (new) is behind `make seed-drop [MINUTES=5]`. It uses `tools/seed.py`'s helpers
  (`seed`, `_drop`, `_register`, `_bids`); `tools/seed.py` is unchanged.
  - It refuses unless `DROP_ENV` is dev or test. It checks the `deployment` row before `seed()` and again in
    its own transaction.
  - It switches `PAID_BIDDING_ENABLED` ON as the migrator first (ADR-009), then runs `seed()`, which is
    idempotent.
  - Then, in one transaction, it adds two drops on the seed phone:
    - a SCHEDULED drop at the database time + `MINUTES`, ETB 10 entry, with two seed users registered and paid
      (D2);
    - a LIVE drop that started 60 s ago, free entry, with two seed bids at +20 s and +40 s (D3). Its deadline is
      the database time + 4:40. The bids are written once and nothing bids later (rule 10).
  - Seed users take turns in pairs (1–2, 3–4, 5–6), counted by its `seed.fresh_drops` audit row. Each spender
    gets a `TEST_CREDIT` of exactly what the call spends (ETB 12), so balances stay level.
  - A refusal by a spend limit or the balance cap rolls the whole call back. The message gives a hint for that
    error code and says that the paid flag is ON.
- **`Makefile`**: a `seed-drop` target with `MINUTES ?= 5`, its help line, and `.PHONY`.
- **Docs**: README Setup (the migrate step, `make seed-drop`, `MINUTES=`) and CLAUDE.md "Commands" (the
  `make dev` line, a new `make seed-drop` line). B21a was told first.
- **Tests**:
  - `tests/unit/test_dev_migrate.py` (new);
  - `tests/unit/test_seed_drop.py` (new);
  - `tests/unit/test_dev_stack.py` (two tests added);
  - `tests/integration/test_b27b_dev_data.py` (new, slow);
  - two "data" entries in `tests/meta/timed_in_verify.py`. The B13a scan flagged two time comparisons; both
    compare with the database time the tool read, with no elapsed-time bound.

## Criteria ↔ evidence
| # | Evidence |
|---|---|
| 1 | `test_dev_stack.py::test_dev_migrates_after_compose_before_processes`.<br>Unknown revision: `test_dev_migrate.py::test_unknown_revision_is_named` and `test_b27b_dev_data.py::test_migrate_refuses_unknown_revision`.<br>Empty database: `::test_migrate_on_an_empty_database`, which also checks that the `deployment` row exists (What happened 3).<br>Database at 0014: `::test_migrate_brings_an_older_database_to_head`.<br>**The by-hand check is owed to the owner after the merge.** Run `make dev` once on an older database and once on an empty one (`docker compose down -v`), then check that `GET /v1/drops?status=upcoming` answers 200. This worktree has no `.env`, and the owner's stack holds the ports. |
| 2 | `test_b27b_dev_data.py::test_seed_drop_on_an_empty_database`:<br>• seed data is created;<br>• SCHEDULED `start_at` is the database time + 5 min exactly;<br>• the LIVE deadline follows from `core.clock` (+280 s);<br>• the SCHEDULED drop is listed by `?status=upcoming` and the LIVE one by `?status=live`;<br>• the SCHEDULED drop is found by code;<br>• `join_open` holds for both;<br>• `check_funding` returns DONE/PASSED;<br>• the invariants are clean.<br>`::test_seed_drop_twice_adds_two_more` (`MINUTES=1`):<br>• 3 + 2 + 2 drops;<br>• pairs rotate;<br>• after four calls, user 1's balance is level;<br>• the invariants are clean.<br>`MINUTES=0`, negative and non-numbers: `test_seed_drop.py::test_minutes_refuses_zero_and_non_numbers` and `::test_seed_drop_refuses_bad_minutes`. |
| 3 | `test_b27b_dev_data.py::test_seed_drop_refuses_outside_dev_test` (staging, production) and `::test_seed_drop_refuses_a_database_recorded_outside_dev_test` (row staging, production). Both write nothing.<br>Also `::test_migrate_refuses_a_database_recorded_outside_dev_test` and `test_dev_migrate.py::test_migrate_refuses_outside_dev_test_before_connecting`. |
| 4 | `test_seed_drop.py::test_summary_lines_hold_nothing_personal`: codes, ids, start and deadline; no phone number, handle, token or key. |
| 5 | `test_dev_stack.py::test_make_help_lists_seed_drop`. `make help` shows `make seed-drop`. No new dependency. |
| review | `::test_seed_drop_stopped_by_a_limit_writes_nothing`: drops, ledger, registrations, bids and the rotation are unchanged, and the invariants are clean.<br>`test_seed_drop.py::test_stop_hint_follows_the_code`.<br>`test_dev_migrate.py::test_a_percent_in_the_url_is_kept_and_never_quoted`. |

## Runs
- `make check`: green (3579 passed, before the review fixes). The review fixes were re-checked with ruff, mypy
  and their unit tests.
- New unit tests: pass.
- `tests/integration/test_b27b_dev_data.py`: **12 passed**. It ran with /pm's go at 14:46 (B21a had not
  answered); I told B21a when it ended.
- `make gate DRY=1` (before the review commits):
  ```
  make gate: 12 changed paths (the working tree against its merge base with main)
  slow tests: 3 of 155 files, 19 of 2469 tests
    tests/integration/test_b27b_dev_data.py  [11]
    tests/meta/test_b13_gate.py  [3]
    tests/meta/test_gates_catch_violations.py  [5]
  perf: no perf path changed
  ```
  The review fixes added a 12th test to the integration file.
- **Not run, at the owner's word (27 Nov 2026):** `make gate`, `make perf` (not required: no perf path) and
  `make verify`.

## Reviews
- **security-privacy**: no BLOCKER or MAJOR.
  - MINOR, fixed: a `%` in the migrator URL raised ConfigParser's error, which quotes the URL. It is now escaped,
    and a test covers it.
  - NIT, fixed: the stop message now says the paid flag stays ON.
  - NIT, left: other database errors print a raw traceback. That shows host and port, never the password; the
    only personal data is the seed's fake test-range numbers. It matches `make seed`.
  - NIT, no action: the `.env` subshell is the same as `make migrate`.
- **ledger-money**: no BLOCKER or MAJOR.
  - MINOR, fixed: the monthly limit wasn't in the plan, and the stop message always said "try tomorrow". There is
    now a hint for each code.
  - MINOR, fixed: `BALANCE_CAP` now has its own hint.
  - MINOR, fixed: nothing tested the rollback after a refused spend. A test now covers it.
  - NIT, fixed: a comment explains why the wallet is locked before the drop rows (the drops are this
    transaction's own rows).
  - NIT, left: the counter day can differ from `registered_at` within about a minute of Addis midnight. `make seed`
    behaves the same, and it only matters in dev.

## Deviations
- **Two transactions per call.** `seed()` runs in its own transaction, as it does in `make seed`, and the two
  drops share one after it. The spec says "one transaction per call". The engine still sees each drop whole.
- **The listing statuses.** The spec's `?status=SCHEDULED` / `?status=LIVE` are the contract's
  `?status=upcoming` / `?status=live`.
- **A protection added.** `make dev`'s migrate step refuses outside dev/test, which `make migrate` does not.
- **The lead's scope step.** I didn't run it: the spec already carried the gates and the review panel.

## Follow-ups
None new.

## Board changes for the merge
- B27b → done. **`make gate` is owed** (19 slow tests in 3 files, per DRY=1; now 20 with the rollback test),
  under BACKLOG §3 with the other owed gates.
- **Owed to the owner, by hand, after the merge:**
  - `make dev` on an older dev database and on an empty one (`docker compose down -v`); both should come up at
    head, and `GET /v1/drops?status=upcoming` should answer 200;
  - then `make seed-drop`, which should print two codes.
- Tell drop-frontend: `make dev` migrates by itself, and `make seed-drop [MINUTES=]` gives an upcoming drop and
  a live one on any day, for `pnpm smoke` / F26a / F27.

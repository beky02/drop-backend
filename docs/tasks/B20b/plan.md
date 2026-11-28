# B20b plan — the entry-fee tick, acknowledged once per account

**auto-approved** (`/task B20b auto`, chain mode from /pm). The D-answers below are the recommended ones, taken
under **the owner's standing approval (27 Nov 2026)** ("Yeah lets accept there recommendations"); none is a
money rule, a golden file, a breaking change beyond the V2 plan's approved additive one, a removed protection or a
long run.

Branch `task/B20b` from main `d1e74db` (contract 0.13.17, migration head 0017). In parallel with B21d part A
(`app/modules/invariants` only): no shared file; slow runs one session at a time (the handshake).

## 1. What it builds
Before an account's first join, the user acknowledges once that entry fees aren't refunded (O3, ADR-019 §2,
joint plan A4). The server stores it on the account, `users.entry_fee_ack_at` (migration 0018, set once, guarded
in the database), enforces it in the join (409 `ENTRY_FEE_ACK_REQUIRED` in the V2 order) and shows it on `Me`
(`entryFeeAcknowledged`). Contract 0.13.18 removes the three B20b marks.

## 2. Decisions (recommended, standing approval)
- **D1 — the request hash ignores the body (B).** The tick is account state, not a parameter of this join: what
  the join does (the drop, the fee, the registration) is the same with or without it. A key's stored 201/200
  replays whether the retry carries the body or not; the hash stays `request_hash("POST", <path>, None)`, as
  today, so keys stored before the deploy keep replaying. The contract's idempotency rule gains the exception,
  in words. Why not (A): a client that lost a ticked 201, refetched `/me` (now ticked) and retried the same key
  without the body would get 422 for a join that succeeded. drop-frontend resends the body on its retries anyway
  (`use-join.ts`: `action.acknowledge ||= keys.acknowledged(dropId)`), so neither answer breaks it.
- **D2 — the tick is asked on any first join, free entry too (B).** The contract says "an account acknowledges
  that once", the tick is about entry fees in general (the next drop may be paid), and drop-frontend's main
  already asks it for a free entry too (`join-sheet.tsx`: "absent counts as not; a free entry too"; its mock
  refuses an un-ticked free join). A free join stays free of charge (ADR-003's "0 = free join"): only the
  one-time tick is asked. The check needs no fee, so a fee changed between the peek and the lock can't matter.
- **D3 — the tick rolls back with the join (A).** It is written in the join's transaction, after every check
  before it, with the join's `now`: a refused join (INSUFFICIENT_FUNDS, LIMIT_*, the 503, a lost race with the
  close) writes nothing, the module's rule, and the retry resends the body (the contract says so). drop-frontend's
  mock already does this ("Only a join that succeeds records the tick"). So `entry_fee_ack_at` equals the
  `registered_at` of the join that recorded it.
- **D4 — no backfill (A).** Accounts that joined before B20b never ticked anything; they tick once at their next
  join. Nothing is launched (dev, test and staging data only).
- **D5 — the dev seed.** `tools/seed.py`'s `_register` (also `make seed-drop`'s) ticks the seeded account at the
  registration's time when it has none: a seeded registration is one the server would only have taken with the
  tick. The tick screen is seen in dev with any new phone sign-up.
- **D6 — which join records it.** Only a join that registers (201). ALREADY_JOINED (200) and a replay answer before
  the check and record nothing (an un-ticked account's existing registration from before B20b answers 200).
- **D7 — where it is read and written.** `modules/users` owns `users`: `users.interface.entry_fee_acknowledged`
  (an unlocked read) and `acknowledge_entry_fee` (the write). The read runs once per try, **before the drop lock**
  (after the unlocked FLAG_OFF / JOIN_CLOSED peek, so a join sure to fail pays nothing more): it holds nothing a bid
  waits for. A "ticked" read is final (the column never changes once set); an "un-ticked" one that a concurrent
  join of the same user to another drop has just ticked answers `ENTRY_FEE_ACK_REQUIRED` once (the client shows
  the tick, then `/me` says ticked). The write, at most once per account, is one statement under the drop lock:
  the user's row `FOR NO KEY UPDATE NOWAIT` (a CTE) then the UPDATE `WHERE entry_fee_ack_at IS NULL`.
- **D8 — never waiting on the user's row.** A held row (the user's own login, consent, preferences, the rename's
  `FOR UPDATE`) makes the write's NOWAIT fail: the try rolls back (`_Busy`) and is tried again after 20 and 50 ms
  (B20a's loop, each retry a hit of the join limit), then 503 + `Retry-After`, nothing charged or stored. Before
  the start time too (the shared drop lock is released during the pause): simpler than a second wait rule, and a
  busy row there is rare.
- **D9 — `Me.entryFeeAcknowledged` is required** (the joint plan's rule: the task that builds a marked field makes
  it required in a patch). Additive for clients: it was always in the schema.
- **D10 — the body.** `JoinIn {acknowledgeNonRefundable: Literal[True]}` (`ApiInput`: exact, strict). No body →
  not acknowledging. An empty body is "no body"; JSON `null` as the body, `{}`, `false`, `"true"`, an unknown field
  or a body with another content type → 422 `VALIDATION` after the session check (the general rule: `null` is
  refused; FastAPI would read a `null` body as "none", so the route refuses a non-empty body that parsed to
  None). A body that isn't JSON → 422 `json_invalid` before the session (B09j, unchanged).

## 3. Criteria (the spec has none; written here) → tests
| # | Criterion | Test(s) |
|---|---|---|
| 1 | 0018: `users.entry_fee_ack_at timestamptz NULL`; up, down, up | `test_b20b_migration.py::test_upgrade_adds_the_column_and_downgrade_removes_it` |
| 2 | The guard: NULL → a time allowed; once set, never NULL again and never another time (the same time is no change); hardened | `test_b20b_migration.py::test_a_tick_is_set_once`, `::test_a_tick_never_changes[later,earlier]`, `::test_a_tick_never_goes_back_to_null`, `::test_other_user_updates_pass_the_guard`, `::test_the_guard_is_hardened` |
| 3 | An un-ticked account's join without the body → 409 `ENTRY_FEE_ACK_REQUIRED`, nothing written (registration, ledger, counters, outbox, key, tick); paid and free drops; answered without the drop lock (ledger-money MINOR) | `test_join_tick.py::test_an_unticked_join_is_refused[scheduled,live × paid,free]`, `::test_an_unticked_join_never_queues_on_a_held_drop`, `::test_an_empty_body_is_no_body` |
| 4 | With the body → 201; `entry_fee_ack_at` = the registration's `registered_at`; `Me.entryFeeAcknowledged` true; a later join without the body → 201; a body from a ticked account → 201, the time unchanged | `::test_the_tick_is_recorded_with_the_join[scheduled,live]` (also the later join without the body), `::test_a_second_tick_changes_nothing` |
| 5 | Order: FLAG_OFF, JOIN_CLOSED, EXCLUDED, ON_BREAK each beat it; it beats INSUFFICIENT_FUNDS and LIMIT_REACHED_*; ALREADY_JOINED and a replay answer first | `::test_earlier_codes_beat_the_tick[...]`, `::test_the_tick_beats_insufficient_funds`, `::test_the_tick_beats_a_limit`, `::test_already_joined_answers_before_the_tick` |
| 6 | A refused join with the body stores no tick; the retry with the same key and the body → 201 | `::test_the_tick_beats_insufficient_funds` (then funded, the same key → 201), `::test_the_tick_beats_a_limit`, `::test_earlier_codes_beat_the_tick` (with the body too) |
| 7 | D1: a stored 201 replays with or without the body, nothing written again | `::test_a_replay_ignores_the_body` |
| 8 | D10: empty body accepted; `{}`, `false`, `null`, `"true"`, an unknown field, a text/plain body → 422 `VALIDATION`; malformed JSON → 422 before the session | `::test_the_body_is_exact[...]`, `::test_malformed_json_is_refused_before_the_session` |
| 9 | D8: a live join whose tick meets a held user row retries, then 503 + `Retry-After`, nothing written; freed, the retry → 201. Before the start the same | `test_join_tick.py::test_a_busy_user_row_is_retried_then_503[scheduled,live]`, `::test_two_first_joins_at_once_tick_once` (D7) |
| 10 | `Me.entryFeeAcknowledged`: false for a new account, true after; matches the contract | `::test_the_tick_is_recorded_with_the_join` (Me), `::test_me_shows_the_tick_for_a_telebirr_account`, `test_b05_responses_match_contract.py` (the 409, the ticked 201 and Me) |
| 11 | Contract 0.13.18: the three marks gone, `entryFeeAcknowledged` required, `make openapi` no drift | `test_b17_v2_contract.py` C20 → here, `::test_no_b20b_mark_left`; `make check` (contract drift) |
| 12 | The seed ticks its registered accounts at their registration's time (D5); the dev data still passes the invariants | `test_b27b_dev_data.py` (existing) |

Timing (B13a): no new clock read or deadline in a test. The busy-row test holds a lock in another connection
until the join answers (no wait bound, as `test_join_live_races.py`'s busy wallet); if `tools.timing_scan` flags it,
it gets the `perf` mark or a `timed_in_verify` row.

## 4. Files
- `migrations/versions/0018_entry_fee_ack.py` (new): `SET LOCAL lock_timeout = '2s'`; `ALTER TABLE users ADD
  COLUMN entry_fee_ack_at timestamptz` (nullable, no default: catalogue only); `guard_entry_fee_ack()` and trigger
  `users_entry_fee_ack_guard` `BEFORE UPDATE … WHEN (OLD.entry_fee_ack_at IS NOT NULL AND NEW.entry_fee_ack_at IS
  DISTINCT FROM OLD.entry_fee_ack_at)` (the WHEN keeps every other `users` update off plpgsql). Downgrade drops the
  trigger, the function and the column. Only `users` is locked (BACKLOG NIT 8: no `auth_sessions` lock, so no
  order to get wrong against the revoke's `users` → `auth_sessions`; the docstring says why).
- `app/modules/users/{repo,service,interface,schemas,router}.py`: the read, the write (`AckBusyError` on NOWAIT),
  `Profile.entry_fee_acknowledged`, `MeOut.entry_fee_acknowledged`; README.
- `app/modules/registrations/{router,schemas,service}.py`: `JoinIn`, the optional body, `acknowledge=` through
  `join`, the read before the lock, the check and the write after `assert_can_play`; README.
- `app/shared/errors.py`: `ErrorCode.ENTRY_FEE_ACK_REQUIRED`.
- `contracts/openapi.yaml` (0.13.18), `contracts/CHANGELOG.md`.
- `tools/seed.py` (D5).
- Tests: `tests/integration/test_b20b_migration.py`, `tests/integration/test_join_tick.py` (new);
  `tests/_api.py` (`consented_session(acknowledged=True)`), `tests/_bidders.py` (`make_bidders(acknowledged=True)`)
  so the existing joins keep their meaning; the few that log in and consent by hand get the body;
  `tests/contract/test_b17_v2_contract.py` (C20; B21d told first), `tests/contract/test_b05_responses_match_contract.py`.
- Docs: ADR-003 amendment (the tick, joint plan §7), ADR-019 "As built (B20b)", TDD §5.5 (the order), PRD's
  joining line (conflict 2), this plan, the report.

## 5. Locking and clock
- Lock order: drop (FOR SHARE before the start time, FOR UPDATE from it) → (live: the user's row `FOR KEY SHARE
  NOWAIT` in `join_clock`, as B20a) → registration → **the user's row `FOR NO KEY UPDATE NOWAIT`** (the tick, once
  per account, after the INSERT: contract-keeper n6) → wallet → spend_counters. The rename takes drops `FOR SHARE` → users `FOR UPDATE`: the same order. Login, consent
  and preferences take the user's row and nothing a join holds but advisory locks the join's NOWAIT gives up.
  No join waits on the user's row while it holds the drop. CLAUDE.md rule 3's line already reads "drop →
  registration → wallet → spend_counters" with users outside it (B20a's KEY SHARE); CLAUDE.md is the owner's, so
  any wording there is proposed in the report, not edited.
- Clock: the tick's time is the join's `now` (the DB clock after the drop lock, B15's floor while live). Not a
  deadline; no `datetime.now()`.

## 6. Backlog rows taken
- §4 "### B20b": migration 0018 on head 0017 (this task's number; the spec's line 15 is fixed here).
- §4 NIT 8 (B16d concurrency-clock): "the next migration on `users` or `auth_sessions` locks in the revoke's order
  and says why" — 0018 locks `users` alone, said in its docstring.

## 7. Gates and reviews
- Run (the owner, 27 Nov 2026): `make check`; `test_b20b_migration.py`; the new and changed test files (slow ones
  after the handshake with B21d, `-o faulthandler_timeout=600`, output to a file).
- **Owed** (recorded in the report's board changes): `make gate` (wide: `users` is a `BID_TABLES` table, B13d) and
  `make perf AB=main` (registrations is a perf path; 0018 is on `users`).
- Reviews: ledger-money (the join path), concurrency-clock (the new row lock under the drop), contract-keeper.
  security-privacy not needed: the body is one boolean and is never logged.

## 8. Doc conflicts (listed, not resolved silently)
1. ADR-003 says the join brings "refunds on postpone/cancel"; TDD §0 row 1 and line 176 say postpone refunds; the
   contract says "except when the drop is cancelled", and ADR-020 says postpones carry entries over and ADR-003
   is amended by B25. **B20b's amendment covers the tick only**; the postpone part stays B25's (unchanged here).
2. The spec's "PRD §4.4's tick line": PRD §4.4 is "Bid validity"; the join is PRD line 18 (Joining) and line 100
   (step 1). **Recommendation:** one sentence in the Joining row ("the first join asks once that entry fees aren't
   refunded"), marked as the owner's wording to approve; the tick's copy is drop-frontend's (O26–O30).
3. TDD §5.5's join order has no tick; the contract and ADR-019 do. **Fixed here:** TDD §5.5 gains the step.
4. The V2 plan and the /pm brief write "ON_BREAK / EXCLUDED"; the contract (0.13.13) and ADR-019 say EXCLUDED then
   ON_BREAK, as the server always checked. Settled since 0.13.13; B20b keeps it.
5. The contract's root rule ("the same key with a different request (body …) → 422") against the spec leaving the
   hash to the plan: D1, written into the contract as an exception.

## 9. Risks
- **Deploy order with drop-frontend.** Its client sends the body only once the contract it builds against drops
  the mark (`implemented.gen.ts`). Between B20b's merge and drop-frontend's 0.13.18 sync, an un-ticked account's
  join (every account from before B20b, every new sign-up in `make dev`) answers 409 ENTRY_FEE_ACK_REQUIRED and its
  tick can't be sent. Accounts the seed registers are ticked (D5). A 0.13.17 API ignores the body, so the synced
  mini-app may ship first (contract-keeper M2: the CHANGELOG's first deploy order was backwards); /pm and the
  owner are told in the report.
- **A running `make dev`** needs 0018 applied before the merged code reads `entry_fee_ack_at` (`make dev` migrates
  at its start): restart it after the merge.
- **The ripple:** 26 test files join through the API; the helpers tick their accounts by default, so they keep
  their meaning; B20b's own tests opt out. Not every slow file is re-run here (owed `make gate`).
- **Perf:** one PK read per join before the drop lock (not under it); the write once per account under it. Owed.

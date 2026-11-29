# B20d report — the production guard on the paid join and the bid (part 1)

Chain mode (/pm), auto-approved under **the owner's standing approval (27 Nov 2026)**: every plan answer is the
recommended one (plan §6, D1–D8). Spec: `docs/tasks/B20d/spec.md`; plan: `docs/tasks/B20d/plan.md`. The top-up half
is **B20e** (`docs/tasks/B20e/spec.md`, written here), held with phase 2's top-ups. No migration, no contract change
(0.13.23 stays), no golden change, no new `ErrorCode`.

## 1. What changed

- **`app/shared/config.py`**: `NOT_PRODUCTION = ("dev", "test", "staging")` (0001's `TEST_CREDIT` list; `demo_money`
  now uses it) and the pure `paid_play_allowed(drop_env, *, safer_play_enabled)`: safer play on, or a deployment
  known not to be production. Anything else is production (fail closed). `Settings.paid_play_allowed` applies it to
  the process.
- **The join** (`registrations/service.py`, `router.py`): `join(…, paid_play_allowed=)`, passed by the router from
  the settings on each request. False and a paid entry → 409 `FLAG_OFF` at the unlocked pre-check (right after the
  paid flag's check, so `FLAG_OFF` stays first and the drop lock is never touched) and again on the locked row's fee
  (the decider). After the key's replay and `ALREADY_JOINED`; nothing written. A free entry goes through. The detail
  is the flag's own ("paid entry is switched off", now `PAID_ENTRY_OFF`): the guard isn't something the app shows.
- **The bid** (`bids/service.py`, `router.py`): `BidCommand.paid_play_allowed`, from the router. False → `FLAG_OFF`
  at the flag pre-check, before any transaction (404 for a missing drop first), recorded under the key as a
  flag-off bid's refusal is.
- **Ops**: `paid_play.guard_refused` (WARNING; `route`, `drop_id` only) on each refusal by the guard while the paid
  flag is on; `paid_play_refused` (WARNING) once at API start (`app/entrypoints/api.py`) when the process takes no
  paid play. New runbook `docs/runbooks/paid-flags.md` (linked from the runbooks README).
- **Docs**: ADR-021's B20d amendment (the mechanism, why not the database, replays, `/config`, B20e); TDD §11.2;
  the bids, registrations and flags READMEs; `config.py`'s comment on the setting; `test_who_reads_safer_play`'s
  docstring.
- **Tests**: `tests/unit/test_b20d_paid_play_guard.py` (new), `tests/integration/test_paid_play_guard.py` (new),
  `tests/unit/test_api_surface.py` (the start-up warning).

## 2. Criteria ↔ evidence

| # | Criterion | Evidence |
|---|---|---|
| C1 | Production, off: paid join and bid → 409 `FLAG_OFF`, nothing moves, both orders | `test_off_from_the_start_then_the_flag_switched_on`, `test_flags_on_then_a_restart_with_safer_play_off`: passed. Mutation (property forced to True): both fail |
| C2 | Production, on: unchanged | `test_flags_on_then_a_restart_with_safer_play_off` (first process), `test_paid_play_goes_through[production-on]`: passed |
| C3 | Staging and dev, off, flags on: the demo works | `test_paid_play_goes_through[dev-off, staging-off]`: passed; `test_safer_play_off.py` (test env): passed |
| C4 | Unknown/unset is production; a disagreeing process doesn't start | unit `test_production_fails_closed` (8 strings), `test_settings_property`, `test_not_production_is_0001s_list`; `test_startup_refuses_a_missing_or_disagreeing_deployment[missing, production]`; existing `test_api_startup.py::test_refuses_db_of_another_env`: passed |
| C5 | A free entry joins | `test_free_entry_join_goes_through`: passed |
| C6 | Replays | `test_flags_on_then_a_restart_with_safer_play_off` (stored 201s, `ALREADY_JOINED`), `test_a_refused_bid_key_keeps_its_answer`: passed |
| C7 | The locked fee decides | `test_the_locked_fee_decides`: passed. Mutation (the locked check removed): it fails |
| C8 | No paid path in `app/` skips the guard | unit `test_every_paid_call_in_app_passes_the_guard`, `test_paid_readers_are_pinned`: passed |
| C9 | Ops lines, nothing personal | `test_refusal_logs_route_and_drop_only[flag_on, flag_off]`; unit `test_a_process_warns_at_start_when_it_takes_no_paid_play` (4 cases): passed |
| C10 | Docs; B20e's spec | §1 |

## 3. Runs (at the owner's word, 27 Nov 2026: no `make gate`, `make perf` or `make verify`)

RUNS_PLACEHOLDER

## 4. Reviews

REVIEWS_PLACEHOLDER

## 5. Gates not run, owed
- **`make gate`** (at the owner's word): not run. The diff reaches the bid and join paths (`app/modules/bids`,
  `app/modules/registrations`) and `app/entrypoints/api.py`, so the gate's selection takes their slow tests.
- **`make perf AB=main`** (required: the bid and join paths, the API's lifespan): not run. Per request the change is
  one boolean read from the settings and one comparison on each path, plus a log call only on a refusal; no SQL,
  statement, lock or round trip added or removed. The start-up line runs once.
- No new clock read or deadline in the tests (drops made by the helpers), so no `perf` mark or `timed_in_verify` entry.

## 6. Deviations and follow-ups
- **D8 — the services' default is `True`** (the lead asked for a required keyword with no default): a required
  keyword would change about 18 direct calls in 12 test files (the bid perf test and the join and bid concurrency
  suites among them). The structural tests (C8) hold the same line for `app/` code.
- **The rewrap**: line-length fixes were made by a script and then checked by hand; three code lines it merged were
  restored before any commit.
- Follow-ups (§7): B20e; the database backstop (ADR-021's B20d amendment, "Rejected for now") as optional hardening;
  the admin flag route's courtesy refusal, when that route is built.

## 7. Board changes for the merge (the project-lead's close, as text: /pm applies them)

CLOSE_PLACEHOLDER

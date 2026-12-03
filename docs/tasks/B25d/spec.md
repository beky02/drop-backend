# B25d — Only a cancel refunds, in the database (migration 0024)

**Status:** proposed at B25a's close (BACKLOG §4 "### B25d", 3 Dec 2026); spec written 3 Dec 2026 from that row
and the project-lead's scope, at the owner's "Start B25d" (3 Dec 2026). Plan answers under the owner's standing
approval (27 Nov 2026): it adds a protection and changes no money rule.
Done: merged into main `7d19822` (3 Dec 2026): migration 0024. A `BEFORE INSERT` trigger on `ledger_entries` books
an `ENTRY_FEE_REFUND` or `DROP_CANCEL_REFUND` only for a CANCELLED drop and only against its own debit's drop or bid
(D1, D2); `guard_drop_status` refuses SCHEDULED → POSTPONED, mirrored in `core.lifecycle` (D3); the pre-deploy's
window is 30 min (D5). No contract change. `make gate` and `make perf AB=main` (all 19 perf tests) owed (BACKLOG §3).
**Depends on:** B25a (merged `444bb93`: the engine's T−30 funding gate and its `ENTRY_FEE_REFUND`s removed; only a
cancel refunds, the owner's O6).
**Read first:** `docs/tasks/B25a/plan.md` D1 and D3, `docs/tasks/B25a/report.md` §4 (ledger-money NIT 5) and §6
items 1 and 4; ADR-003's amendment "only a cancel refunds"; ADR-020 §4; migrations 0002
(`require_mirrored_reversal`), 0005 (`require_approved_admin_adjustment`, `guard_drop_status`) and 0021–0023 (the
between-drops rule, `lock_timeout`); `app/modules/lifecycle/service.py` (`_refund_drop`, `_cancel`);
`app/modules/invariants/service.py` (`refund_without_cancel`, `postpone_refund_missing`); `tests/_drops.py`
(`legacy_gate_postpone`); `docs/runbooks/render-staging.md` ("Every later deploy").

## Goal
The owner's O6 backed by the database, as defence in depth before the pilot: a spend refund can be booked only for
a drop that is CANCELLED. Today only the code (`lifecycle._refund_drop`, called by the cancel alone) and the
`refund_without_cancel` invariant (detection, after the fact) hold the rule.

## Scope
- **Migration 0024**: a `BEFORE INSERT` trigger on `ledger_entries` `WHEN (NEW.type = 'ENTRY_FEE_REFUND')` that
  refuses the row (`check_violation`) unless its drop is CANCELLED. Its drop is found through the debit it
  reverses, as `refund_without_cancel` finds it. Old rows stay: the trigger sees new rows only (the old gate's
  refunds on POSTPONED drops are history, and the invariant keeps accepting them).
- **Plan question:** `DROP_CANCEL_REFUND` guarded the same way (B12c's struck bullet named both types).
- **Plan question:** whether the trigger also requires the refund's own `ref_id` to be its debit's.
- **Optional, plan question:** `guard_drop_status` (0005) loses SCHEDULED → POSTPONED (nothing produces POSTPONED
  since B25a); tests then make old POSTPONED rows with the guards off.
- **Ledger-money NIT 5 (B25a):** a paid drop under its minimum starts, ends NO_WINNER and keeps its entries; a
  refund of its entry fee is then refused.
- The tests that book refunds on drops that are not cancelled (wallet mechanics, the legacy gate helper, the
  invariant detection tests) move to real CANCELLED drops, or write their old or forged rows with the triggers
  off.
- Docs: ADR-003's amendment and ADR-020 (no longer "proposed as B25d"), the invariants, wallet, lifecycle and
  limits READMEs (`limits/README.md` still says "(cancel, postpone)"), a TDD line, the runbook's deploy note.
- Takes: BACKLOG §4 "### B25d"; B12c spec's struck refund-trigger bullet (narrowed to CANCELLED); B25a report §6
  item 1 and item 4's second half (NIT 5).

## Out of scope
- Removing the old gate's code paths and `legacy_gate_postpone`'s users (BACKLOG, before launch, once staging's old
  POSTPONED rows are gone). Removing POSTPONED from the enums or the contract.
- `registrations/service.py` `count_active` (B21j), the SCHEDULED leg of the two-engine test (B12c), B12c's other
  triggers and S4's batched cancel (B12c measures the cancel's cost, now with this trigger).

## Acceptance criteria
1. Migration `0024` adds the trigger and its function on `ledger_entries`, hardened as every guard (owned by
   `drop_migrator`, `search_path = pg_catalog, pg_temp`, `public.`-qualified names, not SECURITY DEFINER, EXECUTE
   revoked from PUBLIC). As the app role: a refund of a CANCELLED drop's fee is booked; one of a SCHEDULED, LIVE,
   PAUSED, NO_WINNER or POSTPONED drop's fee, or of a debit with no drop (or bid), is refused with 23514.
2. The trigger's name sorts after `ledger_entries_mirrored_reversal` and `ledger_entries_paid_flag`, so the existing
   refusals keep their messages (their tests pass unchanged).
3. The plan's answers to the three plan questions are built and tested (the transition refused, if taken).
4. Old rows stay valid: a database holding an old gate postpone (`legacy_gate_postpone`) passes every invariant.
5. NIT 5: a paid drop under its minimum starts, ends NO_WINNER and keeps its entries (no `ENTRY_FEE_REFUND`, the
   registration ACTIVE, the balance and `spend_counters` unchanged, invariants clean); a refund of its entry fee is
   refused.
6. The downgrade removes the trigger and the function (and puts 0005's `guard_drop_status` back, if replaced); a
   migration test runs up, down and up.
7. Between drops, as 0021–0023: `lock_timeout` 2 s; 55006 `object_in_use` while a drop is LIVE or PAUSED or
   SCHEDULED to start within the window the plan sets (the old gate ran at T−30); the migration's docstring and the
   runbook carry the deploy order, the rollback, and Render staging.
8. The cancel's refunds and every real path stay green (the suites the trigger reaches).

## Gates
At the owner's word (27 Nov 2026): no `make gate`, `make perf` or `make verify` for now. `make check`, the migration
tests and the slow test files the trigger reaches, by file. `make gate` and `make perf AB=main` on every perf test
owed in BACKLOG §3 (`ledger_entries` is a table the bid transaction uses: B13d). Reviews: ledger-money,
concurrency-clock (the trigger's cost on the bid transaction, its lock on deploy). No contract change expected (if
one is needed: 0.13.36).

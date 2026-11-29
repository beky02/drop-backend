# B20d — The safer-play guard: production takes no paid play while safer play is off

**Status:** split from B20c at its plan gate (29 Nov 2026, the owner's standing approval); part 2 of 2 (B20c: the
setting's effects, contract 0.13.23). Proposed; its plan gate is to come. **A blocker before any production deploy
with the paid flags on** (the owner, 29 Nov 2026, B20c plan D3).
Done: part 1 merged into main `de303dc` (29 Nov 2026); the top-up half is B20e.
**Depends on:** B20c (merged).
**Read first:** ADR-021 (all of it, Decision 4 above all), ADR-009 (flags enforced in the database), ADR-018
(demo money, production refuses `TEST_CREDIT`), B17 plan D4 and its correction, B17a plan D4, B20c's plan and report
(`docs/tasks/B20c/`), migration 0001's `TEST_CREDIT` guard (the `deployment` row and its fail-closed check) and
0002's paid-flag triggers, `app/shared/config.py` (`Settings.safer_play_enabled`, `drop_env`, the production
validators), `app/modules/flags`, BACKLOG §4 `### B20d` (B20c's re-tagged row 1).

## Goal
In production, paid money never moves with safer play's protections off (the owner's reason, B17 plan D4): a
process whose `SAFER_PLAY_ENABLED` is off takes **no entry fee, bid or top-up**, whatever the flag rows say and
whichever changed first. Staging and dev don't: the demo runs on staging with the paid flags on and demo money.

## Scope
1. **The property, production only** (ADR-021 §4). "Production" fails closed: a deployment not known to be dev,
   test or staging counts as production (as for `TEST_CREDIT`, migration 0001). **Which source says so**
   (B20c security-privacy m3): production unless the `deployment` row (0001) says dev, test or staging; where the
   process's `Settings.drop_env` is read too (it defaults to `"dev"`, so a process started without `DROP_ENV`
   would count as dev), production wins whenever either says production or the two disagree. In production, with
   the setting off in the process that serves the request:
   - a paid join (entry fee > 0), any bid and a new top-up answer 409 `FLAG_OFF` and move nothing;
   - **a top-up order made while it was on** (then a restart with it off): a replay of its sheet (R9) is never
     "allowed now" (`telebirrPayload` null), so no new payment starts; **but a webhook for an order telebirr has
     already paid is never refused** (there are no returns, ADR-016: refusing it strands the money): credit it, or
     park it as not credited the way BALANCE_CAP does, and say which (B20c security-privacy m5);
   - **replays:** say where the guard sits against the join's and the bid's replays (a stored 201 moves nothing
     and should still replay; a bid's stored decision is final);
   - it holds **in both orders**: the setting off at the start and a paid flag switched on later by the migrator
     (`make flags-on` or the two-admin flag route), and the paid flags on and a restart with the setting off. **A
     check at startup alone or at the flag switch alone doesn't hold it** (ADR-021 §4).
   - A free-entry join still goes through (it moves no money and can't be bid on: every bid is paid, O36).
2. **The mechanism is the plan's** (BACKLOG §4 B20d's row). Candidates to weigh, not chosen here:
   - **(a) In the database** (as ADR-009's flags and 0001's `TEST_CREDIT` guard): the process tells the database
     its setting **per transaction** (a `SET LOCAL` the paid paths send; a missing value means off), and 0002's
     triggers refuse a `BID_DEBIT`, an `ENTRY_FEE_DEBIT` and a new top-up order in production while it says off.
     **Not a session setting at connect** (B20c security-privacy m4): behind a transaction-mode pooler (ADR-012,
     `docs/runbooks/engine-failover.md`) one process's session setting can serve another's transaction, and 0001
     rejected a GUC for `TEST_CREDIT` because any session can `SET` one. The value is only the process's own
     claim: it catches a path that forgets, not a compromised app role. Migration **0021** (a new migration on tables the bid transaction uses: the
     gate runs every perf test, B13d). The trigger already runs on every paid insert, so the read is cheap; a
     missing `SET LOCAL` must refuse, not pass.
   - **(b) In the process**: the paid paths' flag checks (`flags.is_enabled` / `is_enabled_cached`, the bid's
     pre-check and its payment, the join's peek, the top-up's) treat the paid flags as OFF in production while the
     setting is off. Cheaper (no migration), but it relies on every paid path using that check; the database's
     triggers stay the only backstop for a path that forgets.
   - **(c) Both.** Say why if the plan picks one.
3. **What `/config` says:** the guard isn't written into `/config` (ADR-021 §1, the contract review). Decide whether
   `flags.paidBidding` / `flags.topup` report the flag row or the effective value in production while safer play is
   off (today: the row); a change there is a contract patch.
4. **The admin flag route** (`PUT /admin/flags/{key}`): decide whether turning a paid flag on in production with
   safer play off is refused there too (as a courtesy; the property can't rest on it), and its error code.
5. **Ops:** the runbook says a production deploy needs safer play on before the paid flags (ADR-021 §5); what the
   alert or log line is when the guard refuses (no personal data).

## Criteria (for the plan to finish)
- Production, setting off: a paid join, a bid and a new top-up answer 409 `FLAG_OFF` (or the plan's code) and leave
  no ledger row, counter, registration, bid or order, in both orders of scope 1.
- Production, setting on: unchanged.
- Staging and dev, setting off, paid flags on: paid joins and bids work (the demo).
- An unknown or unset deployment counts as production: the `deployment` row unset or unknown, and a process
  whose `DROP_ENV` disagrees with the row (scope 1).
- A top-up order paid at telebirr before or during the switch is credited or parked, never lost; a replayed sheet
  starts no payment while the guard holds.
- `make gate` (with every perf test if 0021 touches a bid-transaction table) and `make perf AB=main`.

## Gates
`make gate` and **`make perf AB=main`** (the bid and join paths); migration tests if 0021; ledger-money,
security-privacy, concurrency-clock (if a per-transaction setting or a trigger change), contract-keeper (if `/config`
or the admin route changes).

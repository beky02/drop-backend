# ADR-020 — No hard stop, the 0:10 "Last call", admin postpone instead of the funding gate

Nov 26, 2026 · B17a (V2 joint plan O4, O6, O7, O18, O28: the owner, 25 Nov 2026; B17a plan D2, D3: the owner,
26 Nov 2026) · Status: accepted, built by B26a (the clock, "Last call"), B26b (admin create, the views), B25
(postpone) and B25a (no funding gate)

## Context
A drop has a safety stop today: it can't run longer than `max_duration_s` (3 hours by default), and the leader at
the stop wins (PRD §4.3; TDD §5.1 `new_deadline = min(max(current_deadline, now + reset_s), hard_stop)`, with
`hard_stop = started_at + paused_total_s + max_duration_s`; ADR-008). The shortest reset is 30 s (PRD §4.3). At
T−30 minutes the engine's funding gate counts registrations and, below `min_registrations`, moves the drop to
POSTPONED, refunds every entry fee, and users join again for a new time (PRD §9, TDD §3.2 and §5.3).

On 25 Nov 2026 the owner answered the joint plan's questions: **no maximum length and no safety stop at all**;
drops are forced to end by the clock instead, with a last phase that resets to 0:10 (O4), called "Last call" and
starting from 60 minutes (O18); **no automatic funding gate**: an admin postpones a drop by hand, any time before it
starts, to any later date, everyone who joined is told, and **entries carry over and aren't refunded** (O6); no
refund when nobody bids (O7); after B17's reviews, postpone needs two admins, as pause, resume and cancel.

## Decision
1. **No hard stop** (O4, B26): `maxDurationS` is null and deprecated; the `min(…, hard_stop)` clamp leaves
   `core.clock`, the engine and the sweeper, and resume's deadline isn't capped. A bid still never shortens the
   clock: `new_deadline = max(current_deadline, now + reset_s)`. Admins can still pause or cancel (ADR-013).
2. **"Last call"** (O4, O18, B26): a fifth phase kind, `LAST`, red like FINAL, resetting the clock, by default to
   0:10 (a drop's own `resetS` wins). The
   default phases are Warm-up 5:00 from 0, Heating 3:00 from 20 min, Hot 1:00 from 35, Final 0:30 from 45 and Last
   call 0:10 from 60. 10 s rather than the owner's first 3 s, so a bid sent on slow 3G still arrives in time; the
   minimum reset drops from 30 s to 10 s. `Phase.kind` is WARMUP, HEATING, HOT, FINAL or LAST, in order, each at
   most once, 1–5 phases, **the last one FINAL or LAST**: Last call is the default, not required (the owner,
   26 Nov 2026, B17a plan D2). `kind` is never hashed: `hash_0` keeps `phases` as `[[fromS,resetS],…]`, so every
   genesis hash and `hash_chain_cases.csv` stay as they are.
3. **Why every drop still ends.** The deadline moves only when a bid is accepted or two admins resume a paused
   drop, each time to at most that moment plus the drop's longest reset (a resume: the longer of the time left at
   the pause and the current reset). Paused time doesn't count, and a paused drop waits for two admins to resume
   or cancel it. A player has at most `maxBids` (10) bids. So, counting live time only, a drop has at most 10 bids
   per registration and ends at most its longest reset (5:00 with the defaults) after the last bid or resume. This
   is a bound in bids, not in time: joins stay open while LIVE (ADR-019) and registrations have no cap, so every
   late joiner raises it. B26's property tests check that every drop ends and that a bid never shortens the clock.
4. **No funding gate** (O6, B25): the engine's T−30 gate and its entry refunds go; `min_registrations` is unused,
   and admin create refuses `minRegistrations` from B25 (in a patch with drop-frontend's V14 admin console).
   Built by B25a (0.13.34; "As built (B25a part 1)"); the refusal is B25c's.
5. **Admin postpone** (O6, B25): `POST /admin/drops/{dropId}/postpone {startAt, reason}` moves a SCHEDULED drop,
   any time before it starts, to any later start (admin create's schedule rules apply to it). The drop stays
   SCHEDULED with the new `startAt`; `postponedFromStartAt` keeps the first start. Every registration and entry fee
   carries over and **nothing is refunded**; joining stays open until the new start. Every registrant gets
   DROP_POSTPONED (an SMS by their settings, and the inbox) saying the entry carries over and isn't refunded (O28:
   drop-frontend drafts the copy, the owner approves its money lines). The WS `postponed` message carries the new
   start and no longer ends the drop; `POSTPONED` stays in `DropStatus` for old drops but is no longer produced.
   The hash chain's genesis uses the start the drop actually starts at. **It needs two admins** (the owner, 25 Nov
   2026): the flow is ADR-013's (its amendment). Whether postpone gets a cap (how often, how far ahead) or a refund
   window, and whether cancel's creator rule applies to it, are open for B25's gate (the owner, 26 Nov 2026,
   B17a plan D3).

## Consequences
- **Golden files change once, in B26:** `tools/gen_golden.py` changes and the files that encode the hard stop or
  the default phases are regenerated (never hand-edited): `clock_cases.csv` and `phase_cases.csv`, and also
  `resume_cases.csv` (its header has `max_duration_s` and the cap at the hard stop), which the joint plan's list
  leaves out (B17a plan §5). They ship in a 0.13.x patch; drop-frontend is told before the merge and syncs them
  with its V5a in the same PR (CLAUDE.md rule 8).
- A drop with many late joiners can run long. Mitigations: the 0:10 phase, pause and cancel, and B12a's metric and
  alert on drop length (joint plan §8).
- A 0:10 reset on slow 3G: the server-synced clock, B21's 3 s bid decision ceiling, and the TOO_LATE rate watched
  per phase.
- A player who can't make the new date loses the entry (O6): the postpone message and the join sheet say so
  plainly (O28). With no cap yet, two admins can postpone a drop again and again while every entry fee stays
  held: B25's gate weighs a cap or a refund window (5).
- Without the gate, a drop with too few bidders for its prize still runs (PRD §10.2's cost-overrun risk, whose
  mitigation was the gate): an admin postpones it by hand instead, and a NO_WINNER drop's entries aren't refunded
  (O7; ADR-003 is amended by B25).
- Breaking for clients (0.13.0): `maxDurationS` null, the fifth kind (use `kind`, not the phase index), a postponed
  drop staying SCHEDULED. The admin console's V14 lands with B25 and B26.
- PRD §1.1 (Clock) and §4.1 rule 5 (four phases), §4.3 (the safety stop, the 30 s minimum), §9 (the funding gate)
  and §10.2, TDD §3.2, §5.1 and §5.3, ADR-003, ADR-008 and ADR-012 say otherwise; this record replaces them until
  B25 and B26 amend them.

## As built (B26a, 27 Nov 2026)
B26 was split at its plan gate (the owner's standing approval): **B26a** built the clock and the defaults, **B26b**
(after it, with drop-frontend's V14) admin create and the views.
- `core.clock`: `hard_stop` and `DEFAULT_MAX_DURATION_S` are gone; `start_deadline`, `new_deadline`
  (`max(current, now + reset)`), `resume_deadline` (`now + max(left, reset)`) and `next_phase_at` take no
  `max_duration_s`; `core.lifecycle`'s `phase.soon` and `core.live`'s snapshot neither, so a phase past 3 h is
  announced. `MIN_RESET_S` is 10 (the rule's code keeps its name `RESET_BELOW_30S` until B26b).
- The default phases (`core.clock.DEFAULT_PHASES`, `GET /config` `defaultDrop`) end in Last call, LAST 0:10 from
  60 min.
- **Migration 0016** drops 0001's hard-stop CHECK on `drops` (Postgres had named it `drops_check1`), only
  between drops (it refuses while one is LIVE or PAUSED, as 0015; its downgrade too, and over a drop that ran past
  its old stop, restoring the CHECK VALID); deploy the migration, then the code, with no mixed versions while a
  drop runs; **no replacement guard** (the owner, 27 Nov 2026: "Yes A"): the code keeps "a deadline never moves earlier", B12c's
  optional trigger stays optional. `drops.max_duration_s` stays `NOT NULL DEFAULT 10800`, stored and unused (a
  column comment); B26b serves it as null.
- Golden: `clock_cases.csv`, `phase_cases.csv` and `resume_cases.csv` regenerated (contract 0.13.11); the hash
  cases keep their four phases, so `hash_chain_cases.csv` and `daily_root_cases.csv` are unchanged (Decision 2).
- PRD §1.1, §4.1 rule 5, §4.3 and §8, and TDD §3.2, §4, §5.1 and §5.3 now say this; ADR-008's decision stands
  (its "Why" mentions the hard stop it no longer has).

## As built (B26b part 1, 30 Nov 2026)
B26b was split at its plan gate (the owner's standing approval): **part 1** stores and serves the kinds; **B26c**
(with drop-frontend's V14) is admin create's half (it refuses `maxDurationS`, takes and checks the kinds, caps
`fromS` / `resetS`, renames `RESET_BELOW_30S`) and serves `maxDurationS` as null.
- `drops.phases` items carry `kind` beside `from_s` / `reset_s` when the drop was made with kinds (`make seed` now,
  admin create from B26c). `kind` is never hashed: `hash_0` and the clock read `core.clock.Phase(from_s, reset_s)`.
- Every phase is sent with its `kind` (contract 0.13.28): `DropDetail.phases[]`, the WS snapshot's `phases[]`, the
  lobby's `phase`. Required and nullable: `core.schedule.phase_kinds` gives the stored kinds when they are whole
  and valid, else names a drop stored without them by its number of phases, anchored at the end (5 → the five,
  1–4 → the first n−1 of WARMUP, HEATING, HOT, then FINAL), so every result keeps Decision 2's rule; a drop of
  6–8 phases (admin create accepts them until B26c) has no valid naming and is sent `null`. No backfill (no
  migration): the rule is read time.

## As built (B25 part 1, 1 Dec 2026, contract 0.13.32, migration 0023)
B25 was split at its plan gate (the owner's standing approval): **B25** built the postpone (5), **B25a** removes the
funding gate and its refunds (4), **B25c** makes admin create refuse `minRegistrations` (with V14, after B25a).
- **The owner's answers** (1 Dec 2026): no cap on how often or how far ahead and no refund window; no creator rule
  for postpone (ADR-013's "As built (B25)"); a drop an admin postponed **skips the funding gate** (its
  `funding_checked_at` is set by the postpone), so "nothing is refunded" holds for it before B25a; the postpone
  SMS line is approved (en "{product} drop moved to {when} (Addis time). Your entry carries over to the new time;
  it isn't refunded."; the Amharic draft goes to the M6 copy review).
- **The drop** stays SCHEDULED with the later `start_at`; `drops.postponed_from_start_at` keeps the first start
  (0023: set once, by moving a SCHEDULED drop to a later start; always before `start_at`). Joins stay open
  (`core.schedule.join_open` unchanged). The engine needs no change: a timer for the old start finds it not due
  under the row lock and re-arms at the new one; the genesis is computed at the start from the stored start.
- **Notices:** DROP_POSTPONED `{startAt, previousStartAt}` in the inbox and the postpone SMS (by the user's
  switches, not a nudge) to every ACTIVE registrant, written in the approval's transaction, one set per postpone
  (their reference is the approval). The 15-minute reminder is keyed per start (`notice_fanouts.start_at`), so a
  drop postponed after its reminder gets one again before its new start.
- **WS `postponed`** carries `startAt` and `postponedFromStartAt`; until B25a the funding gate's `postponed`
  carries neither (status POSTPONED, refunded, joining closed).
- **No money moves** in a postpone. The gate's refunds stay until B25a (a money-path change, perf owed).

## As built (B25a part 1, 3 Dec 2026, contract 0.13.34, no migration)
B25a was split at its scope (the owner's standing approval): **part 1** removed the gate (4) and the rules tied
to it; **part 2**, B25d (migration 0024, 3 Dec 2026), adds a database trigger so an `ENTRY_FEE_REFUND` (and a
`DROP_CANCEL_REFUND`) can only be booked for a CANCELLED drop, and drops SCHEDULED → POSTPONED from the status
guard.
- **No funding gate:** the engine's T−30 gate (`lifecycle.check_funding`, the "gate" action,
  `core.lifecycle.gate_due` / `gate_outcome`) and its entry refunds are gone. A drop starts at its `start_at`
  whatever its registrations (`min_registrations` is stored and decides nothing; admin create still asks for it
  until B25c). Only a cancel refunds (ADR-003's amendment). The engine's sweep lists starts, closes and
  `phase.soon` only.
- **POSTPONED** is no longer produced; old drops the gate stopped keep it (final, every entry refunded), and every
  reader keeps them (results, My drops, the public log, the live snapshot, the reports, the invariants). WS
  `postponed` always carries `startAt` and `postponedFromStartAt` (both required in the schema).
- **The postpone** no longer writes `funding_checked_at` (B25's bridge); the invariant `moved_drop_gated` checks
  that a moved drop is never POSTPONED.
- **The schedule's lead** (B25a plan D2): admin create's `startAt`, publish and a postpone's new start need **15
  minutes** (`core.schedule.MIN_START_LEAD_MS`; 30 before, the gate's window): players' notice, since the 15-minute
  reminder sends between T−15 and T−10. `registrationOpensAt` only has to be before the start (the T−30 rule
  went with the gate; a join stays open while LIVE, ADR-019). B25e (the owner, 4 Dec 2026): the lead is a setting,
  `MIN_START_LEAD_S`, 900 s by default and never less in production; a test environment may go down to 60 s
  (staging's admin service: 60), where a drop that close gets no 15-minute reminder.
- The worker still sends the refund notice for a `drop.postponed` event written before the deploy, and the gate's
  SMS lines stay to render such a row (to remove before launch).

## As built (B26c, 3 Dec 2026, contract 0.13.36, no migration; B25c folded)
The owner made drop-frontend's V14 admin console the next phase (3 Dec 2026, "Start B26c") and chose a patch
for the breaking request changes ("ship B26c as patch 0.13.36"), as 0.13.0 had declared them.
- **Admin create follows (1), (2) and (4):** every phase takes its `kind` (`AdminPhase.kind`, required; 1–5
  phases, in order, each at most once, the last FINAL or LAST: `core.schedule.validate_phase_kinds`), stored
  with the phase (never hashed). `maxDurationS` and `minRegistrations` are refused (exact body); the insert takes
  `max_duration_s`'s column default (unused) and `min_registrations = 0`. `DropDetail.maxDurationS` is always
  null; `AdminDropRow` has no `minRegistrations`.
- **The safety stop's rules are gone from the guardrails** (`MAX_DURATION_OUT_OF_RANGE`,
  `PHASE_AFTER_SAFETY_STOP`), and two caps take the bound it gave the clock's inputs: a reset of at most an hour
  (`RESET_TOO_LONG`), a phase starting within three hours (`PHASE_TOO_LATE`). The 10 s minimum's code is
  `RESET_TOO_SHORT` (`guardrail.reset_too_short`). One rule set at create, at publish and for the default drop
  terms at start-up.
- **Old drops:** a DRAFT made before B26c without kinds publishes when it has 1–5 phases (named by count, B26b's
  read rule, which stays for every drop stored without kinds); one of 6–8 phases is refused at publish
  (`guardrail.phases_length`). A published drop of 6–8 phases made before B26c is still served with `kind` null.

## Rejected
- **A safety stop of any length:** the owner wants none (O4); pause and cancel remain.
- **A 3 s last phase** (the owner's first suggestion): a bid on slow 3G would often arrive too late.
- **An automatic funding gate with refunds** (today's T−30 gate): replaced by an admin's postpone (O6).
- **Refunding entries on a postpone, or asking players to join again for the new date** (TDD v1.1's POSTPONED):
  entries carry over (O6).

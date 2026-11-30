# B26b — Admin create without a hard stop, and phase kinds stored and served

**Status:** split from B26 at its plan gate (27 Nov 2026, the owner's standing approval); B26a (the clock, Last
call in the defaults, migration 0016) built first. **Split again at its own plan gate (30 Nov 2026, the
project-lead's split, the owner's standing approval): part 1 here, the phase kinds stored and served (contract
0.13.28, `plan.md`); the admin-create half is B26c (`docs/tasks/B26c/spec.md`), timed with drop-frontend's V14.**
The Scope below is as first written; the items marked **(B26c)** moved there.
**Depends on:** B26a
**Read first:** `docs/tasks/B26/spec.md`, `docs/tasks/B26a/report.md`, ADR-020 §2, `contracts/openapi.yaml`
(every `x-task: B26b` mark and every B26b `x-pending`), `app/modules/drops`, `app/modules/admin`, `tools/seed.py`

## Goal
Admin create and the drop views follow ADR-020: no `maxDurationS`, and every phase named by its `kind`.

## Scope
- **(B26c)** Admin create refuses `maxDurationS` (422) and takes `Phase.kind` on every phase, checked by
  `core.schedule.validate_phase_kinds` (1–5 phases, in order, each at most once, the last FINAL or LAST); publish
  checks them again. `validate_phases(…, None)` everywhere (the safety-stop rules go with the field).
- **(B26c)** An upper cap on `fromS` and `resetS` now that no safety stop bounds them (BACKLOG §4 B26, B18 report).
- The kinds are stored with the phases (`drops.phases` jsonb; `kind` is never hashed: `hash_0` keeps
  `[[fromS,resetS],…]`), served on `Phase.kind` in `DropDetail` and the WS snapshot; a drop created before B26b
  gets its kinds by the plan's rule (by index from the defaults, or none). *(Plan D1: by count, anchored at the
  end; D2: null for 6–8 phases.)*
- **The lobby's phase too** (B21a, 0.13.15): `lobbyFields.phase.kind` is marked B26b and not required. B26b sends
  it (`app/modules/live/lobby.py` `build_lobby`, `messages.LOBBY_PHASE_FIELDS` gains `kind`), removes the mark and
  puts `kind` back in `lobbyFields.phase.required` (a drop without kinds can't make it required: say how at the
  plan).
- **(B26c)** `DropDetail.maxDurationS` and the admin views: always null. `drops.max_duration_s` stays as B26a left it
  (`NOT NULL DEFAULT 10800`, unused): inserts take the default, so no migration is expected.
- **(B26c)** The rule's code `RESET_BELOW_30S` (`errors[].type` `guardrail.reset_below_30s`) renamed for the 10 s minimum, in
  the same patch as V14; the 422 messages that still name "the safety stop" (`drops/service.py`'s
  `MAX_DURATION_OUT_OF_RANGE`, `PHASE_AFTER_SAFETY_STOP`) go with the field (B26a contract-keeper NIT).
- `tools/seed.py`: phases with kinds, no `maxDurationS` (both done: B26a left `max_duration_s` to the column default).
- Contract 0.13.x patch: the B26b marks and `x-pending` entries go.

## Gates
`make gate` (B13b), on AC power; `make perf AB=main` only if the diff reaches a perf path. Reviewers:
contract-keeper, concurrency-clock if the admin lock or publish path changes.

# B26c — Admin create without a hard stop and with phase kinds; `maxDurationS` null

**Status:** split from B26b at its plan gate (30 Nov 2026, the project-lead's split, the owner's standing approval):
B26b's admin-create half, after B26b part 1 (contract 0.13.28: every phase served with its `kind`). **In progress**
(`task/B26c`, plan 3 Dec 2026; folds B25c). It was timed with drop-frontend's V14 admin console; the owner lifted
the hold on 3 Dec 2026 (V14 is the next phase, "Start B26c"), so B26c ships first and V14 builds on its patch.
Done: merged into main `26c1eed` (3 Dec 2026): contract 0.13.36, a patch on the owner's word (breaking for
admin-create clients only). Admin create takes a `kind` on every phase (1–5 phases, the five in order, the last
FINAL or LAST), refuses `maxDurationS` and `minRegistrations` (B25c folded in), caps `resetS` at 3600 and `fromS` at
10800, and names the 10 s minimum `guardrail.reset_too_short`; publish checks the phase rules and stored kinds again
(an old DRAFT of 6–8 phases or with a reset over an hour is refused); `DropDetail.maxDurationS` always null;
`AdminDropRow.minRegistrations` gone; one `PhaseKind` (core's). No migration (head 0024), no golden change.
`make gate` owed (BACKLOG §3); no perf path.
**Depends on:** B26b part 1 (merged: the kinds stored in `drops.phases`, served on `Phase.kind`, the read rule
`core.schedule.phase_kinds`).
**Read first:** `docs/tasks/B26b/spec.md`, `docs/tasks/B26b/plan.md` (D1–D4) and `report.md`, `docs/tasks/B26/spec.md`,
`docs/tasks/B26a/report.md`, ADR-020 §2 and its "As built" notes, `contracts/openapi.yaml` (every `x-task: B26c`
mark and every B26c `x-pending`: `AdminPhase.kind`, `AdminDropCreate`, `AdminDropCreate.maxDurationS`,
`DropDetail.maxDurationS`), BACKLOG §4 "### B26c" (B26b's admin-create row, moved there at B26b's close), `app/modules/drops`
(`create_draft`, `_check_phases`, `publish`), `app/modules/admin` (`AdminDropCreateIn`, `PhaseIn`, the admin views).

## Goal
Admin create follows ADR-020: no `maxDurationS`, and every phase named by its `kind`, so every drop created from
then on is stored with its kinds and none needs B26b's read rule.

## Scope
- **Admin create refuses `maxDurationS`** (422) and **takes `kind` on every phase** (`AdminPhase.kind` required),
  checked by `core.schedule.validate_phase_kinds` (1–5 phases, in order, each at most once, the last FINAL or LAST);
  publish checks them again. **Plan question:** what publish does with a DRAFT stored without kinds (made before
  B26c, possibly with 6–8 phases): refuse it (name the code) or accept it and name it by `phase_kinds`. `validate_phases(…, None)` everywhere (the safety-stop rules go with the field), and
  `MAX_PHASES` follows the kinds (at most 5). The kinds are stored with the phases (`drops.phases` items' `kind`,
  as `tools/seed.py` already does since B26b); `kind` is never hashed.
- **An upper cap on `fromS` and `resetS`** now that no safety stop bounds them (BACKLOG §4, B18 report, B26a
  contract-keeper NIT): the plan proposes the values.
- **The rule's code `RESET_BELOW_30S`** (`errors[].type` `guardrail.reset_below_30s`) renamed for the 10 s minimum,
  in the same patch as V14. The 422 messages that still name "the safety stop" (`drops/service.py`'s
  `MAX_DURATION_OUT_OF_RANGE`, `PHASE_AFTER_SAFETY_STOP`) go with the field (B26a contract-keeper NIT).
- **`DropDetail.maxDurationS`: always null** (so also admin create's 201, which is a `DropDetail`; no admin view
  serves `maxDurationS`, and `app/modules/admin/router.py`'s phases are the audit payload). A value players receive
  changes, paired with the refusal. `drops.max_duration_s` stays as B26a left it (`NOT NULL DEFAULT 10800`, unused): inserts take the
  default, so no migration is expected.
- **B26b's read rule stays** for the drops stored without kinds before B26c (`core.schedule.phase_kinds`). Once
  admin create caps phases at 5, no new drop gets a null `kind`; whether `Phase.kind` can then drop `null` (it is
  required and nullable since 0.13.28) is the plan's call (narrowing a response type is not breaking for clients,
  but old 6–8-phase drops in a database would need the plan's answer).
- **Contract 0.13.x patch, with V14:** the B26c marks and `x-pending` entries go; `AdminPhase.kind` required. The
  "until B26c" prose goes too (`contracts/openapi.yaml` at 0.13.28: `/config`'s description, `POST /admin/drops`,
  the lifecycle command's publish text, `Phase.kind`'s description (the rule and null), `AdminPhase`'s
  description, `DropDetail.maxDurationS`, `AdminDropCreate`'s description ("1–8 phases", "V2 (B26c)") and
  `AdminDropCreate.maxDurationS`), and the WS `phase.kind` / `lobbyFields.phase.kind` descriptions.

## Gates
`make gate` (B13b), on AC power; `make perf AB=main` only if the diff reaches a perf path. Reviewers:
contract-keeper, concurrency-clock if the admin lock or publish path changes.

# B26b plan — part 1: phase kinds stored and served

**auto-approved** (chain mode, started by /pm on 30 Nov 2026). Every D-decision below takes the recommended
answer under **the owner's standing approval (27 Nov 2026, "Yeah lets accept there recommendations")**. None of
them is a money rule, a golden file, a breaking contract change, a removed protection or a change to what
existing players receive.

Branch `task/B26b` from main `f2e9fb6` (contract 0.13.27, migration head 0020). Worktree `b26b-f885c1`.

## 1. What part 1 does

drop-frontend's live room, Home's live cards and the lobby take the phase word ("Hot", "Last call") and the red
of FINAL / LAST from `Phase.kind`. The server already holds the kinds of the default terms
(`GET /config` `defaultDrop`, B18). It doesn't yet store them with a drop or send them with its phases.

- **Stored:** each `drops.phases` jsonb item can carry `"kind"` beside `from_s` / `reset_s`. `tools/seed.py`
  writes them (its drops are on the five default phases). Admin create keeps writing `{from_s, reset_s}` until
  B26c, because its request has no `kind` until then. Nothing hashes `kind`: `hash_0` is built from
  `core.clock.Phase(from_s, reset_s)`, the readers (`drops`, `public_log`, `invariants`) take only those two keys,
  and `core.clock.Phase` stays a 2-tuple.
- **The rule** (`core.schedule.phase_kinds`, pure, tests first) gives the kinds a drop is served with:
  - its stored kinds, when every phase has one and together they pass `validate_phase_kinds`;
  - else **by count, anchored at the end** (D1): 5 phases → WARMUP, HEATING, HOT, FINAL, LAST (the only valid
    naming of five). 1–4 phases → the first n−1 of WARMUP, HEATING, HOT, then FINAL, so 4 phases → the pre-B26a
    defaults' names, 1 phase → FINAL. Every result passes `validate_phase_kinds`;
  - else (6–8 phases, which admin create accepts until B26c caps phases at 5) → none (D2).
- **Served:** `kind` on every phase of `DropDetail.phases[]`, the WS snapshot's `phases[]` and the lobby's
  `phase`. It is **required everywhere it is sent, and null only for a drop the rule can't name** (6–8 phases,
  D2). The kinds are worked out once per read, in `drops._view` / `drops.live_view`. The lobby takes
  `kinds[phase_index]` on each build, so a tick costs nothing more.
- **Untouched:** `lock_for_bid` / `DropForBid`, `lock_for_lifecycle`, `RunningDrop`, `due_work`, the admin views,
  admin create and publish. No lock, clock, deadline, outbox or bid-path change.

## 2. Acceptance criteria → tests

| # | Criterion | Test(s) |
|---|---|---|
| 1 | The rule: stored kinds win when complete and valid; else by count anchored at the end (1–5); else none (0, 6–8) | `tests/unit/core/test_schedule.py::test_default_kinds_by_count`, `::test_default_kinds_pass_the_kind_rule`, `::test_stored_kinds_win`, `::test_incomplete_or_invalid_stored_kinds_fall_back`, `::test_no_kinds_past_five_phases` |
| 2 | Any stored list → the result is None or a valid naming of exactly that many phases (property) | `tests/property/test_schedule_props.py::test_served_kinds_are_valid_or_none` |
| 3 | `DropDetail.phases[]` carries `kind`: stored kinds for a drop that has them; the rule for one without (an admin-created drop of the 4 old defaults → WARMUP…FINAL; the five → …LAST); null on every phase of a 6-phase drop | `tests/integration/test_drops_api.py::test_detail_fields` (updated), `::test_detail_phase_kinds_stored_win`, `::test_detail_phase_kinds_by_the_rule`, `::test_detail_phase_kinds_null_past_five` |
| 4 | The WS snapshot's `phases[i].kind`, valid against the schema, with `kind` required; null past five phases | `tests/unit/live/test_snapshot_build.py::test_live_clock_fields` (updated), `::test_phases_carry_their_kinds`, `::test_kinds_null_past_five_phases`, `::test_every_status_validates` |
| 5 | The lobby's `phase.kind` = the kind at the lobby's phase index (at build time, so a phase boundary between read and build names the new phase); null past five phases; valid with `kind` required | `tests/unit/live/test_lobby.py::test_live_lobby` (updated), `::test_the_phase_is_at_build_time_not_read_time` (+ kind), `::test_lobby_kind_null_past_five_phases` |
| 6 | `messages.PHASE_FIELDS` and `LOBBY_PHASE_FIELDS` gain `kind` and equal the schema; `trim` keeps it | `tests/unit/live/test_messages.py::test_allowed_fields_are_the_schemas`, `::test_trim_keeps_only_schema_fields` (updated) |
| 7 | Every produced WS message validates against the schema (snapshot and lobby with `kind`) | `tests/contract/test_b08_ws_messages_match_schema.py` (unchanged, now with `kind` required) |
| 8 | `kind` never reaches `hash_0`: a seeded drop with stored kinds keeps its genesis hash; the B11 invariant finds no violation | `tests/integration/test_invariants.py::test_seeded_drops_store_kinds_and_keep_their_genesis` (new), `::test_seeded_db_has_zero_violations` |
| 9 | `tools/seed.py` writes the five default phases with their kinds | `test_seeded_drops_store_kinds_and_keep_their_genesis` |
| 10 | Contract 0.13.28: B26b's `kind` marks gone and `kind` required in the three shapes (nullable); admin create's phase is its own schema with `kind` marked B26c; every other B26b mark retagged B26c; no mark names B26b; CHANGELOG lists the marks | `tests/contract/test_b17_v2_contract.py` C14, C16, C25 (updated), `::test_no_b26b_mark_left`, `::test_phase_kind_required_where_served`, `::test_changelog_lists_every_mark`; `python -m tools.contract_drift`; `python -m tools.contract_marks` |
| 11 | Responses match the contract (DropDetail) | `tests/contract/test_b05_responses_match_contract.py` (the implemented view, now with `kind` required) |

## 3. Files

- `app/core/schedule.py`: `PhaseKind`, `PHASE_KINDS` typed with it, `default_kinds(count)`, `phase_kinds(stored)`;
  the module docstring. `app/core/README.md`.
- `app/modules/drops/service.py`: `DropView.phase_kinds`, `LiveDrop.phase_kinds` (`tuple[PhaseKind, ...] | None`);
  `_kinds(raw)`; `_view` reads its phases through `_phases`.
- `app/modules/drops/schemas.py`: `PhaseOut.kind: PhaseKind | None` (always sent).
- `app/modules/live/snapshot.py`, `app/modules/live/lobby.py`, `app/modules/live/messages.py`.
- `tools/seed.py`: `_phases_json` with kinds.
- `tests/_drops.py`: `phases_json` / `insert_drop` take optional kinds.
- Contract: `contracts/openapi.yaml` (0.13.28), `contracts/ws-events.schema.json`, `contracts/CHANGELOG.md`.
- Docs: `docs/tasks/B26b/spec.md` (Status and Scope: part 1), new `docs/tasks/B26c/spec.md` (the rest), ADR-020
  "As built (B26b part 1)", TDD §3 `phases jsonb` comment, the drops and live module READMEs if they list the
  view fields.
- **No migration** (head stays 0020; B22e keeps 0021). **No golden change** (`tools/gen_golden.py` untouched;
  `kind` is never hashed, and the rule is the server's, not drop-frontend's). **No dependency.**

## 4. Contract (first), patch 0.13.27 → 0.13.28

- `Phase.kind` (openapi): mark goes; `required: [fromS, resetS, kind]`; `type: [string, "null"]` with `null` in
  the enum; the description gives the rule for drops without stored kinds and says the server's kind is the
  authority (clients never infer it from the index or the reset).
- **`AdminPhase`** (new, D3): `AdminDropCreate.phases.items` stops sharing `Phase`. It is `{fromS, resetS}` today,
  with `kind` marked `x-implemented: false, x-task: B26c`, so the implemented view of admin create's request is
  what the server accepts (it answers 422 to an unknown `kind` until B26c). Nothing on the wire changes.
- WS `$defs.phase.kind` and `lobbyFields.phase.kind`: marks go; both added to `required`, nullable as above.
- Retagged B26b → B26c: the `/config` and `POST /admin/drops` and publish prose, `DropDetail.maxDurationS`'s
  x-pending ("always null"), `AdminDropCreate`'s x-pending and "V2 (B26b)" text, `AdminDropCreate.maxDurationS`'s
  description and x-pending.
- CHANGELOG 0.13.28: what drop-frontend does (read `kind` in the three places; `kind: PhaseKind | null`; by index
  only when null; admin create unchanged until B26c with V14), deploy order (any), the marks.
- **Not breaking:** `kind` was never served (marked), and the change only adds output. Admin create's accepted
  body is unchanged.

## 5. Decisions (standing approval, 27 Nov 2026)

- **D0, the split:** part 1 here (the project-lead's). The rest is **B26c** (next free ID), timed with
  drop-frontend's V14: admin create refuses `maxDurationS` and takes and validates kinds (1–5 phases), the
  `fromS` / `resetS` caps, the `RESET_BELOW_30S` rename, the 422 texts naming the safety stop, and
  `DropDetail.maxDurationS` / the admin views null (a value players receive changes, paired with the refusal).
- **D1, a drop without stored kinds:** **A, by count anchored at the end** (recommended). B, by index from the
  defaults (the spec's wording), leaves a 1–3-phase drop without FINAL or LAST, against ADR-020 §2's rule. C, none,
  leaves every admin-created drop unnamed until B26c.
- **D2, 6–8 phases:** **A, `kind` required and nullable, null only for such a drop** (recommended; B26c's 5-phase
  cap stops new ones). B, cap admin create at 5 now, tightens a request ahead of V14 (an owner ask). C, the lobby's
  `kind` not required, fails the spec's criterion.
- **D3, the shared `Phase` schema:** **a separate `AdminPhase` for admin create's request** (my recommendation;
  the project-lead suggested a note on `AdminDropCreate` instead and left it to contract-keeper). Required-and-
  nullable `kind` on output can't share a schema with an input that refuses `kind` today and will require a
  non-null one from B26c. The split keeps the implemented view true for both.
- **D4, read-time rule, no backfill** (the project-lead's): a backfill covers neither the drops admin create makes
  until B26c nor the gap, 0003's write guard refuses `phases` changes on published drops, and a migration on
  `drops` pulls in every perf test and takes B22e's 0021.
- **D5, gates:** at the owner's word (no `make gate` / `make perf` / `make verify` for now): `make check`, the new
  and changed test files (with `-o faulthandler_timeout=600`, output to a file). `make gate` and
  `make perf AB=main` (the gateway's lobby and snapshot, `app/modules/live`) are owed, recorded in the report.

## 6. Backlog rows

- **Taken:** §4 B26b "019, rest: the phase kinds a live join relies on" (CHANGELOG 0.13.13, B20a report §7).
- **Left, retagged to B26c at the close:** §4 B26b's admin-create row; §4 B25's lockstep row ("B26b refuses
  `maxDurationS`… B26b first, then B25" → B26c); §1 B26a's left NIT (the 422s naming the safety stop).
- **Left as is:** §4 B09f `in_final_phase` by kind (the owner's call at the telebirr phase; kinds can be read
  from now on).

## 7. Review panel

contract-keeper (the three shapes, `AdminPhase`, the marks, the CHANGELOG) and concurrency-clock (the snapshot and
the lobby's phase-to-kind mapping on the gateway tick; nothing near the drop lock, the clock or `hash_0`).
ledger-money and security-privacy: not needed (no money, auth or personal data).

## 8. Doc conflicts (listed, each covered by a decision)

1. The spec's "by index from the defaults, or none" vs ADR-020 §2 / `Phase.kind` ("the last FINAL or LAST"): by
   index breaks the rule for 1–3 phases → D1.
2. The spec's "`kind` back in `lobbyFields.phase.required`" vs admin create and `core.schedule` still allowing 1–8
   phases until B26c → D2.
3. `Phase` shared by `DropDetail` (output) and `AdminDropCreate` (input) → D3.
4. CHANGELOG 0.13.11 told drop-frontend "don't infer Last call from index 4: `kind` comes with B26b". Under D1 the
   server names drops without stored kinds; 0.13.28 says the server's `kind` is the authority and clients still
   never infer it.
5. The spec's Status / Gates describe all of B26b timed with V14; part 1 isn't tied to V14 → the spec's Status is
   updated, the rest moves to B26c's spec.

## 9. Risks

- **Perf (owed):** the kinds are read once per snapshot read, the lobby indexes a tuple. The snapshot grows by
  five short strings.
- **Hash:** stored `kind` must never reach `hash_0` → criterion 8.
- **drop-frontend's mocks:** `kind` becomes required in the three shapes, so their fixtures and samples need it at
  the 0.13.28 sync (the CHANGELOG says so).

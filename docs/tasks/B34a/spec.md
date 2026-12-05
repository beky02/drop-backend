# B34a — Polls, part a: the tables, the admin routes and the shared read

**Status:** split from B34 at its plan gate (5 Dec 2026), as the project lead's close of B33 proposed and drop-frontend's
PM agreed (their F81, the vote section, starts after B34b). The owner's word, in /pm's session (5 Dec 2026): "Yes,
start B34", covering both halves. The whole task, its why and its acceptance criteria are in `docs/tasks/B34/spec.md`;
this file says which part is here.
Done: merged into main `63d452f` (5 Dec 2026): the poll tables, admin create/open/close and the shared
`GET /polls/current`. Contract 0.13.43, migration 0026. `make gate`, `make perf AB=main` (every perf test) and the
full `make verify` owed (BACKLOG §3). B34b next.
**Depends on:** B31 (merged `589980a`: shared, token-less public reads and the `Cache-Control` rule).
**Blocks:** B34b (the vote and `Me.openPollChoice`).

## Scope (B34's spec, the parts named)
- §1 Data: the `polls` module and migration `0026_polls` with all three tables and every database rule both halves
  need (B34b has no migration): one OPEN poll at a time, `poll_votes` insert-only and unique on (poll, user), an
  option of another poll impossible, the vote's database backstop (OPEN and inside its times by
  `clock_timestamp()`).
- §2 The public read `GET /polls/current`: shared and token-less (B31's rule), percentages that add to 100 (a pure
  function in `app/core` with property tests), the counting method.
- §5 Admin: create (2–6 options, `opensAt`, `endsAt`), open, close, read results; ADMIN and OPS, one admin, audited.
- §6 Privacy for what this part serves: the read and the admin results are totals only.
- §7 Contract: the routes, `Poll`, the admin schemas; 0.13.43 and its CHANGELOG entry. No new `ErrorCode` here: both
  new codes are the vote's (B34b).

## Acceptance criteria (from B34's)
1. B34's criterion 1, whole.
4. B34's criterion 4, whole.
5. B34's criterion 5, its first sentence: `poll_votes` refuses UPDATE and DELETE (a test). The privacy sentences and
   `Me.openPollChoice` are B34b's.
6. B34's criterion 6 for 0.13.43.

## Not here
The vote route, `ALREADY_VOTED` / `POLL_CLOSED`, `Me.openPollChoice`, B34's criteria 2 and 3: B34b.

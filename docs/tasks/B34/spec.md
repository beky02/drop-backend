# B34 — "You pick the next prize": polls, one vote per player

**Status:** proposed 5 Dec 2026 by /pm, from the V3 joint plan (`docs/v3-joint-plan.md`, Q4). **The owner's direct
answer, in /pm's session (5 Dec 2026):** "lets have the vote". drop-frontend builds the Home's vote section as F81 on
this task.
**Split (5 Dec 2026, at the plan gate):** B34a (`docs/tasks/B34a/`: the tables, admin, `GET /polls/current`; contract
0.13.43) and B34b (`docs/tasks/B34b/spec.md`: the vote, `Me.openPollChoice`; 0.13.44). F81 starts after B34b.
**Depends on:** B31 (merged `589980a`: shared, token-less public reads and the `Cache-Control` rule).
**Read first:**
- CLAUDE.md: rules 2, 4, 5, 6, 7 and 11, the architecture boundaries (a new module reaches others only through
  `interface.py`).
- `docs/v3-joint-plan.md`; the owner's handoff `docs/drop-handoff-v3/` (BACKEND §2 Poll / PollOption / PollVote and
  §3.3; API §1 Poll and §4: the designer's sketch, not our names; FRONTEND §2 item 9).
- drop-frontend's map: `../drop-frontend/docs/tasks/F77/v3-map.md` row 9.
- `contracts/openapi.yaml`:
  - the `Cache-Control` rule;
  - the `/me/*` writes' order (session → body and Idempotency-Key → consent → rate limit);
  - a public read like `GET /winners`;
  - an admin write like `POST /admin/products` (roles, audit, one admin).
- The audit module and the `admin` surface, as B29 used them.

## Why
The V3 Home has a "You pick the next prize" section:
- a few prize options, each with its share of the votes as a percentage;
- the total number of votes and the day the vote ends;
- for a guest, "Sign in to vote";
- for a player who voted, their choice.

DROP staff open a poll, close it, and then publish the winning prize as a normal drop, by hand.

## Scope
1. **Data:** a new module `polls`, with three tables in one migration (the next free revision at plan time; 0025 is
   B33's):
   - `polls`: id (UUIDv7), title, `opens_at`, `ends_at`, status (DRAFT, OPEN, CLOSED), and who created it and when;
   - `poll_options`: id, poll, label, position;
   - `poll_votes`: poll, option, user, `created_at`.
     - It is insert-only, like the other append-only tables: a trigger refuses UPDATE and DELETE, as rule 4's tables do.
     - It is unique on (poll, user): one vote per player, never changed.

   Labels are one language, like product names (English default, the owner's "Accept all", 5 Dec 2026). At most one
   poll is OPEN at a time; the plan enforces it in the database.
2. **The public read:** `GET /polls/current`.
   - It returns the OPEN poll, or null: options in order, each with its votes and `percent`, the `totalVotes`, and
     `endsAt`.
   - **The percentages add up to exactly 100** when there are votes (largest remainder). All are 0 with no votes. This
     is a pure function in `app/core` with property tests (no golden file: no clock, fee or limit maths).
   - It is token-less and shared under B31's rule, up to N seconds old. The plan picks N within drop-frontend's 30–60 s:
     the app reads it with the Home's lists, and there is no socket event. It carries nothing personal, and an
     Authorization header doesn't change it.
   - The plan says how totals are counted cheaply at 10,000 voters: one grouped count served from the shared cache,
     or a counter row updated in the vote's transaction.
3. **The voter's choice is on `GET /me`**, which the app reads once a session, so there's no new private read on every
   Home open (drop-frontend's F81 note).
   - `Me.openPollChoice` is `{pollId, optionId}` for the open poll if the caller voted, else null.
   - `users` reads it through `polls`' `interface.py`.
   - The plan checks that `/me`'s query cost stays flat: one indexed lookup on (poll, user).
4. **The vote:** `POST /polls/{id}/votes` with `{optionId}`.
   - It needs a session and the current consent, and an active account. Suspended or closed accounts get 403, as on
     other writes.
   - It takes an `Idempotency-Key`. A replay returns the stored answer.
   - The order of checks is the `/me/*` writes' order (session → body and Idempotency-Key → consent → rate limit),
     using the writes' bucket or its own; the plan picks.
   - Answers (drop-frontend's F81 note):
     - a guest → 401, and the app opens sign-in first;
     - a second vote in the same poll → 409 `ALREADY_VOTED`, with the choice unchanged;
     - an option of another poll → 422;
     - a CLOSED poll, or one past `ends_at` → 410 `POLL_CLOSED`;
     - an unknown poll or a DRAFT one → 404.
   - **"Past `ends_at`" is decided by `clock_timestamp()` inside the transaction** (rule 2), never by the app's clock.
   - The answer carries the updated poll, as the public read shows it, and the voter's choice. The app writes both and
     doesn't read again.
   - New `ErrorCode` values: `ALREADY_VOTED` and `POLL_CLOSED`. The plan checks the names against the contract's list.
5. **Admin** (the admin surface; roles ADMIN and OPS; one admin; every change audited: who, what, when, with no
   personal data):
   - create a poll with 2–6 options and its `opens_at` / `ends_at`;
   - open it: from DRAFT, refused while another poll is OPEN;
   - close it early;
   - read results: totals per option.

   A poll closes on its own at `ends_at`: the read and the vote both treat it as closed from then, with no job needed.
   The plan says whether a status sweep is still worth it. Options can't change once the poll is OPEN. The admin UI
   waits on the owner (29 Nov 2026), so this is the API and the Postman collection only.
6. **Privacy:** no answer ever shows who voted for what. Only totals are public, and the admin results are totals too.
   Votes are never logged with the user id beyond the table itself.
7. **Contract:**
   - the routes, the `Poll` schema and the two error codes;
   - a `CHANGELOG` entry;
   - the next free patch at plan time (B32, B33 and B21j also want one; the plan updates the README line);
   - drop-frontend's contract request, if they send one, goes to `accepted` at the plan gate and `in-contract` on
     merge. The task session tells drop-frontend's PM.

## Not in scope
- A `home_changed` socket event (drop-frontend's call: no Home-wide refetch at 8 PM; the section refreshes when the
  Home is opened again).
- Changing a vote.
- Several open polls at once.
- Publishing the winning prize as a drop: staff do that by hand.
- The admin UI.
- Amharic labels.
- Analytics: later, the owner.

## Acceptance criteria
1. With a poll OPEN, `GET /polls/current`:
   - shows its options, `totalVotes`, `endsAt`;
   - shows percentages that add to 100, a property test over many vote counts;
   - is shared token-less and returns the same answer with or without a token (a test).
2. A player votes once:
   - a second vote is 409 `ALREADY_VOTED` and changes nothing;
   - a replay with the same Idempotency-Key returns the first answer;
   - a vote after `ends_at` by the database clock is 410 `POLL_CLOSED` (a test that moves the database clock, not the
     app's);
   - two concurrent first votes by the same player leave exactly one row (a test).
3. Without the current consent the vote is 403 `CONSENT_REQUIRED`. A guest gets 401. A suspended account gets 403.
4. Admin creates, opens and closes a poll, and every change is audited. Opening a second poll while one is OPEN is
   refused.
5. `poll_votes` refuses UPDATE and DELETE (a test). No answer or log line names a voter's choice except that voter's own
   `GET /me` and vote answer. `Me.openPollChoice` shows the caller's choice for the open poll, and null before they vote
   or with no open poll (a test).
6. Contract drift passes; the CHANGELOG says what the mini-app sees.

## Gates
- `make check`, the task's own tests, and the slow files it touches, by file: the new module's integration tests, the
  migration's tests, admin.
- No perf path: a new module, not the bid path, the engine, the gateway, the webhook or `app/entrypoints/api.py` beyond
  mounting a router. If mounting the router touches `api.py`, the plan says so and `make perf AB=main` is owed (BACKLOG
  §3).
- `make gate` owed under the owner's standing word.
- **Reviews:**
  - contract-keeper (required);
  - concurrency-clock (`ends_at` against `clock_timestamp()`, one vote under concurrency);
  - security-privacy (votes are private, admin input, rate limits).

**Size:** M–L (~3–4 h + gates): a new module, a migration with three tables, two player routes, one `Me` field and four admin routes.
**Owner decisions:** made: the vote is in ("lets have the vote"). The cache age, the counting method and the route
names take the recommended answers under the standing approval of 27 Nov 2026: no money moves, the contract change is
additive, no protection is removed.

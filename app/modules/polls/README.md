# modules/polls

"You pick the next prize": polls, one vote per player (V3 Home; the owner's "lets have the vote", 5 Dec 2026).
**Task:** B34a (the tables, admin, the public read), B34b (the vote, `Me.openPollChoice`) · **Status:** B34a done.
Owns `polls`, `poll_options`, `poll_votes` (migration 0026). Import `app.modules.polls.interface` only.

| Route | What |
|---|---|
| `GET /polls/current` | Public (no auth dependency: an Authorization header is ignored). Always 200 `{poll: Poll \| null}`: the OPEN poll inside `opens_at <= clock_timestamp() < ends_at`, its options in order with `votes` and `percent` (`core.polls.percents`: add to 100 with votes, all 0 without), `totalVotes`, `endsAt`. A shared read (`app/shared/shared_reads.py`, N = 30): anonymous reads within 30 s are one database read per process. Two per-process caps of 2 (the read the cache can keep: no token, no query; and the rest, so a cache-bypass flood never takes the refresh's slot) and a 2 s statement limit → 503 + `Retry-After: 1`. No per-address limit at the ingress (as `/v1/drops`: carrier NAT) |
| `/admin/polls*` | In `modules/admin` (`polls_router.py`): create, open, close, list; ADMIN and OPS; audited |

- **Times and status (plan D5):** `opens_at` / `ends_at` are set at create; `open` makes a DRAFT OPEN. A poll is
  current while OPEN and inside its times by the database clock; from `ends_at` on it reads CLOSED
  (`core.polls.status_at`), with no job. `open` first closes an OPEN poll past its end (`closed_at` = its end),
  so `polls_one_open` counts only a live one. `guard_poll` stamps `opened_at` / `closed_at` itself (`closed_at` =
  the earlier of the clock and `ends_at`); the app sets `status` only (its one column grant).
- **Locks (D10):** the poll row only (`FOR UPDATE` in open and close; B34b's vote and `guard_poll_vote` take it
  `FOR SHARE`), outside the drop and payment lock orders. Of two opens at once the second meets `polls_one_open`
  (23505) → 409 `INVALID_STATE`. An open reads the clock once, after its lock, for both of its checks. Row share
  locks aren't fair: a steady stream of votes can keep a close or an open waiting past its 2 s `lock_timeout`
  (503: retry); fine at the rates expected, and B34b answers an ended poll's votes before any lock. Past ~500
  votes a second, fair advisory locks would need a migration (a BACKLOG row).
- **Counting (D3):** one grouped count per option, an index-only scan of `poll_votes (poll_id, option_id)`; no
  counter row (a hot row in every vote's transaction, and a second copy of the truth).
- **Database rules (0026):** a poll is born a DRAFT and never removed; its title, times and options never change
  (options go into a DRAFT only); `poll_options` and `poll_votes` are insert-only; one vote per (poll, user)
  (the primary key, also B34b's `/me` lookup); an option of another poll is refused (composite foreign key);
  `guard_poll_vote` refuses a vote unless the poll is OPEN and inside its times (55000), stamping `created_at`.
- **Privacy (rule 11):** only totals leave this module. No read returns a voter's id; `drop_readonly` reads
  nothing of `poll_votes` (a vote's time could be matched with the vote's `idempotency_keys` row); audit rows
  carry counts and times, never text, a vote or a user.

# B09m — Webhook and worker: what B09d's review left

**Status:** listed from B09d's `security-privacy` review (one pass, 23 Nov 2026, on `19320be..task/B09d`). Not
approved yet. Findings 1 and 2 (criterion 5) and 6 (two comments) were fixed in B09d on the user's go-ahead. The
rest is this task. None of them breaks a B09d criterion as written.
**Depends on:** B09d
**Blocks:** nothing by itself. None of these is reachable from the public webhook: each needs Redis write access or
the app role's credentials.
**Read first:** CLAUDE.md, `docs/tasks/B09d/report.md` (Review), ADR-015 (Webhooks), `app/entrypoints/worker.py`,
`app/modules/topups/webhooks.py`, `migrations/versions/0010_webhook_hardening.py`

## Findings (the reviewer's)

| # | Severity | What | Fix proposed |
|---|---|---|---|
| 3 | Medium | Queue scores never reach `deserialize_job`. A member of `arq:queue` scored `-inf` makes `int(score)` raise `OverflowError` in arq's `start_jobs`, which `_poll_iteration` awaits directly: the worker stops, and stops again after each restart. 100 members scored `0` are skipped by `not score` and never removed: they fill `queue_read_limit` and starve every real job. Both need write access to Redis, which could also just delete the queue. | A `Worker` subclass that removes members whose score isn't finite and positive before `start_jobs`, with a test on a real Redis (as `test_b09d_worker.py` does). |
| 4 | Low | A copy that arrives while copy 3 is still settling reads `copies = 3` with `processed_at` still NULL and runs settle again (taking the user's wallet again). So does every copy of a message whose processing keeps failing, without limit. Settle is idempotent and runs inside a slot, so bids keep their connections. ADR-015 notes it since B09d. | Decide whether to bound it (for example: while a message's processing is in flight in this process, its other copies wait for it or answer 503). |
| 5 | Low | `webhook_messages_forward_only` covers updates only. `drop_app` can INSERT a row for a message that hasn't arrived, already finished (`copies = 3`, `processed_at` or `refused_at` set): the genuine notify is then answered from that row and never processed. Needs the app role's credentials. | Migration 0011: a BEFORE INSERT branch requiring `copies = 1`, `processed_at` and `refused_at` NULL, and `parsed_event_id` NULL or equal to `first_event_id`. A test as `drop_app`. |

## Acceptance criteria (draft, for the plan to confirm)

1. A queue member with a score that isn't finite and positive is removed, and the worker keeps running its jobs
   (finding 3).
2. The app role can't insert a `webhook_messages` row that is already finished (finding 5). 0006–0010 are not
   edited.
3. Finding 4 is decided (bounded, or kept and stated) and ADR-015 says which.

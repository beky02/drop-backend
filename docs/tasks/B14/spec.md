# B14 — `audit.write` refuses some ordinary UUIDs as phone numbers

**Status:** proposed 23 Nov 2026 (the user accepted the order: B13, then this bug, then the clock step-back). **Spec
approved by the user, 23 Nov 2026, with D1 = A. Done 23 Nov 2026** ([report](report.md)): criteria 1, 2, 4 met; 3 met
but for its "no dashes" item, which never matched (the review's L3).
**Depends on:** nothing (the bug is on `main` since B03/B04)
**Blocks:** B09f (its commands write ids to audit rows)
**Read first:** CLAUDE.md (rule 11), `app/modules/audit/service.py` (`write`), `app/shared/redaction.py`
(`MSISDN_RE`, `scrub`), `app/modules/lifecycle/service.py` (`_engine_data`, `_ctx_data`)

## The bug (reproduced 23 Nov 2026 on `main`)
`audit.write` refuses `data` that `scrub` would change, because the row is permanent and hash-chained. `MSISDN_RE`
allows one separator between digits. So a UUID whose groups read `2519-dddd-dddd` contains an Ethiopian mobile
number in the regex's eyes: `0193a2b4-2519-7123-8567-0123456789ab` is refused.

- **How often:** 1 random UUIDv7 in 2,000,000 (measured: 1 hit in 2 M). An id either matches or it doesn't, so for
  that id the failure is **permanent**.
- **Worst case:** the engine writes its own instance id (`engineId`) into every lifecycle audit row. An engine
  whose id matches can't start, close, postpone or cancel any drop until it restarts with a new id. Its drops'
  deadlines pass and they don't close.
- **Also:** an admin, approval, product or user id in `data` (`requestedBy`, `approvalId`, `productId`, ids in
  user events). The action fails with a 500 every time for that id.
- The ids in the `actor_id` and `entity_id` columns aren't checked. Only `data` is.

## Decision for the user: D1 · where to fix it (A is recommended)
- **A:** `audit.write` doesn't count a canonical UUID (exactly what `str(uuid.UUID(x))` gives) as PII. Everything
  else is checked as today. Logs and Sentry keep their redaction: over-redacting an id there is harmless, and a
  string shaped like a UUID from a client can't smuggle a phone number into a log.
- **B:** the shared redaction treats every canonical UUID as not a phone number (logs, Sentry, audit, public
  text). It's simpler, but it changes what every log hides.

## Acceptance criteria
1. `audit.write` accepts any canonical UUID in `data`: a Hypothesis property over UUIDv4 and UUIDv7, the
   constructed one above, and nested in lists and objects.
2. A drop starts and closes with an engine whose id matches the old pattern. Failing test first: it fails today.
3. A phone number in any spelling inside `data` is still refused. This covers the existing tests, plus strings
   that look like a UUID but aren't canonical (uppercase, no dashes, a phone number in its middle groups).
4. Under A, log and Sentry redaction are unchanged: the existing redaction tests pass untouched.

## How this task runs
- Spec first (D1). Then `/task B14`.
- Failing tests first.
- One review: `security-privacy` (rule 11).
- **Time limit: 45 min.**

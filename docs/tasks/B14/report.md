# B14 — `audit.write` refuses some ordinary UUIDs as phone numbers — report

**Date:** 23 Nov 2026 · **Branch:** `task/B14` from `main` e5bb207 · **No contract, migration or dependency
change.** · **Time:** plan approved 20:46, limit 21:31 (45 min). · **No PR:** no remote. Not merged.

**Status: done.** Criteria 1, 2 and 4 are met. Criterion 3 is met except one item my spec got wrong ("no dashes"; review
L3). `make verify` exited 0 at 33dd75b, with all 8 steps green. The review found nothing critical, high or medium.

## In plain words
- `audit.write` refused any audit row whose data held a UUID like `0193a2b4-2519-7123-8567-0123456789ab`: the
  phone-number check read `2519-7123-8567` as an Ethiopian mobile number. That's about 1 random id in 400,000 to
  670,000 (the review's count; I first measured 1 in 2 million), and for that id it was permanent. An engine
  with such an id could not start or close any drop.
- Now a UUID in its standard form is checked as what it is, an id. Every other spelling, and every real phone
  number, is still refused. What's stored and hashed is unchanged, and logs and Sentry are untouched (D1 = A).

## Criteria and evidence
File: `tests/integration/test_b14_audit_uuids.py`.

| # | Criterion | Evidence | Before the fix | Result |
|---|---|---|---|---|
| 1 | Any canonical UUID in `data` is accepted, nested too | `test_accepts_a_uuid_that_reads_like_a_phone_number` (plain, in a list, nested; stored as it came; chain verifies); `test_accepts_any_canonical_uuid` (Hypothesis, 100 examples: UUIDs built to match `MSISDN_RE`, 200 of 200 do, plus random v4 and v7) | `ValueError: audit data must not hold PII` | Met |
| 2 | An engine whose id matches starts and closes a drop | `test_engine_with_such_an_id_starts_and_closes_a_drop` (STARTED, then closed; every audit row of that drop carries that `engineId`; chain verifies) | the start raised the same `ValueError` | Met |
| 3 | A phone number in any spelling is still refused | `test_still_refuses[upper, braces, urn, truncated, sentence, token, list]`; `test_audit.py::test_refuses_pii_in_data` unchanged | (guards, passed before) | Met, except "no dashes": it never matched, before or after (L3) |
| 4 | Log and Sentry redaction unchanged | `app/shared/redaction.py` has no diff; `test_shared_basics.py`, `test_observability.py`, `test_no_pii_in_logs.py` pass untouched | — | Met |

Tests first: bafdc9f, 3 strict xfails failing on the `ValueError` (the 7 guards passed). The fix is 33dd75b.

## Verification
| Run | Result |
|---|---|
| B14 tests before the fix (bafdc9f) | 3 failed on the `ValueError`, 7 guards passed |
| After the fix: B14 and `test_audit.py` | 18 passed |
| `make check` | 1,762 passed |
| Lifecycle, admin lifecycle, audit, redaction and log tests | 253 passed |
| `make verify` at 33dd75b, 20:50–21:09, **on battery**, load ~2–3 | **Exit 0, all 8 steps green.** 3,198 passed, 1 skipped, 15 deselected (`perf`), 11 xfailed; `app/core` 100% |

The second green `make verify` in a row (B13's at f19a72b was the first). Both ran on battery. `make perf` isn't
needed here (D2: no bid, engine, gateway or webhook code changed).

## Review
One `security-privacy` pass on `e5bb207..task/B14` (read-only). It ran the B14 file and the existing redaction and
audit tests, and turned the fix off in memory: the three criterion 1 and 2 tests then failed (Hypothesis shrank
to `00000000-2517-0000-0000-000000000000`) and the 7 guards passed. **No critical, high or medium finding.** It
went through every caller of `audit.write`: no phone number can reach `audit_log` through the exemption today.
`_canonical_uuid` is exact (it checked case, whitespace, other digit scripts, `0x`, `+`, moved dashes, braces,
`urn:`), and a sensitive key still refuses a UUID. Nothing is fixed from it: as you asked for B13, the low findings
are listed and we move on.

| # | Severity | Finding | Status |
|---|---|---|---|
| L1 | Low | The exemption goes by the string's shape, not where it came from. It is safe only because only server-generated ids, or ids read from a row, go into `data`, and that rule isn't written in the code or the README. B09f, which this unblocks, could audit a UUID the client chose (an "unknown order", say), and `00000000-0000-4000-8000-251912345678` would carry a number into the permanent chain. | open: added to B09f's risks |
| L2 | Low | The test strategy misses a number filling the whole last group (`…-251912345678`). That is the most common real case (6 of 6 uuid7 hits in 4 M). The fix covers it (the whole string is replaced): a test gap, not a code gap. | open |
| L3 | Low | **Criterion 3 is not met as written.** It lists "no dashes", but 32 hex characters without dashes never match `MSISDN_RE` (it ignores numbers glued to letters or digits), so the old and new code both accept it. My plan dropped the item without listing the conflict. Also missing: a test that a canonical UUID inside a longer string is still checked (the code refuses it). | open: the wording is mine |
| L4 | Low | The engine test doesn't pin the close's audit row: it would pass if the close wrote none (a refused one would raise). | open |
| I1–I3 | Info | Not every property example hits the bug (81–93 of 100; still fails reliably without the fix). `_uuid7_text` can't be replayed by Hypothesis. **The spec's rate is low**: about 1 in 400,000 (uuid4) to 1 in 670,000 (uuid7), not 1 in 2 million. The engine id is a uuid4, not v7. `audit.write` never checks dict keys (`{"+251912345678": 1}` is accepted): before B14, no caller builds keys from input. | noted |

## Deviations
- My first strategy also placed the number in the third group. There it can't match: it would end inside the
  12-character last group. I corrected it before the red run and checked that 200 of 200 generated UUIDs trigger
  the old refusal.

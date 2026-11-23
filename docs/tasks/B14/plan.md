# B14 — `audit.write` refuses some ordinary UUIDs as phone numbers — plan

Branch `task/B14` from `main` at e5bb207. Spec approved 23 Nov 2026 with D1 = A. **Plan approved 23 Nov 2026,
readings as written.** Time limit 45 min, counted from the approval.

## In short
`audit.write` checks its `data` with every **canonical UUID string** (exactly what `str(uuid.UUID(x))` gives:
lowercase, 8-4-4-4-12) replaced by a stand-in with no digits. Then it checks as today: if `scrub` would change it,
it refuses.

What's stored and hashed is the original `data`, unchanged. Logs, Sentry and `public_text_problem` don't change.
There's no contract, migration or dependency change.

## 1. Readings (say if you want another)
1. **Random UUIDs almost never hit it** (1 in 2 million), so a property over `st.uuids()` alone would pass today.
   The property therefore also draws from a strategy that **builds** UUIDs whose groups read like a phone number:
   `251[79]` starting the second group with all-digit groups after it, and every other placement that
   `MSISDN_RE` can match inside 8-4-4-4-12. It includes random v4 and v7 as well.
2. **Only canonical UUIDs are exempt.** Uppercase, braces, `urn:uuid:` and truncated ones are checked as today, so
   a client string shaped like a UUID can't carry a phone number in.
3. **A sensitive key still refuses.** `{"token": <uuid>}` is refused as today: the stand-in is text, and a
   sensitive key hides text.
4. **Keys aren't touched.** `scrub` never changes keys, only values, so a UUID used as a key was never the problem.
5. `public_text_problem` (pause and cancel reasons, free text) keeps refusing such a UUID. It is a person's text,
   and D1 = A leaves it alone.

## 2. Criteria → tests
New file `tests/integration/test_b14_audit_uuids.py`. Failing tests first, as strict xfails that fail on the
behaviour (`ValueError` from `audit.write`).

| # | Criterion | Test(s) | Fails today because |
|---|---|---|---|
| 1 | `audit.write` accepts any canonical UUID in `data`, nested too | `test_accepts_a_uuid_that_reads_like_a_phone_number` (`0193a2b4-2519-7123-8567-0123456789ab`, also in a list and a nested object); `test_accepts_any_canonical_uuid` (Hypothesis, 100 examples: built ones plus random v4 and v7, written to the real chain, `verify` still holds) | `ValueError: audit data must not hold PII` |
| 2 | An engine whose id matches starts and closes a drop | `test_engine_with_such_an_id_starts_and_closes_a_drop` (`run_action("start", engine_id=U)` → STARTED, then the deadline passes, `close_due(engine_id=U)` → closed; both audit rows carry `engineId` = U) | the start raises `ValueError` |
| 3 | A phone number in any spelling is still refused | `test_still_refuses[…]`: uppercase, braces, `urn:uuid:`, truncated, the number in a sentence next to a UUID, `{"token": <uuid>}`; the existing `tests/integration/test_audit.py::test_refuses_pii_in_data` unchanged | (guards) |
| 4 | Log and Sentry redaction unchanged | the existing redaction tests (`tests/unit/test_shared_basics.py`, `tests/unit/test_observability.py`, `tests/integration/test_no_pii_in_logs.py`) pass untouched; `git diff` shows `app/shared/redaction.py` unchanged | (guards) |

## 3. Files
| File | Change |
|---|---|
| `app/modules/audit/service.py` | `_canonical_uuid`, `_ids_out` (the stand-in), used only by the PII check in `write` |
| `app/modules/audit/README.md` | one line: canonical UUIDs in `data` are ids, not phone numbers |
| `tests/integration/test_b14_audit_uuids.py` | new |
| `docs/tasks/B14/report.md` | at the end |

## 4. Risks
- **A real phone number written as a canonical UUID** would get past the check. That needs a value built to look
  like one, and only server-generated ids (`str(uuid)`) go into `data`: every caller passes ids from rows, not
  from clients. Reading 2 keeps client-shaped variants checked.
- None on the hot path. `write` is called on state changes only, and the extra walk over `data` is microseconds.

## 5. Order of work
1. Failing tests (strict xfail), commit.
2. The fix, remove the marks, commit.
3. `make check`, the audit and lifecycle test files.
4. `security-privacy`, one pass.
5. Report.

`make verify` runs once at the end, about 19 minutes, if it fits the limit. This task touches no bid, engine,
gateway or webhook timing, so `make perf` isn't required (D2).

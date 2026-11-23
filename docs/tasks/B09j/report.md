# B09j — A JSON body the server can't read: one declared answer — report

**Date:** 23 Nov 2026 · **Branch:** `task/B09j` from `main` 2a50f55 · **Contract:** 0.9.1 → 0.10.0 (minor, R19-A)
· **Decisions:** R15–R19 and C1 = A · **Migration:** none · **Dependencies:** none · **Not merged, not pushed**
(no remote, so no PR)

**Status: criteria 1–3 met; criterion 4 met at 1a0c236, not yet shown at the last commit.** The `security-privacy`
review found nothing High or Medium. Its text and test findings are fixed in b052467, and its two code findings (F1,
F4) in 44402f4, as you decided. `make verify` was green at 1a0c236. **At 44402f4 one timing guard failed on battery
power** (`test_bid_http_p95_reported`: p95 215 ms, limit 150 ms) and the other 3,056 tests passed. Run alone, `main`
fails the same guard on battery too (193 ms), so it is the machine, not this change (below). It needs one more
`make verify` on AC power.

## In plain words
- On every user and admin route, a request body the server can't read now gets the 422 of malformed JSON, before the
  session is checked. Before, some got FastAPI's undeclared 400.
- Only UTF-8 without a byte-order mark is read. UTF-16 and UTF-32 (with or without a byte-order mark) were read
  before, and so was UTF-8 with one. So were `NaN`/`Infinity` and a name twice in one object (the last value
  counted). All of these are now refused.
- The payment webhook, good bodies, field errors and idempotency replays are unchanged. Every stored key still
  matches, because the request hash is computed from the validated body.
- Under `app/`: one new module (`app/shared/json_body.py`), `route_class=JsonRoute` on the ten module routers,
  and `build_v1_router`, which now refuses any route that isn't a `JsonRoute`. `app/shared/errors.py` is unchanged.

## Criteria and evidence
Files: **U** `tests/unit/test_json_body.py` (fast) · **J** `tests/contract/test_b09j_bodies.py` (text tests fast,
walk slow) · **H** `tests/contract/test_b09h_statements.py`, `test_b09h_wording.py`

| # | Criterion | Evidence | Red first | Result |
|---|---|---|---|---|
| 1 | Each kind of body gets the decided answer on every JSON route, with and without a session, and the answer is declared | J `test_unreadable_body[18 kinds]`, `test_every_json_content_type_is_read_strictly[8]`: 10 operations × with and without the session they take, each answers 422 problem+json `[{"loc": ["body", n], "msg": "JSON decode error", "type": "json_invalid"}]`. J `test_answer_is_declared`: 422 with a problem body is declared on each. J `test_convention_says_it`, `test_changelog_marks_it_for_the_frontend`, H `test_sentence_corrected[R-11]`. U `test_refused[18 kinds]`, `test_position_counts_characters`, `test_error_carries_no_body[18 kinds]`, `test_syntax_error_keeps_no_token`. H `test_unreadable_body_is_422[4]`, `test_other_json_encodings_are_refused[7]` | J: 14 of 16 kinds failed on 0ccceea (400, or read then 401/field errors). Malformed and not-JSON passed: they were already 422. U: 15 failed (DID NOT RAISE, UnicodeDecodeError, RecursionError, ValueError). Text: both failed on 0.9.1 | **Met** |
| 2 | A new JSON route is covered without being listed | J walks the running app's `/openapi.json`. J `test_walk_matches_the_contract`: the walked operations are exactly the contract's built JSON operations except the webhook. U `test_walk_catches_a_route_without_the_read`: a route added to a fresh app is walked, and if it skips `JsonRoute` its UTF-16 body is read, so the walk fails for it. U `test_v1_router_refuses_a_router_without_the_read`, `test_v1_router_refuses_a_single_route_without_the_read` (a nested router, an override) | the walk-catch test failed on 0ccceea (the `JsonRoute` route read UTF-16 too) | **Met** |
| 3 | Nothing else changes: good bodies, field errors, the webhook, idempotency replays | U `test_reads_what_json_loads_reads` (Hypothesis, 500 examples in verify: any JSON value, ASCII or not, any indent, reads equal to `json.loads(bytes)` and hashes equal). J `test_field_errors_after_the_session[empty, {}, {} labelled UTF-16, text/json, text/plain, no content type]`. `test_payment_webhook.py` (incl. non-UTF-8, deep nesting, lone surrogate bodies), `test_idempotency.py`, `test_admin_drops_api.py`, `test_b09e_replayed_sheet.py`: all unchanged and green. H `test_what_is_checked_before_the_session` unchanged | green before and after, by design | **Met** |
| 4 | Golden CSVs unchanged, `make verify` green | `git diff main -- contracts/golden` empty, `make golden` exit 0 with no change. `make verify` exit 0 at 1a0c236. At 44402f4: one timing guard failed on battery, everything else passed | — | **Met at 1a0c236.** At 44402f4 it needs a rerun on AC power |

## What changed
| Commit | What |
|---|---|
| 2f8ae30 | plan approved, spec status |
| 3fc6af0 | **contract first:** the "Request bodies are exact" convention, 0.10.0, the changelog entry (two **Frontend** items), `api.py` version, the text tests, B09h's R-11 text check |
| 0ccceea | `JsonRoute` on all ten module routers with Starlette's own read, and the startup check. No behaviour change (B09h's body pins still passed) |
| 1a0c236 | the strict read, U and J, B09h's two pins flipped |
| b052467 | the review's text and test findings (below) |
| 44402f4 | the review's F1 and F4, as you decided: `build_v1_router` checks every route (FastAPI's `iter_route_contexts`, nested routers too), and `read_json` raises `json`'s own errors again with an empty `doc`. Answers unchanged |

**The read** (`app/shared/json_body.py`): strict UTF-8 decode, then `json.loads` on the text with
`parse_constant` (refuses `NaN`/`Infinity`) and `object_pairs_hook` (refuses a name twice). Every failure leaves as
`json.JSONDecodeError`, which FastAPI turns into the `json_invalid` validation error before dependencies run. A UTF-8
error's `pos` is its character index; too deep, too many digits, a constant or a name twice are at 0.

## Verification
| Run | Result |
|---|---|
| Trial during planning (the design applied to a throwaway copy) | 2,746 tests: exactly the 7 B09h pins meant to flip failed |
| `make check` before each commit | exit 0 (1,661 passed at 1a0c236) |
| J, H statements, webhook, idempotency and U at 1a0c236 | 160 passed |
| `make verify` at 1a0c236, on AC power, kept awake, nothing else running | **exit 0** in 17 min 54 s. ruff, format, mypy (360 files) clean. **3,020 passed**, 12 xfailed (as at B09h), 1 warning (arq's deprecated `close`). `app/core` coverage 100%. Contract drift OK, import-linter 6 of 6, bandit clean, pip-audit no known vulnerabilities |
| `make golden` after it | no change |
| After the review's fixes (b052467): `make check`, then J, H statements, U, webhook and idempotency | exit 0; 176 passed. The new text checks failed on 1a0c236's wording |
| F1 and F4 (44402f4): U red first, then `make check` | the nested-router test failed (DID NOT RAISE) and 7 kinds kept the body in `doc`; then 43 passed, and `make check` exit 0 (1,684 passed) |
| `make verify` at 44402f4, 10:37–10:56, **on battery** (100% → 95%, Low Power Mode off), kept awake, nothing else running | **exit 2: 1 failed**, 3,056 passed, 12 xfailed. ruff, format, mypy (360 files) clean, `app/core` coverage 100%. The failure: `test_bid_http_p95_reported`, p95 214.952 ms (limit 150). macOS stepped its clock by −0.11 s at 10:56:13. make stopped there, so drift, import-linter, bandit and pip-audit didn't run in this pass (all clean at 1a0c236; b052467 and 44402f4 add no import or dependency) |
| The same test alone, this branch and `main` alternately, on battery | p95 (ms): branch 85.3, main 75.6, branch 101.4, **main 193.2**. p50 26–30 ms on both. `read_json` vs `json.loads` on a bid body: 1.55 µs vs 1.52 µs. So the bid path is no slower, and `main` fails this guard on battery too |

## The review (one `security-privacy` pass, at 1a0c236, alone)
About 17 minutes, 73 tool calls. I read its 4 probe scripts and reran them in my copy before fixing anything: all
reproduced.

| Id | Severity, class | Finding | Outcome |
|---|---|---|---|
| F1 | Low, code | `build_v1_router` checks the router's class only. A plain router nested in a module router, or one route added with `route_class_override=APIRoute`, passes and is read the old way (probe: 200 on UTF-16 and on a name twice). None exists today, and the slow walk catches one in the schema | docstrings in b052467; **every route is checked in 44402f4** (you decided) |
| F2 | Low, code or text | a `charset` parameter is ignored (the body is read as UTF-8), and the contract didn't say so. With two `Content-Type` headers the first counts (older than this task) | text in b052467 and pinned by a test. Refusing them is a follow-up |
| F3 | Low, text | "bytes that aren't UTF-8 (UTF-16 and UTF-32 included)" isn't exact: BOM-less UTF-16 of ASCII JSON is valid UTF-8, refused as a syntax error | fixed in b052467: its own item |
| F4 | Low, code (privacy hardening) | a `JSONDecodeError` raised by `json` itself (a syntax error, a byte-order mark) carries the decoded body in `.doc`, which FastAPI copies into `RequestValidationError.body` and its telemetry data. Nothing renders, logs or exports it today. Older than this task for syntax errors | **fixed in 44402f4** (you decided): `doc` is always empty |
| F5 | Low, tests | no pin for `application/*+json`, case or `charset`, and no UTF-32 without a byte-order mark | fixed in b052467 (F5a is F1's test) |
| I1 | Info, text | "another `+json` type" is really `application/*+json` (`text/json` isn't read), and the sentence applies only to operations with a body | fixed in b052467 |
| I2 | Info | `read_json` is about 1.9× slower on many small objects, and decoding a long valid prefix again uses memory. No app-level body size limit on JSON routes (older; the ingress must set one) | follow-up |
| I3 | Info, other channels | WebSocket client messages (`live/messages.py:84`) still keep the last of two equal names. Admin integers above 2^53 read differently in JavaScript | follow-up |

## Deviations from the plan
- **The convention names the webhook as the exception** ("Except on the payment webhook (see that operation)"). The
  plan's text didn't, but the webhook keeps its 400 for an unreadable body, so the plain sentence would have been
  false for it.
- **Test names:** the changelog check is its own test (`test_changelog_marks_it_for_the_frontend`). The flipped B09h
  pins also check that no order was made. `build_v1_router`'s check has a unit test the plan didn't list.
- **Lone surrogates, field errors, nesting** behave as the plan said: unchanged.

## Follow-ups
- **One `make verify` on AC power** at 44402f4, to show criterion 4 at the last commit.
- **drop-frontend:** 0.10.0 may be synced. Nothing should need a change: `fetch` with `JSON.stringify` sends none of
  the refused bodies.
- **Later, each its own task if you want them:** refuse a non-UTF-8 `charset` and a repeated `Content-Type` (F2); an
  app-level body size limit on JSON routes (I2, a 413 needs a contract change); one reading for WebSocket client
  messages and bounds on admin integers (I3).

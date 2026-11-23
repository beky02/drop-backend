# B09j — A JSON body the server can't read: one declared answer

**Status:** listed from B09h's review (finding R-11). **Spec approved by the user, 23 Nov 2026.** Plan approved with A on R15–R19
and C1, 23 Nov 2026 (`plan.md`).
**Depends on:** B09h (contract 0.9.1 states today's behaviour, and its pins are the starting point)
**Blocks:** nothing. Not the contract sync, not a flag. It should land before drop-frontend relies on the 400.
**Read first:** CLAUDE.md, `contracts/openapi.yaml` (info: "Request bodies are exact"), `app/shared/errors.py`,
`tests/contract/test_b09h_statements.py` (`test_unreadable_body_is_400` and the two tests after it)

## Goal
Every request body the server can't read gets one answer that the contract declares, and only UTF-8 bodies are
read.

## What happens now (probed at 3127b0a, every JSON route, with and without a session)
The ten implemented routes that take a JSON body: `POST /auth/telebirr`, `POST /auth/refresh`, `POST /me/consent`,
`PATCH /me/preferences`, `PUT /me/limits`, `POST /me/break`, `POST /drops/{dropId}/bids`, `POST /wallet/topups`,
`POST /admin/drops`, `POST /admin/drops/{dropId}/{action}`.

| Body, sent as `application/json` | Answer | Declared |
|---|---|---|
| Malformed or not JSON (`{"a": `, `hello`) | 422 `VALIDATION`, before the session | yes |
| Bytes that aren't UTF-8, UTF-16 or UTF-32 (`\xff`, Latin-1 text) | **400 `VALIDATION`**, before the session | **no** |
| Nesting deeper than the parser allows (9,000 levels parse here, 20,000 don't) | **400**, before the session | **no** |
| An integer of more than 4,300 digits (Python's limit) | **400**, before the session | **no** |
| UTF-16 or UTF-32 JSON, or UTF-8 with a byte-order mark | **read: 201** on a top-up | allowed by 0.9.1's text |
| Empty | after the session (401 without one), then 422 | yes |
| Non-UTF-8 bytes with another content type | 422 | yes |

- The 400 is FastAPI 0.165.0's own: `fastapi.routing.get_request_handler` turns any exception while reading the
  body, other than a JSON syntax error, into `HTTPException(400, "There was an error parsing the body")`.
  `app/shared/errors.py::_handle_http` renders it as a problem with code `VALIDATION`.
- The extra encodings are read because Starlette's `Request.json()` passes the bytes to `json.loads`, which
  detects UTF-16 and UTF-32 and skips a byte-order mark.
- Every one of the ten routes already declares 422. None declares 400.
- **Not affected:** the payment webhook reads its own body. Anything it can't read is unverified, 400, as declared.

## Why it matters
- The contract's convention ("refused with 422") and the operations' declared answers don't cover the 400. A
  generated client may treat it as an unknown error.
- Reading UTF-16 and UTF-32 means a proxy or firewall that inspects UTF-8 and this server can read one request
  differently. B09 gave telebirr's messages one reading only (review X7). Users' requests have none.

## Decisions for the user (asked in the plan, before code)

### R15: the unreadable body
- **A (recommended): 422 `VALIDATION`, like malformed JSON.** Same problem shape, with
  `errors[].type` `json_invalid` and `loc` `["body"]`. Nothing new to declare, since every route has 422. It is a
  small change in the problem handlers. The 0.9.1 sentence and pins become one rule.
- **B: declare 400 on the ten operations.** Contract only, no behaviour change. Clients then handle two answers for
  one kind of mistake.

### R16: other encodings
- **A (recommended): refuse them, 422.** Only UTF-8 without a byte-order mark is read (RFC 8259 §8.1), and each
  request has one reading. It takes a stricter JSON read on every route. The plan says where, and keeps the
  request hash and idempotency unchanged.
- **B: keep reading them**, as 0.9.1 says now.

## Scope
- The body reading of every route that takes JSON, as R15 and R16 decide. The webhook stays as it is.
- Contract first: the info convention, the ten operations if R15 = B, the changelog (patch or minor: the plan says
  which and why), drop-frontend's note.
- Tests: B09h's pins flip to the decided answers. A test walks every operation with a JSON body (from the generated
  schema, so a new route is covered by itself) and checks each kind of body in the table, with and without a session.

## Acceptance criteria
1. Each kind of body in the table gets the answer R15 and R16 decide, on every route that takes JSON, and that
   answer is declared for the operation.
2. A new route with a JSON body is covered by the test without being listed by hand.
3. Nothing else changes: good bodies, field errors (422 after the session), the webhook and idempotency replays.
4. The golden CSVs are unchanged. `make verify` is green.

## How this task runs
- **Decisions first:** R15 and R16 are asked in the plan, before any code that depends on them.
- **Failing test first.** It must fail on the behaviour, not on a missing name.
- It changes how every request is read: one `security-privacy` review of the diff, run when nothing else is running.
  What it finds is fixed here if it is text or tests. Anything else comes back to the user.
- Small commits that each pass.

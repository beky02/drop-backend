# B09j — A JSON body the server can't read: one declared answer — plan

**Status: approved with A on R15–R19 and C1 (the user, 23 Nov 2026).** What is marked B doesn't apply.
**Written:** 23 Nov 2026, against `main` 2a50f55 (contract 0.9.1) · **Branch:** `task/B09j`
**Migration:** none · **Dependencies:** none (stdlib `json`) · **Golden CSVs and WS schema:** unchanged

"Probe" means I ran it on 2a50f55 in a throwaway worktree with Testcontainers, on all ten JSON routes, with and
without a session. "Trial" means I applied the design in §2 (with A on R15–R18) to that copy and ran it. "Read"
means I only read the code.

## In short
- The spec's table reproduces exactly (probe). Its "read: 201" row is wider than it says: **UTF-16 without a
  byte-order mark is read too**, little- and big-endian (probe: 201 on a top-up).
- Two more ways one body can be read two ways, which the spec doesn't list: **a name twice in one object** (the last
  one wins: `{"amountSantim": 1, "amountSantim": 5000}` made a 5,000 top-up) and **`NaN` / `Infinity`**, which aren't
  JSON but are parsed, then refused after the session. The second makes a 0.9.1 sentence false. R17, R18.
- **The spec contradicts itself on `loc`** (C1): "like malformed JSON" and `loc ["body"]`, but malformed JSON answers
  `["body", 6]`.
- The spec's last row is incomplete: a body sent with another content type, or none, isn't read as JSON at all. It
  is 401 without a session and 422 (`model_attributes_type`) with one (probe). The trial doesn't change that, and the
  new text says it.
- One stricter JSON read, set on each module's router, does all of R15 and R16 (trial: every unreadable kind is 422
  before the session on all ten routes). It needs **no change in the problem handlers**, unlike the spec's
  sentence under R15-A.
- The request hash is computed from the validated body, never from the bytes, so stored keys still match.

---

## 1. Decisions

### R15. The unreadable body (from the spec)
- **A (recommended): 422 `VALIDATION`, like malformed JSON.** Nothing new to declare: all ten operations declare
  422. With R16-A it falls out of the same read (§2). With R16-B the read stays as lenient as now but turns
  every failure into the same 422.
- **B: declare 400 on the ten operations.** Contract only. Clients handle two answers for one mistake.

### R16. Other encodings (from the spec)
- **A (recommended): refuse them, 422.** Only UTF-8 without a byte-order mark is read (RFC 8259 §8.1). This also
  covers BOM-less UTF-16, which the spec's table misses.
- **B: keep reading them.** The 0.9.1 sentence then has to name BOM-less UTF-16 too.

### R17. A name twice in one object (new)
Today the last value wins, silently. A proxy or firewall that keeps the first reads another request. B09 refused
this for telebirr's messages (review X7: "strict UTF-8, no duplicate keys"). JavaScript's `JSON.stringify` can't
produce one, so the mini-app never sends one.
- **A (recommended): refuse it in the same read, 422 `json_invalid` before the session.** One hook, at any depth.
- **B: keep it, and say in the contract that the last value counts.**

### R18. `NaN`, `Infinity`, `-Infinity` (new)
Python's parser accepts them. No request field takes a float, so each is refused later as a wrong type, but after
the session: without a token the answer is 401 (probe). So 0.9.1's "a body that isn't JSON is 422, before the
session" is false for them.
- **A (recommended): refuse them in the same read**, like any other text that isn't JSON. One hook.
- **B: keep them, and correct the sentence.**

### R19. The version (the spec asks the plan to say which)
- **A (recommended): 0.10.0, minor.** With R16-A the server refuses bodies that 0.9.1 says it reads, and a status
  changes from 400 to 422. The README's rule calls that breaking. Nothing in drop-frontend should need a change,
  and the entry says so.
- **B: 0.9.2, patch.** Arguable: 0.9.1 already told clients to send UTF-8 without a byte-order mark and to treat a
  400 as a client bug, so a client that followed it sees no change.

Either way `app/entrypoints/api.py:206` changes (`test_app_version_matches_contract`). The module docstrings that
say "contract 0.9.1" stay: their schemas don't change.

### C1. A conflict inside the spec: `loc`
R15-A says "like malformed JSON. Same problem shape, with `errors[].type` `json_invalid` and `loc` `["body"]`".
Malformed JSON answers `"errors": [{"loc": ["body", 6], "msg": "JSON decode error", "type": "json_invalid"}]`
(probe), and `"hello"` answers `["body", 0]`.
- **A (recommended): exactly malformed JSON's shape, `["body", n]`.** n is the character where reading stopped, or 0
  when the parser gives no place (too deep, too long an integer, `NaN`, a name twice). Malformed JSON is unchanged,
  and every unreadable body has one shape. The contract promises only `json_invalid` with a `loc` that starts with
  `body`.
- **B: `["body"]` for the new kinds**, as the spec's text says. Two shapes of one error, and it needs a second path
  (a marker exception through FastAPI's 400, then a branch in `_handle_http`).

---

## 2. Where the stricter read goes

New `app/shared/json_body.py` (about 50 lines):
- `read_json(raw: bytes) -> Any`: decode as strict UTF-8, then `json.loads` on the **text**, with
  `parse_constant` refusing `NaN`/`Infinity` (R18) and `object_pairs_hook` refusing a name twice (R17). Every
  failure leaves as `json.JSONDecodeError`: a syntax error or a byte-order mark as `json` raises it, the rest
  converted (a UTF-8 error at its character index, `RecursionError` and the 4300-digit `ValueError` at 0).
- `JsonRequest(Request)`: `json()` calls `read_json`.
- `JsonRoute(APIRoute)`: `get_route_handler()` hands FastAPI's handler a `JsonRequest`. FastAPI documents this way
  of changing how a body is read.
- Each of the ten module routers gets `APIRouter(..., route_class=JsonRoute)`. FastAPI 0.165 builds each included
  route from its own `get_route_handler()` (read), so this reaches every route (trial). `build_v1_router` refuses a
  router without it at startup, so a new module can't forget it silently.

FastAPI already turns a `JSONDecodeError` from `request.json()` into the `json_invalid` validation error, before
dependencies run. So the session is still checked after, and **`app/shared/errors.py` doesn't change**. Its 400
path stays for what else can fail while reading (a client that left mid-body).

Why not a middleware: it would read every body twice, need to exempt the webhook, and copy FastAPI's
content-type rules. Checking only that the bytes are UTF-8 isn't enough either: `json.loads(bytes)` picks UTF-16
when byte 0 or 1 is NUL, which valid UTF-8 may contain. The parse itself has to get text.

**What doesn't change**
- **The webhook.** It has no body parameter, so FastAPI never calls `json()` for it. It reads `request.stream()`
  itself, as before.
- **The request hash and idempotency.** Every router hashes `body.model_dump(...)`, the validated model, never the
  bytes. For UTF-8 without a byte-order mark, `json.loads(text)` and `json.loads(bytes)` give equal values, so every
  stored hash still matches. A property test checks the equality. A key stored for a UTF-16 request under 0.9.1
  answers 422 if replayed in UTF-16, before the session, and replays as stored when the same request comes in UTF-8.
- **Field errors** stay 422 after the session. **Escaped lone surrogates** (`"\ud800"`) are JSON and are read, then
  refused by Pydantic as `string_unicode` after the session (probe, four routes). No change.
- **Nesting** stays "as deep as the parser allows" (about 9,000 levels parse here, 20,000 don't). A fixed limit
  would need a second scanner in front of `json`, and a second reading is what this task removes.

---

## 3. Criteria → tests

Files: **U** `tests/unit/test_json_body.py` (new, fast) · **J** `tests/contract/test_b09j_bodies.py` (new, slow) ·
**H** `tests/contract/test_b09h_statements.py` and `test_b09h_wording.py` (changed)

| # | Criterion | Tests (red first) | Pins (green before and after) |
|---|---|---|---|
| 1 | Each kind in the table gets the decided answer on every JSON route, with and without a session | J `test_unreadable_body[kind]`: each of the 10 operations, both ways, answers 422 problem+json, `errors == [{"loc": ["body", n], "msg": "JSON decode error", "type": "json_invalid"}]`. Kinds: not UTF-8, Latin-1, UTF-16 and UTF-32 with a BOM, UTF-16 LE and BE without, UTF-8 with a BOM, too deep, 5,000 digits, `NaN`, `Infinity`, `-Infinity`, a name twice (top level and nested). **Fails today** on 400 and on the 201/401 of the read ones | J `test_unreadable_body[malformed, not JSON]` (422 today) |
| 1 | …and that answer is declared for the operation | J `test_answer_is_declared` (fast): 422 is declared on each walked operation. J `test_convention_says_it` (fast): the info text has the new sentence and neither "400" nor "is read as well", and the 0.10.0 entry marks both items **Frontend**. H `test_sentence_corrected[R-11]` follows the new text. **The text tests fail today** | — |
| 1 | The read itself | U `test_refused[kind]` (same kinds, and where n points), `test_position_counts_characters` (non-ASCII before the bad byte) | — |
| 1 | B09h's pins flip | H `test_unreadable_body_is_400` → `test_unreadable_body_is_422`, `test_other_json_encodings_are_read` → `…_are_refused` (with BOM-less UTF-16) | H `test_what_is_checked_before_the_session` (2,000 levels stays 401) |
| 2 | A new JSON route is covered without being listed | J walks `app.openapi()` (the generated schema), not a list. J `test_walk_matches_the_contract`: the walked operations are exactly the contract's implemented JSON operations (10 today). U `test_walk_catches_a_route_without_the_read`: a route added to a fresh app is walked, and its UTF-16 body is read, so the walk's check would fail for it | — |
| 3 | Good bodies unchanged | U `test_reads_what_json_loads_reads` (Hypothesis: any JSON value without `NaN`, dumped as UTF-8, reads equal to `json.loads(bytes)`, so the hash is unchanged) | every existing API test (trial: see below) |
| 3 | Field errors 422 after the session | J `test_field_errors_after_the_session`: `{}` is 401 without a session (422 on `/auth/*`) and 422 field errors with one | H `test_what_is_checked_before_the_session[empty]` |
| 3 | Webhook unchanged | — | `test_payment_webhook.py::test_forged_notify_stored_no_credit_400` (non-UTF-8, deep nesting, lone surrogate, huge number), the rest of that file |
| 3 | Idempotency replays unchanged | — | `test_idempotency.py::test_replay_returns_stored_response`, `test_consent_replay`, `test_admin_drops_api.py::test_create_same_key_replays`, `test_b09e_replayed_sheet.py` |
| 4 | Golden unchanged, `make verify` green | — | `tests/golden/test_golden_files_fresh.py`, `make golden`, `git diff --exit-code main -- contracts/golden`, the full gate in the report |

Trial (A on R15–R18, before the new tests existed): unit, contract, integration and e2e, 2,746 tests in 11 minutes.
**Exactly 7 failed, all B09h's pins that flip** (`test_unreadable_body_is_400` ×4,
`test_other_json_encodings_are_read` ×3). Nothing else changed. Concurrency tests were not run.

---

## 4. Contract changes (first, in their own commit)

**The convention** (info, "Request bodies are exact"), from its fourth sentence, as it will read with A on all:
> A body is read as JSON when it is sent as `application/json` (or another `+json` type), and must then be UTF-8
> without a byte-order mark (RFC 8259). One that isn't empty and can't be read as such JSON is answered 422
> `VALIDATION` before the session is checked, with an error of type `json_invalid` whose `loc` starts with `body`:
> a syntax error, bytes that aren't UTF-8 (UTF-16 and UTF-32 included), a byte-order mark, `NaN` or `Infinity`, a
> name twice in one object, nesting deeper than the parser allows, an integer of more than 4300 digits. An empty
> body, or one with another content type or none, is refused with 422 after the session is checked.

The 400 and "is read as well" sentences go. No operation, schema or status declaration changes: 422 is declared on
all ten. With R15-B, a 400 response is added to the ten operations instead.

**Changelog** 0.10.0 (R19-A), one entry:
- **Breaking:** a body in UTF-16 or UTF-32, with a byte-order mark, with `NaN`/`Infinity` or with a name twice is
  refused, 422, before the session. **Frontend:** nothing to change: `fetch` with `JSON.stringify` sends none of these.
- **Changed:** what was 400 `VALIDATION` is now 422 `VALIDATION`, `json_invalid`. **Frontend:** treat it like any 422
  from a malformed body: a bug in the client.
- Sync: this version may be synced. Coming from 0.5.0, read 0.6.0 to 0.10.0, newer wins.

---

## 5. Files

| Change | Files |
|---|---|
| Contract | `contracts/openapi.yaml` (info text, version), `contracts/CHANGELOG.md` |
| New | `app/shared/json_body.py`, `tests/unit/test_json_body.py`, `tests/contract/test_b09j_bodies.py` |
| Changed under `app/` | the ten `app/modules/*/router.py` (`route_class=JsonRoute`, one import each), `app/entrypoints/api.py` (version, the startup check) |
| Changed tests | `tests/contract/test_b09h_statements.py` (two pins flip), `tests/contract/test_b09h_wording.py` (R-11's text) |
| Docs | this plan, `report.md`, the spec's status |
| Not changed | `app/shared/errors.py`, migrations, golden CSVs, WS schema, `tools/`, the webhook |

## 6. Risks
- **FastAPI internals.** `JsonRoute` relies on FastAPI calling `request.json()` on the request its handler gets.
  That is documented, but 0.165's include model is new. J's walk fails if an upgrade breaks it, and the
  startup check catches a router without the class.
- **A body the old read accepted is refused** (R16–R18). Only non-conforming clients send one. The changelog says so.
- **The position n** for a UTF-8 error is computed from the valid prefix. It is a number, never body content, and
  `_handle_validation` still never echoes `input`.
- **Commits:** contract first; then U and J red; then `json_body.py` with the routers; then the B09h pins; then the
  report. Each passes `make check`.

## 7. How it is verified
- `make check` after each commit, `make verify` at the end (about 16 minutes: I'll check battery, sleep and disk
  first, and run nothing else meanwhile).
- One `security-privacy` review of the diff, run alone after `make verify`. What it finds in text or tests I fix
  here. Anything else comes back to you.

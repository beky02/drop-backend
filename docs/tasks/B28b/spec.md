# B28b — A request-body cap where no ingress stands (Render staging)

**Status:** proposed 4 Dec 2026, from B28a's reviews (contract-keeper MINOR 3, security-privacy's re-review: "MAJOR
for the staging deployment; it dates from B28 and doesn't block B28a; its own task, before the next demo"). Not
approved yet.
Done: merged into main `a8c4471` (5 Dec 2026). The API caps request bodies itself wherever it runs. `BodyCap`
(`app/entrypoints/api.py`, inside the guards, before routing) answers 413 `VALIDATION` over 16 KiB, or over 128 KiB
on the admin paths (the owner's word of 5 Dec 2026; nginx's admin template too). It refuses by `Content-Length` at
once, or as soon as a body without one passes the cap, before any token, consent or Idempotency-Key check, and then
closes the connection. The webhook keeps its 8 KiB rule (POST only). The settings `PUBLIC_MAX_BODY_BYTES` /
`ADMIN_MAX_BODY_BYTES` must be exactly the contract's numbers outside dev and test. Contract 0.13.42 (descriptions
only), render-staging.md corrected, no migration. `make gate` and `make perf AB=main` are owed (BACKLOG §3).
**Depends on:** B28 (merged `40fe5cd`), B28a (the public admin service).
**Read first:** CLAUDE.md, `app/shared/json_body.py` (`JsonRoute`, `JsonRequest.json()`), `app/entrypoints/api.py`
(the middleware order, `ResponseHeadersMiddleware`, the webhook's `webhook_max_body_bytes`),
`infra/deploy/nginx/templates/` (`client_max_body_size`: 16k public, 8k webhook, 64k admin),
`contracts/openapi.yaml` (the ingress paragraph's 413 `VALIDATION`), `docs/runbooks/render-staging.md` ("What is
different from production"), B28a's report §4 and §6 item 4.

## Why
In production nginx refuses a body over 16 KiB (8 KiB on the webhook, 64 KiB on the admin ingress) before it reaches
the API. Render has no such ingress, and nothing in the app caps a body but the webhook's 8 KiB: `JsonRequest.json()`
reads the whole body (`await self.body()`) and parses it with a Python-level hook, and FastAPI does that before any
dependency, so before the session or admin token check. One unauthenticated POST to any JSON route (the OTP request
on the mini-app's API; any admin route on `drop-staging-admin`, whose body is read before its only guard) can stall
or exhaust a 512 MB free instance. Cloudflare's standard plans pass bodies up to about 100 MB. A 2 MiB body without a
token is read and answered 422 today (B28a's contract-keeper probe). The contract promises 413 `VALIDATION` over
16 KiB, which staging doesn't deliver.

## Scope
1. **A cap in the app**, per surface, at the contract's numbers: 16 KiB on the public surface, 64 KiB on the admin
   surface; the webhook keeps its own 8 KiB. Refuse at once when `Content-Length` is over the cap; otherwise count
   bytes while reading the stream and stop at the cap (chunked bodies too). Answer 413 `VALIDATION`
   (problem+json, `no-store`), before any dependency runs. Settings for the caps, with staging and production
   bounds; production keeps nginx in front (the app's cap is the second line there).
2. **Where:** in `JsonRequest` (every route is a `JsonRoute`, B09j) or one ASGI middleware ahead of routing; the plan
   picks and says why. Multipart or non-JSON routes, if any, are listed.
3. **Contract:** the ingress paragraph says the API answers the same 413 itself where no ingress stands (a patch,
   descriptions only, if the plan finds the shape identical; otherwise say what differs, e.g. `X-Request-ID`).
4. **Runbook:** "What is different from production" says the app caps bodies (B28a wrote "no request-body limit").

## Not in scope
The rest of nginx's public rules (the encoded-path 400, the per-address socket cap: BACKLOG's ingress-paragraph row),
upload routes (B23f), Cloudflare settings.

## Acceptance criteria
1. A body over the cap answers 413 `VALIDATION` on the public and the admin surface, by `Content-Length` and by a
   chunked stream, with no token and with a valid one, without reading past the cap; at the cap it is accepted.
2. The webhook's 8 KiB rule is unchanged (its tests green).
3. The contract and the app agree (drift, the contract tests); the runbook row is corrected.

## Gates
`make check`, the task's tests, `make gate`. **Perf: `make perf AB=main` required** (`app/shared/json_body.py` or
`app/entrypoints/api.py` are perf paths: every bid reads its body through them). Review: security-privacy,
contract-keeper.

**Size:** S–M (~1–1.5 h + perf). **Owner decisions:** none expected (the contract's numbers; staging only gains a
refusal production already has). Priority: before the next demo with anyone outside the team.

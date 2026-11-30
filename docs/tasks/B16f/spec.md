# B16f — The AfroMessage delivery callback

**Status:** listed from B16b's close (30 Nov 2026; B16b's part 2, split at its scope by the project-lead). Not
approved yet.
**Depends on:** B16b (merged `<merge>`: `AfroMessageSms.delivery_status`), B22e (merged `ee72fc5`)
**Waits on:** something that reads delivery state: B12a's SMS delivery metrics, or support's "did my code arrive?"
(V14). Not to pick before one is scheduled.
**Read first:** `docs/tasks/B16b/plan.md` (§1 AfroMessage's API, D2, D5, §10) and `report.md`;
`app/adapters/sms/afromessage.py` (`delivery_status`, `STATUS_PER_MINUTE`, `STATUS_BLOCK_S`);
`app/adapters/sms/budget.py` (a global window on `RateLimiter`); `app/adapters/sms/README.md`; ADR-018 "As built"
(B16b); `app/modules/notifications/repo.py` (`provider_ref`, migration 0011); `app/shared/ratelimit.py`, ADR-011;
`infra/deploy/nginx/templates/drop-public.conf.template` and `tests/ingress/test_ingress.py` (the public
allowlist); `docs/sms-providers.md`

## Goal
DROP knows whether an SMS reached the phone. AfroMessage's delivery callback is taken as a hint only, each status is
confirmed by a status lookup, and the confirmed result is kept where support and the metrics can read it. Nothing
unsigned is trusted.

## Scope
1. **The send asks for a callback.** `send_sms` adds `callback` (a URL on DROP's public host) to `POST /api/send`.
   The URL carries nothing personal; how it resists forgery (an unguessable per-deployment or per-message token in
   the path, or nothing, since the lookup decides anyway) is D1.
2. **The route.** A new public `GET` (AfroMessage calls a GET, once, unsigned: its docs' word, B16b plan §1):
   - in `contracts/openapi.yaml` first (a minor bump: a new operation; nothing for the mini-app to call);
   - in the ingress's public allowlist with its `tests/ingress` test, its access log without the query string;
   - under its own rate limit (`app/shared/ratelimit.py`).
   It answers fast and the same whatever it is sent (no oracle on message ids) and never logs the query (the
   provider may echo the number or the text).
3. **Hint → truth.** A callback only marks a message for a lookup; `AfroMessageSms.delivery_status` decides. The
   lookup's 25 a minute and its 2-minute back-off after a 429 become shared by every process that looks up (on
   Redis through `RateLimiter`, as the budget; Redis down → each process alone, ADR-011). Today they are per
   process (B16b security-privacy NIT 5): N processes would pass AfroMessage's 30 a minute and be blocked.
4. **Delivery state.** Notices keep their message id in `notifications.provider_ref` (0011); a login code's id is
   kept nowhere (assumed: `git grep provider_ref` finds only `notifications`). Where the status, its time and its
   parts live is D2: columns beside `provider_ref`, or a table of sends keyed by provider ref with a purge — a new
   migration (the next free number at the plan), never the number, the code or the text.
5. **A missed callback** (it is tried once): a bounded sweep of messages still pending after N minutes, within the
   shared limit, or left unknown (D3).
6. **Docs:** ADR-018 "As built", the adapter README, TDD §2.4, `infra/README.md` (the route, its alert hooks).

## Open decisions (for the plan gate)
- D1: the callback URL's secret, if any.
- D2: where delivery state lives, and whether a login code's delivery is kept at all (privacy: it ties a number's
  send to a time; `otp_sends` already does, the plan checks).
- D3: a sweep for missed callbacks, or none.

## Criteria (draft; the plan makes them exact)
- A send carries `callback`, with nothing personal in it (a unit test on the body, `httpx.MockTransport`).
- The route is in the contract (drift clean), the ingress allows it (`tests/ingress`), it is rate limited, and it
  answers the same for a known id, an unknown id and garbage (tests).
- A callback alone changes no state support or a metric reads until a status lookup confirms it; where the
  callback and the lookup disagree, the lookup's status is kept (tests).
- Two processes together make at most 25 lookups a minute and none for 2 minutes after a 429 (a test with two
  adapters on one Redis; the fallback without Redis is per process).
- No number, code, token or callback query in a log line, an exception or a stored row (security-privacy).
- A migration, if any, is new and reversible, and append-only tables stay insert-only.

## Gates
`make gate` (B13b). `make perf AB=main` if the route is wired through `app/entrypoints/api.py` or its middlewares
(the HTTP stack, B13), which a new router is. Reviewers: security-privacy (an unsigned public route; personal data
in the provider's callback), contract-keeper (the new operation), concurrency-clock if delivery state is written
next to the worker's lease on `notifications`.

## Out of scope
The delivery share as a metric and alert (B12a, reading this state); `cost` (stays unread: rule 1). (The worker's
retry of a maybe-sent notice: settled by B16b's review, it FAILs it as `MAYBE_SENT`.)

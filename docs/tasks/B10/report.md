# B10 — Awards, claims call desk, notifications, share — report

**Date:** 24 Nov 2026 · **Branch:** `task/B10` from `main` 4b401f6 · **Contract** 0.10.2 → **0.11.0** ·
**Migration** 0011 · **Golden CSVs:** unchanged · **No new dependency** · **No PR:** the repository has no remote.

**Status:** _filled in after `make verify` and the reviews._

## In plain words
- **Winners claim by phone call.** The winner confirms their details (the name is locked to the telebirr KYC
  name; only the contact phone can be changed), the call desk calls, and logs each call. Two unanswered calls at
  least 2 hours apart (or a wrong number) make the claim "unreachable": the winner gets an SMS and sees G7 with
  "call me again". The desk agrees a slot, sends the prize out and marks it delivered with a photo and an ID
  check. Then the award and the drop are FULFILLED.
- **Only the winner** gets an answer from the award routes; everyone else gets the same 403, also for drops
  with no award.
- **14 days:** at the deadline an award nobody claimed, or a winner nobody could reach, is FORFEITED by a job.
  A winner who confirmed and is waiting for our call is not punished for our delay: the queue shows it as
  overdue and Ops decides.
- **Contact phones** are visible only to Ops and Support (and to the winner, who typed them), never logged or
  audited, unreadable by the reporting role, and deleted 90 days after the claim ended.
- **Shipping a real prize needs `PRIZE_FULFILLMENT_ENABLED`** (plan D16): with the flag OFF, everything up to
  an agreed slot works, but "out for delivery" and "delivered" answer 409 `FLAG_OFF`.
- **Notifications** are rows in the database, sent by the worker: reminders 15 minutes (push + SMS by the
  user's switches) and 1 minute (push) before the start, results, refund notices with the exact amount, the
  "couldn't reach you" SMS, and new-drop alerts (marketing: never 23:00–07:00 Addis, at most 3 a week). The
  worker reads drop events from the outbox table, so nothing is lost while Redis is down.
- **Not yet live:** there is no real SMS gateway (its API is unknown: new question Q10, a launch blocker) and
  no push channel (telebirr Q6). In production nothing is sent until those are answered. The share link stays
  as B05 built it (Q8 unanswered). Outbid push is deferred (plan D9).

## What changed
| Area | Files |
|---|---|
| Contract | `contracts/openapi.yaml` 0.11.0 (award routes, call desk routes, `Claim` / `AdminClaimRow` exact, `contactPhone` nullable, `overdue`, D16 `FLAG_OFF`), `contracts/CHANGELOG.md` |
| Core (pure, 100 %) | `app/core/claims.py` (state machine, 2 h rule, deadline, purge timing), `app/core/notices.py` (reminder windows, channels, quiet hours, cap, am/en copy) |
| Migration | `0011_claims_notifications.py`: `prize_claims` (nullable phone, `round_started_at`, `finished_at`, `contact_purged_at`, CHECKs, `prize_claims_guard`), `awards` status CHECK + `awards_guard`, attempts index + note length, `notifications` / `notice_fanouts` / `notification_cursor` (+ guards), outbox `drops` index, grants (no DELETE on claims; readonly can't read the phone or the place) |
| Claims | `app/modules/claims/` (repo, service, schemas, router, interface, README) and `app/modules/admin/claims_router.py` |
| Notifications | `app/modules/notifications/` (repo, service, interface, README) |
| Other modules | awards (lock, get, status), drops (lock awarded, end status, notice info, starting soon), users (claim identity, notification contacts, alert audience), registrations (`registrant_ids`), wallet (`drop_refunds`, read only), outbox (`drops_events_after`), invariants (`claim_status_mismatch`, `award_unclaimed_past_deadline`) |
| Ports, adapters | `SmsPort` (+`locale`, `aclose`), `PushPort` (+`available`, `aclose`), `SmsUnavailable`, `PushUnavailable`; `adapters/sms/{sink,gateway}.py`, `adapters/push/` |
| Entrypoints, config | worker: `notifications_tick` (5 s), `forfeit_expired_claims` (1 min), `purge_claim_contacts` (daily 04:10 Addis); API: both routers; settings `SMS_SINK_URL`, `PUSH_MODE`, `NOTIFY_*`, `RATE_LIMIT_CLAIMS_*`; production refuses `PUSH_MODE=mock` |
| Tools, docs | `tools/sms_sink.py` (purpose, `/push`), TDD §2.4, §4.1, §7.1, §7.3, §8.2, §11.4, `docs/telebirr.md` Q10, `.env.example`, READMEs |

## Criteria and evidence
_filled in after `make verify`._

## Verification
_filled in after `make verify`._

## Reviews
_filled in after the reviews._

## Deviations from the plan
_filled in at the end._

## Follow-ups
_filled in at the end._

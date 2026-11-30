# B16b — The AfroMessage SMS adapter

**Status:** proposed 25 Nov 2026 by the V2 joint plan (`docs/v2-joint-plan.md`), whose owner decisions (§3) it follows. Approved at its plan gate.
**Depends on:** B16
**Waits outside the repo:** the owner's AfroMessage account (created 30 Nov 2026), its token and approved sender
name (BACKLOG §2): the real sends wait for them, not the build
**Blocks:** a staging or hosted phone demo (`otp_login_served`: outside dev and test the phone login is served
only with a real SMS provider; B16 security-privacy MAJOR 2)
**Read first:** `docs/sms-providers.md`, `docs/v2-joint-plan.md` §5 (B16b), `app/adapters/sms/README.md`, `app/shared/ports.py`

## Goal
Real login codes and notices go out through AfroMessage (the owner's choice, 25 Nov 2026), behind `SmsPort`, so
the provider can be swapped later.

## Scope
- An adapter that sends with POST only (no codes in URL logs), a Bearer token from the secrets manager, fixed
  error messages; a delivery callback treated as a hint and confirmed by a status lookup (callbacks look
  unsigned), within the status rate limit. *Plan:* the status lookup is built here; the callback route is
  B16f's (a new route, so a contract change, and delivery state to keep).
- Retries (settled by B16, plan §3.3, ADR-018 "As built" 2; reworded at this plan): the plain code goes only from
  the request to `SmsPort`; a failed code SMS is retried by the user (resend), the adapter may retry inside
  `send_sms` (B16b's plan: it doesn't); notices may still use the worker. The dev sink stays for dev and tests.
- `SmsUnavailable.maybe_sent` set on a timeout or an unclear 2xx, unset on a refusal; a global hourly SMS budget
  before a paid provider sends (ADR-018 "As built" 3).
- Templates ≤ 70 characters in Amharic (UCS-2); the OTP SMS ends with `@<webHost> #<code>` (WebOTP).
- No number, code or token in any log line.

## Gates
`make gate` (B13b; reworded at the plan: the owner's word of 27 Nov 2026 is `make check` and the changed tests
for now, the gate owed); security-privacy review. Criteria: `plan.md` §2.

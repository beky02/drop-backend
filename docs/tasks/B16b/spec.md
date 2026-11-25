# B16b — The AfroMessage SMS adapter

**Status:** proposed 25 Nov 2026 by the V2 joint plan (`docs/v2-joint-plan.md`), whose owner decisions (§3) it follows. Approved at its plan gate.
**Depends on:** B16
**Waits outside the repo:** the owner's AfroMessage account and registered sender ID (BACKLOG §2)
**Read first:** `docs/sms-providers.md`, `docs/v2-joint-plan.md` §5 (B16b), `app/adapters/sms/README.md`, `app/shared/ports.py`

## Goal
Real login codes and notices go out through AfroMessage (the owner's choice, 25 Nov 2026), behind `SmsPort`, so
the provider can be swapped later.

## Scope
- An adapter that sends with POST only (no codes in URL logs), a Bearer token from the secrets manager, fixed
  error messages; a delivery callback treated as a hint and confirmed by a status lookup (callbacks look
  unsigned), within the status rate limit.
- Retries through the notifications worker; the dev sink stays for dev and tests.
- Templates ≤ 70 characters in Amharic (UCS-2); the OTP SMS ends with `@<webHost> #<code>` (WebOTP).
- No number, code or token in any log line.

## Gates
`make verify`; security-privacy review.

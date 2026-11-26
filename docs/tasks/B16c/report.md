# B16c report — phone login, part 2: making the account

**Status:** DRAFT (reviews and `make gate` pending). Branch `task/B16c` (worktree `b16c-2547eb`), from `main`
`bfcbfe7`. Not merged, not pushed.

## What changed
The owner split B16c at its plan gate (26 Nov 2026): **B16c** makes the account; **B16d** changes it (the rename,
support's session revoke). D1: no blocked words for the demo. D2: the first rename may come right after sign-up.

- **Contract 0.13.4** (patch): `POST /auth/signup`, `GET /handles/check`, `GET /handles/suggest` served;
  `SIGNUP_TOKEN_INVALID`, `HANDLE_TAKEN`, `HANDLE_INVALID` and the five `Problem.reason` values unmarked; sign-up's
  key tightened to `IdempotencyKeyV4`, its 404 and 503 written out; `flags.otpLogin` described as served;
  `PATCH /me/handle`, the admin revoke, `HANDLE_CHANGE_TOO_SOON`, `HANDLE_LOCKED_LIVE` and `Problem.nextChangeAt`
  retagged **B16d**. `GET /config`'s `handle` and `claimName` patterns now list only assigned Ethiopic letters.
- **`app/core`** (tests first, 100 %): `handles.handle_reason` (the O13 rule in the contract's order),
  `SUGGESTION_WORDS` / `suggestion` / `suggestion_number_range`; `blocked_handles.BLOCKED_HANDLE_WORDS` (empty, D1);
  `text_rules.ETHIOPIC_LETTERS` = the assigned letters of the four Ethiopic blocks (the old ranges let 51
  unassigned code points through, which `hashchain.is_canonical_handle` refuses: such a handle could never bid).
- **`app/modules/auth`:** `signup.py` (one transaction: the token `FOR UPDATE NOWAIT`, the 15-minute replay, the
  account, the session, the token used with its number dropped, the audit row last), `signup_repo.py`,
  `hashing.py` (`signup_key`, `signup_body`), the route, `SignupIn`, `deps.handle_caller` (a `Signup-Token` header
  or a session, per IP then per token or user), `settings_policy`; `otp.audit_replay(..., action=)`.
- **`app/modules/users`:** `create_phone_account`, `handle_taken`, `suggest_handles`, the `/handles/*` routes;
  `ClaimIdentity.display_name` and `NotifyContact.open_id` are `None` for an account made by phone (they were the
  text "None").
- **Others:** `/config` `otpLogin = otp_login_served`; claims: confirming without a name answers 422 (until B23);
  notifications: a PUSH notice without an open id is skipped `NO_CHANNEL`; `ErrorCode` +3; settings
  `RATE_LIMIT_SIGNUP_IP_*`, `RATE_LIMIT_HANDLES_IP_*`, `RATE_LIMIT_HANDLES_*`; `api.py`'s version `0.13.4`.
- **Docs:** PRD §1.1, §5.1, §7.1, §7.2 and TDD §8.3, §11 rewritten to ADR-018; ADR-018 "As built" for B16c; the
  auth, users and core READMEs; `.env.example`; CHANGELOG 0.13.4.
- **No migration** (0014 holds every column).

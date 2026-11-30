# app/core — pure domain rules

The auction maths, written in **B02** (later tasks add modules: B04 `phone`/`handles`/`eligibility`/`breaks`, B05 `schedule`, B06 `bidding`, B07 `lifecycle`, B10 `claims`/`notices`, B11 `reports`). Every function is pure: same inputs → same outputs, no I/O, no
database, no FastAPI, and no clock reads. The frontend ports `clock` and `fees` and tests them against the
same `contracts/golden/*.csv` files.

| Module | What | Main functions |
|---|---|---|
| `money.py` | Integer santim (1 ETB = 100) | `Santim`, `etb(n)`, `format_etb(santim)` → `"ETB 1,250"`, `require_int`, `BALANCE_CAP_SANTIM` (ETB 1,000), `BALANCE_HARD_CEILING_SANTIM` (ETB 2,000) |
| `clock.py` | Step-down clock (TDD §5.1); epoch **ms** | `Phase`, `DEFAULT_PHASES` (five, Last call 0:10 from 60 min: B26a), `elapsed_since_start_ms`, `reset_seconds`, `phase_index`, `start_deadline`, `new_deadline` (`max(current, now + reset)`), `resume_deadline` (B07: TDD §5.3; golden `resume_cases.csv`), `next_phase_at`, `to_ms` / `from_ms`. No hard stop since B26a (ADR-020): nothing caps a deadline |
| `fees.py` | Fee ladder + guardrails (PRD §4.2) | `next_fee` (bid path), `fee_for`, `max_spend`, `validate_ladder` → `"OK"` or the first broken guardrail, `validate_ladder_santim` (admin API) |
| `limits.py` | Daily/monthly limits, Addis day keys, limit changes (B04) | `limit_check`, `addis_day_key` → `D:2026-11-18`, `addis_month_key` → `M:2026-11`, `LimitState`, `settle`, `apply_limit_change` (lower now, raise after `RAISE_DELAY` = 24 h; maximums = defaults) |
| `hashchain.py` | Fairness hash chain (TDD §8.1) | `h0`, `hn`, `iso_ms` → `2026-12-01T17:00:12.345Z`, `is_canonical_handle`; B11: `verify_chain` (a whole chain from the frozen terms: `ChainRow` in, `ChainCheck` out with the first bad row and why), `daily_root` (sha256 of the sorted final hashes joined with `\|`; `EMPTY_DAY_ROOT`; golden `daily_root_cases.csv`) |
| `reports.py` | Report arithmetic (B11), integers only | `share_bp` (basis points, half up), `top_share_bp` (PRD §7.2: the top ceil(n × p %) spenders' share), `funding_ratio_x10000` (moved from `admin/schemas.py`) |
| `audit_hash.py` | `audit_log` hash chain (B03, backend-only, no golden) | `audit_hash`, `canonical_json`, `require_json` |
| `phone.py` | Phone privacy (TDD §8.2) | `mask_msisdn` → `+251 9•• ••• •42` (`Me.phoneMasked`), `own_phone_mask` → `+251 9•• ••• 642` (`Me.phoneMaskedOwn`, the owner's own screens only: O15, B22d), `public_phone_mask(msisdn, show_masked_phone=…)` (everyone else: 2 digits, opt-in), `normalize_msisdn` (telebirr → E.164, B04) |
| `handles.py` | Public pseudonyms (B04), the O13 rule (B16c) | `handle_base(kyc_name)` → `Selam` (first word only), `make_handle(base, n)` → `Selam_42`, `suffix_range(attempt)`; `handle_reason(handle, blocked)` → `TOO_SHORT` / `TOO_LONG` / `BAD_CHARACTERS` / `MIXED_SCRIPTS` / `NOT_ALLOWED` or None, in the contract's order (agrees with `HANDLE_RULE` when nothing is blocked); `suggestion(word, n)` → `Falcon_42` from `SUGGESTION_WORDS`, `suggestion_number_range(attempt)` (2–4 digits) |
| `blocked_handles.py` | The owner's blocked words (O13, B16c D1) | `BLOCKED_HANDLE_WORDS`: empty for the demo; an entry matches anywhere in a handle casefolded without `_` |
| `text_rules.py` | Text rules served by `GET /config` (B18) | `HANDLE_RULE` (O13: 3–16, A–Z/a–z or Ethiopic letters (the assigned ones only, B16c), one script, digits, `_`, at most 5 digits in all (B16c); `handles.handle_reason` enforces it), `CLAIM_NAME_RULE` (O16: 3–60 letters, spaces, `. ' -`; B23), `TextRule.matches`; patterns in `\uXXXX` ranges that Python and JavaScript's `u` flag read alike |
| `eligibility.py` | 18+ only (PRD §7.2, B04 D1) | `age_on`, `is_adult`, `age_gate(dob, kyc_level, today)` → `OK` / `UNDERAGE` / `NEEDS_LEVEL_2` |
| `breaks.py` | Take a break / self-exclusion (B04 D6) | `break_end(now, "24h"\|"7d"\|"30d"\|"6m")`, `extend_break` (never shortens), `add_months_addis` |
| `schedule.py` | Drop schedule guardrails for admin create/publish (B05 D4, D6); epoch **ms** | `validate_phases` → `("OK", None)` or the first broken rule + phase index (reset ≥ `MIN_RESET_S` = 10 s since B26a, 1–`MAX_PHASES` = 8 phases, step-down, admin create's `maxDurationS` ≤ `MAX_DURATION_S` = 10800 s until B26c), `validate_schedule` (start in the future and, B07, at least 30 min away; registration opens before it and, B07, at or before the funding gate at T−30 min), (B20a) `join_open` (joining is open: SCHEDULED from `registrationOpensAt`, also past the start until the engine starts it, LIVE before `deadlineAt`; never PAUSED or after) and `join_exclusive` (a join locks the drop `FOR UPDATE` from the start time on, `FOR SHARE` before it); B18: `validate_phases(…, None)` skips the three safety-stop rules (the default drop terms; B26c everywhere), `PHASE_KINDS` and `validate_phase_kinds` (in order, each at most once, the last FINAL or LAST; B26c wires it into admin create); B26b: `phase_kinds` (the kinds a drop is served with: its stored kinds when whole and valid, else `default_kinds` by count, anchored at the end: 5 → the five, 1–4 → the first n−1 of WARMUP, HEATING, HOT, then FINAL; 6–8 → None) and `kind_at` (a phase's kind, or None) |
| `bidding.py` | The bid decision order of TDD §5.2 (B06); epoch **ms** | `check_drop` → `OK` / `NOT_LIVE` / `TOO_LATE` / `ALREADY_LEADING`, `check_member` → `BidSlot(bid_number, fee)` or `NOT_REGISTERED` / `NO_BIDS_LEFT` / `FEE_CHANGED`, `late_by_ms` (`Problem.lateByMs`), `FINAL_STATUSES` / `is_final` (statuses that never become LIVE again: the only ones answered without the lock) |
| `lifecycle.py` | Drop lifecycle rules of TDD §3.2 / §5.3 (B07); epoch **ms** | `ALLOWED_TRANSITIONS` / `can_transition` (mirrors migration 0005's status guard; no POSTPONED → SCHEDULED), `gate_due` (T−30 min) / `gate_outcome` (`PASS` / `POSTPONE`), `start_due`, `close_check` (`CLOSE` / `NOT_DUE` / `NOT_LIVE`), `command_check` (pause / resume / cancel: `OK` or why not), `phase_soon` / `phase_soon_due_at` (once per boundary, 60 s ahead; past 3 h too since B26a), `claim_deadline_ms` (14 days) |
| `claims.py` | Prize claim by phone call (TDD §4.1; B10); epoch **ms** | `confirm` / `callback` (the winner; refused at the deadline), `after_attempt` (the 2 h rule: two NO_ANSWERs after the round's last REACHED, ≥ `NO_ANSWER_GAP_MS` apart; WRONG_NUMBER → UNREACHABLE), `admin_set` (DELIVERY_AGREED needs a REACHED in the round), `unreachable`, `forfeits_at_deadline` (UNCLAIMED, UNREACHABLE only), `is_overdue`, `contact_purge_due` (90 days), `ALLOWED_TRANSITIONS` / `AWARD_TRANSITIONS` (mirrored by migration 0011), `award_status_for`, `drop_status_for`, `queue_rank` |
| `notices.py` | Notifications (PRD §5.4; B10); epoch **ms** | `due_reminders` (15 min: `[start−15m, start−10m)`; 1 min: `[start−60s, start)`), `reminder_expires_ms`, `channels(kind, prefs, push_available=, refund_santim=)`, `is_marketing`, `quiet_release_ms` (23:00–07:00 Addis → 07:00), `MARKETING_WEEKLY_CAP` (3 per rolling 7 days), `render(kind, locale, params)` (am/en drafts; `om` → en) |
| `otp.py` | The phone login (B16, ADR-018) | `format_code` (6 ASCII digits), `sms_text(code, locale, web_host)` (≤ 70 characters, am/en/om, ends with the WebOTP line `@host #code`), `max_web_host_length`, `CapLimits` / `Send` / `cap_retry_at` (rolling 1 h and 24 h per number and client network, a 24 h ceiling per number), `wrong_try` (the 3rd wrong try in a row locks, O10) |
| `drop_codes.py` | A drop's public code (B19a) | `ALPHABET` (Crockford base32, the same as migration 0015's `drop_code()`), `PATTERN` (`^DR-[0-9A-HJKMNP-TV-Z]{5}$`), `parse(raw)` → `DR-7K2Q9` or None (any case, with or without `DR-` or `DR`, O → 0, I/L → 1; ASCII only, at most 12 characters) |

## Rules

- **Imports:** nothing from `app.*` outside `app.core`, and no I/O libraries. `import-linter`
  (`core-is-pure`) checks third-party packages; `tests/meta/test_core_purity.py` allowlists the standard
  library (`decimal` is deliberately not allowed) and bans `now()` / `utcnow()` / `today()` /
  `fromtimestamp()` / no-argument `astimezone()`.
- **Time:** read `clock_timestamp()` once, after the drop row lock, and convert it with `to_ms` (floors to
  the millisecond). Store clock columns millisecond-aligned. While a drop is PAUSED, pass `now = paused_at`.
  Addis time is a fixed UTC+03:00. Details in the `clock.py` docstring.
- **Golden CSVs are law:** every row must pass (`tests/golden/`). The CSVs are generated by
  `tools/gen_golden.py`; `tests/property/test_reference_parity.py` checks that core matches it beyond those
  rows. Change a rule there, regenerate with `make golden`, and tell drop-frontend.
- **Invalid input raises** rather than being skipped: `TypeError` for anything that isn't exactly `int`
  (floats, `Decimal`, `bool`), `ValueError` for broken invariants (a negative committed sum, a TOO_LATE bid passed
  to `new_deadline`, a non-canonical handle, a non-E.164 number). Callers map these to a `ProblemError`.
  `public_phone_mask` is the exception: it fails closed to `None` (hidden).
- **Coverage stays at 100%** (lines and branches), enforced by `make verify`.

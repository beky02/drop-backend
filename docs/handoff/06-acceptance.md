# 06 · Acceptance checklist, edge cases and analytics

Use this file as the "done" list. A feature is done when every box in its section is ticked, in **Amharic and English**, on a **360 px** screen.

---

## 1. Sign in / sign up

- [ ] Inside telebirr, "Continue with telebirr" signs in with one tap and asks for no code.
- [ ] A new player goes to New account; a returning player goes straight to Home.
- [ ] Phone field accepts `911234142`, `0911234142`, `+251911234142` and `911 234 142`, and shows them as `911 234 142`.
- [ ] Numbers not starting with 9 or 7, or not 9 digits, show the red error and keep "Send code" disabled.
- [ ] The code auto-fills from SMS where the phone supports it; pasting 6 digits fills all boxes.
- [ ] Verify submits automatically on the 6th digit.
- [ ] Wrong code: red boxes, tries left shown, boxes cleared, focus kept.
- [ ] 3 wrong tries lock the number for 10 minutes (server-side, not just in the UI).
- [ ] Resend is available only after 60 s; "Call me with the code" works.
- [ ] A code older than 5 minutes is rejected with "The code expired."
- [ ] "Create account" stays disabled until the 18+ box is ticked; nickname uniqueness is checked.
- [ ] The app never shows whether a number already has an account before the code is verified.
- [ ] Log out returns to Welcome; "log out of every device" from Help ends all sessions.
- [ ] Practice works without an account.

## 2. Home and discovery

- [ ] First visit shows the Get started checklist and the starter card; returning shows "Your drops".
- [ ] Checklist steps tick themselves; "Don't show on Home" hides the checklist for good.
- [ ] Starter card and step 3 disappear once the player has joined any real drop.
- [ ] Live drops come before upcoming drops; upcoming drops are sorted by start time.
- [ ] Cards already joined show "You're in · waiting room" (upcoming) or "Enter live drop" (live).
- [ ] Countdown boxes tick every second without layout shift (tabular numbers).
- [ ] Live card clock and phase stay in sync with the server (±1 s).
- [ ] Final-phase cards turn red; nothing else on the card uses red.

## 3. Drop detail and join

- [ ] The detail shows entry, bid range and "max ETB 168" above the fold.
- [ ] The sticky bar matches the balance: Join · ETB 10 / Top up & join / Open waiting room / Join live / Enter live drop.
- [ ] The Bid prices sheet shows all 10 prices with running totals that end at ETB 168.
- [ ] First join requires the consent tick; later joins don't show it.
- [ ] The limit meter shows today's spend; joining is blocked when the entry would pass the limit.
- [ ] "Pay ETB 10 & join" takes exactly ETB 10 once, even with a double tap or a flaky network (idempotent).
- [ ] Low balance: the chosen chip amount goes to telebirr; after approval the entry is paid automatically and the player lands on "You're in".
- [ ] If telebirr fails or the player cancels, nothing is charged and the sheet says so.
- [ ] If telebirr succeeds but the entry fails, the top-up stays in the wallet and the player can retry.
- [ ] A player can't join the same drop twice.
- [ ] Live join puts the player straight into the live room with the toast; no extra sheet.
- [ ] Reminders fire 15 min and 1 min before (in-app + SMS when on).

## 4. Waiting room and live room

- [ ] The waiting room switches to the live room by itself at start time.
- [ ] A player who hasn't paid can't open the live room URL (redirect to join live).
- [ ] The clock shown on any two phones differs by at most 1 s.
- [ ] Each accepted bid resets the clock to the current phase value for everyone.
- [ ] The bid button locks on tap and unlocks only on the server's answer; one tap is never charged twice.
- [ ] Leading → button disabled "You're leading"; outbid → "Bid back · ETB {next}".
- [ ] The price on the button always equals the player's next ladder price.
- [ ] "N of 10 bids left · spent ETB X of 168" is correct after every bid (spent includes entry).
- [ ] The 11th bid is impossible; ETB 168 is never passed.
- [ ] A bid arriving after 0:00 is rejected, not charged, and shows "Too late".
- [ ] Low balance turns the button into a telebirr top-up and brings the player back to the same live room.
- [ ] Losing the connection shows "Reconnecting… your bids are safe", disables bidding, and resyncs clock + state on reconnect.
- [ ] Final phase: banner 1 minute before; clock panel red; vibration/sound if enabled.
- [ ] The feed shows the last 3 bids, newest first; own bids marked "(you)"; phone numbers masked or hidden.
- [ ] At 0:00 the room shows "Drop ended · result coming", then goes to the result.

## 5. Results, claim, fairness

- [ ] Winner sees "You won…", "Extra to pay ETB 0" and Claim my prize; the Me smart button and a notification show the claim until done.
- [ ] Claim: name pre-filled from telebirr, phone editable, confirm creates a call request for the team.
- [ ] Prize status timeline updates when the team changes the status.
- [ ] Cancelled drop: every player gets entry + bids back automatically, sees the cancelled result and a Refund transaction.
- [ ] No-winner drop shows the no-winner result.
- [ ] Bid log is public, paged, in server time, and identical to what the live room showed.
- [ ] The daily SHA-256 verification code is published and reproducible from that day's logs.
- [ ] Share card renders correctly as an image (Telegram/WhatsApp link preview).

## 6. Wallet, transactions, notifications

- [ ] Presets show what each amount covers; ETB 200 preselected; "Other amount" min ETB 10, whole birr.
- [ ] The balance updates within seconds of the telebirr confirmation; the wallet chip updates everywhere.
- [ ] Every money movement creates exactly one transaction row with a reference.
- [ ] Filters and reference search work; rows are grouped by day.
- [ ] Each notification opens the right screen; "Mark all read" clears the badge.
- [ ] There's no withdraw button; self-exclusion sends the balance back to telebirr.

## 7. Safer play

- [ ] Daily (ETB 300) and monthly (ETB 2,000) limits count entry fees + bids.
- [ ] Lowering a limit applies at once; raising applies after 24 hours (show when).
- [ ] Breaks and self-exclusion block joining and bidding on the server, not only in the UI.
- [ ] Self-exclusion has a confirm step and can't be ended early.
- [ ] Reality check appears after 30 minutes of play and after 3 drops in a row without a win, but never in the middle of a live final phase.

## 8. Language, dates, accessibility

- [ ] Amharic is the default; switching language re-renders immediately and is saved.
- [ ] Every screen fits at 360 px in Amharic without cut-off text (labels wrap to 2 lines max).
- [ ] Dates show the Ethiopian date next to the Gregorian moment where the design shows it, and the conversion is correct.
- [ ] All icon-only buttons have labels; outbid, leading, phase change and result are announced to screen readers; the clock isn't announced every second.
- [ ] Tap targets ≥ 44 px.

## 9. Cross-cutting edge cases

| Case | Expected |
|---|---|
| App goes to background during a live drop | On return: resync clock, leader, feed, balance; show what happened (*new copy:* "You were outbid while away") |
| Two devices, same account, same drop | Both show the same state; a bid from one locks the button on the other |
| Phone time is wrong | Ignore the device clock; use server-offset time |
| Very slow network (2G/3G) | Skeletons, then content; bid button shows "Placing bid…" until confirmed; time out after 10 s with "Bid not sent. Nothing was charged." (*new copy*) |
| Drop cancelled mid-live | Room shows the cancelled result immediately; refunds credited |
| Player becomes leader exactly at 0:00 | Server decides; the result screen is the truth |
| Starter link opened by a non-new player | "The starter drop is for new players only" + See real drops (*new copy*) |
| Share link opened outside telebirr | Web detail page with *(new copy)* "Open in telebirr" and the phone + code login |
| Prize unclaimed after the deadline | ⚠ to confirm (see `02-rules.md §16`) |

## 10. Product analytics events (suggested)

| Event | Key properties |
|---|---|
| `auth_start` / `auth_success` / `auth_fail` | method (telebirr / otp), new_user, fail_reason |
| `otp_sent` / `otp_resend` / `otp_voice` / `otp_locked` | attempt |
| `practice_step` / `practice_done` | step |
| `drop_view` | drop_code, status, source (home / drops / share / notification) |
| `join_sheet_open` | drop_code, mode (pay / live / low / starter) |
| `join_success` / `join_fail` | drop_code, mode, topup_amount, fail_reason |
| `topup_start` / `topup_success` / `topup_fail` | amount, source screen |
| `bid_tap` / `bid_accepted` / `bid_rejected` | drop_code, bid_no, price, phase, reject_reason (too_late / outbid_race / limit / balance) |
| `drop_result_view` | drop_code, outcome (won / lost / cancelled / no_winner) |
| `claim_submit` / `claim_status_change` | prize_id, status |
| `share_open` / `share_target` | drop_code, target |
| `limit_change` / `break_start` / `self_exclude` / `reality_check_shown` | values |
| `smart_button_tap` | kind (claim / live / low / topup) |

**Funnel to watch:** Welcome → signed in → practice done → starter joined → first real join → first bid → second drop joined.

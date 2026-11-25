# 02 · Rules, money and numbers

Every number the app shows comes from these rules. Keep them in **one config** on the server and send them to the app. Do not hard-code them in screens. Anything marked **⚠ TO CONFIRM** is a design assumption that still needs the founder's decision (see §16).

---

## 1. Drop lifecycle

| Status | Meaning | Who can do what |
|---|---|---|
| `scheduled` | Published with a start time. Shown as **UPCOMING** | Anyone can view the detail; logged-in players can **join** (pay entry) and set reminders |
| `live` | Clock running. Shown as **LIVE** (red pill) | Paid players bid; others can still **join live** (pay entry, then enter) |
| `ended` | Clock hit 0:00. Result being finalised ("Drop ended · result coming") | Nobody can bid or join |
| `settled` | Winner fixed and published | Result, bid log and share card are public |
| `no_winner` | Went live, no bids at all | Result says "No bids were placed, so there's no winner. This product will drop again soon." |
| `cancelled` | Stopped by DROP (e.g. technical problem) | **Everyone gets every birr back** (entry + bids) automatically |

## 2. Entry fee

| Rule | Value |
|---|---|
| Regular drop entry | **ETB 10** |
| Starter drop entry | **ETB 5** |
| Paid from | DROP balance (top up from telebirr first if needed, in the same flow) |
| Refund | **Never**, even if the player doesn't bid. **Only exception: a cancelled drop** |
| When joining is allowed | From publish until the drop ends. **Joining stays open while live** |
| Live join warning | "It's already running and can end before you bid. The entry fee isn't refunded." |
| Watching | **Not possible without a paid entry.** The live room is only for paid players |
| One entry per player per drop | Yes. Joining twice is impossible; the card shows "You're in" |
| First-ever join | Needs a consent tick: "I understand the ETB 10 entry fee isn't refunded, even if I don't bid." Asked once per account |

## 3. Bid ladder (per player, per drop)

Each player has their own ladder in each drop. The price depends on **how many bids that player has already made in this drop**, not on what others did.

| Bid # | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 |
|---|---|---|---|---|---|---|---|---|---|---|
| Price (ETB) | 2 | 3 | 5 | 8 | 10 | 15 | 20 | 25 | 30 | 40 |
| Spent on bids so far | 2 | 5 | 10 | 18 | 28 | 43 | 63 | 88 | 118 | 158 |
| Spent incl. ETB 10 entry | 12 | 15 | 20 | 28 | 38 | 53 | 73 | 98 | 128 | **168** |

- **Max 10 bids** per player per drop.
- **Max spend per drop = ETB 168** (entry 10 + bids 158). Shown as "max ETB 168" everywhere.
- Button label always shows the **next** price ("Bid · ETB 2", "Bid back · ETB 10"), and the hint under it shows the one after ("Then ETB 15").
- Counter in the live room: "6 of 10 bids left · spent ETB 28 of 168". *Spent includes the entry fee.*

**Starter drop ladder:** every bid ETB 1, max 5 bids, entry ETB 5, so the most anyone can spend is **ETB 10**.

### "Covers" maths (used on Wallet, Join, Waiting room)

```
coversBids(balance, bidsUsed, entryPaid):
  money = balance - (entryPaid ? 0 : entryFee)
  n = 0
  while bidsUsed + n < 10 and money >= ladder[bidsUsed + n]:
      money -= ladder[bidsUsed + n]; n += 1
  return n
```

Checks against the mockups:
- Waiting room, balance ETB 75, entry already paid, 0 bids used → **7 bids** ("Your ETB 75 covers 7 of your 10 bids").
- Low-balance join: balance 6 + top-up 100 − entry 10 = **96 → 8 bids** ("enough for 8 bids").
- Wallet presets: ETB 50 = "Entry + 5 bids", ETB 100 = "Entry + 8 bids", ETB 200 = "One full drop (ETB 168)", ETB 500 = "Two full drops and more".

## 4. The clock and phases

| Phase | Each bid puts the clock back to | Label |
|---|---|---|
| Warm-up | **5:00** | "Warm-up · resets to 5:00" |
| Heating | **3:00** | "Heating · resets to 3:00" |
| Hot | **1:00** | "Hot · resets to 1:00" |
| Final | **0:30** | "Final · resets to 0:30" (clock chip and card panel turn **red**) |

- The **server owns the clock**. The app only displays it, synced to server time ("The clock keeps running on our server").
- A bid resets the clock to the **current phase's** value. It never adds time on top.
- Phases move forward on a **schedule set per drop**. The live room shows a banner one minute before the final phase: "Final phase in 1:00. The clock drops to 30 sec." ⚠ TO CONFIRM: the exact phase schedule (e.g. minutes after start, or by total bid count) and the starting clock value when a drop goes live (assumed 5:00).
- **Ending:** when the clock reaches 0:00 with no new bid, the drop ends. The **last accepted bid wins**.
- **Too late:** a bid that reaches the server after 0:00 is rejected and **not charged**. The toast says "Too late. The clock hit zero 0.4 s before your bid arrived. You weren't charged."
- **Order:** the server's receive time decides the order. Two bids are never "at the same time"; the server queues them.

## 5. Bidding rules

| Rule | Behaviour |
|---|---|
| One tap = one bid | No hold-to-bid, no multi-bid |
| While sending | Button shows "Placing bid…" and is **locked until the server confirms**, so a player can't pay twice. Every bid request carries an idempotency key |
| While leading | Button is **disabled** ("You're leading"). You can't outbid yourself. Hint: "We'll buzz you if someone bids" |
| Balance too low for next bid | Button becomes "Top up ETB 100 with telebirr". After telebirr, the player comes straight back to the live room |
| All 10 bids used | Button: "All 10 bids used". Status: "You've used all 10 bids. Wait for the result." |
| Reached ETB 168 | "You've reached the ETB 168 max for this drop" |
| Daily limit reached | Button: "Daily limit reached". Link: "See my limits" |
| Connection lost | Banner "Reconnecting… your bids are safe". Bid button disabled until reconnected |
| On break / self-excluded | Can't join or bid. Show the break end time |
| Charge timing | The bid price is taken from the balance **only when the server accepts the bid** |

## 6. Join flow money rules

| Case | What the button says | What happens |
|---|---|---|
| Balance ≥ ETB 10, upcoming drop | "Pay ETB 10 & join" (foot: "Paid from your DROP balance") | Entry taken from balance → "You're in" |
| Balance ≥ ETB 10, live drop | "Pay ETB 10 & enter" | Entry taken → straight into the live room with a toast "You're in." |
| Balance < ETB 10 | "Top up ETB 100 & join" (foot: "You approve it in telebirr with your own PIN") | Chips to pick the top-up (default ETB 100) → telebirr → "Almost there…" (top-up received → paying entry → you're in) |
| Starter drop, balance 0 | "Top up ETB 10 & join" | Top-up ETB 10 covers entry ETB 5 + all 5 bids |
| Daily limit check | Shows "Today's spending limit: ETB 28 of 300 used · Plenty left for this drop (max ETB 168)" | If there isn't enough limit left for the entry, block with a link to My limits |
| Anything fails after telebirr | "If anything fails, nothing is lost: your top-up stays in your wallet." | Top-up is credited; entry is retried or the player can retry |

⚠ TO CONFIRM (late join): if the clock hits 0:00 while a live-join payment is still being processed. **Suggested rule: don't charge the entry; return the player to the result.**

## 7. Starter drop

| Rule | Value |
|---|---|
| Who | Only players who **haven't joined a real drop yet**. One starter drop per person, ever |
| When | Daily, **8:30 PM** |
| Entry / bid / max bids / max spend | ETB 5 / ETB 1 / 5 / **ETB 10** |
| Prize | **ETB 1,000 telebirr airtime**, sent to the winner's number right after the drop |
| Clock | Same rules as a real drop |
| Shown | Home (first visit) card, Get started checklist step 3, Starter detail page |
| After joining a real drop | Starter card and checklist disappear |

## 8. Practice drop

- Free, with bots. Nothing is charged and there's no prize. "Practice bids are free and don't count."
- 3 steps: **watch a round → quiz ("Who wins?") → practice on the real live screen**.
- Available **before sign-up** (from Welcome) and any time from Me and Home.
- Same clock, same bid button, same layout as the real live room, with a "Practice drop · no money, no prize" banner.

## 9. Wallet and money movement

| Rule | Value |
|---|---|
| Top-up source | telebirr only. The player approves in telebirr with their own PIN |
| Presets | ETB 50, 100, **200 (preselected, tag "Full drop")**, 500. "Other amount" from **ETB 10** |
| Arrival | Usually instant. Copy promises "within 2 minutes"; after that, "Still missing? Chat with us" |
| Withdraw | **No withdraw button.** The balance goes back to telebirr only on **self-exclusion** ("Your balance goes back to telebirr"). ⚠ TO CONFIRM: account closure, and dormant balances |
| Refunds | Only for cancelled drops. Entry + all bids go back to the **DROP balance** automatically, with a notification and a "Refund" transaction |
| Transaction types | Top-up · Entry fee · Bid (one row per bid, reference `DRP-<drop>-B<nn>`) · Refund |
| References | Drop code `DR-XXXXX`; bid `DRP-7K2Q9-B04`; telebirr `TB-9A27F1` |

## 10. Limits and safer play

| Control | Default | Rule |
|---|---|---|
| Daily spending limit | **ETB 300** | Counts entry fees + bids. Shown in the join sheet and the live room when close ("Today ETB 28 of your ETB 300 limit") |
| Monthly spending limit | **ETB 2,000** | "ETB 1,760 left this month" |
| Changing a limit | — | **Lowering works right away. Raising takes 24 hours** |
| Take a break | hours / days options | "During a break you can't join or bid." |
| Self-exclusion | 6 months | Can't join or bid for 6 months. **Can't be ended early.** Balance goes back to telebirr. Needs a confirm screen ("Yes, exclude me for 6 months") |
| Reality check | Every **30 minutes** of play | Also after a loss streak: "You've spent ETB X over the last 3 drops without a win." Options: take a 24 h break · continue · see my limits |
| Age | **18+ only** | Ticked at sign-up; shown in the legal line |

⚠ TO CONFIRM: whether top-ups are also capped by the daily limit. The design assumes they are **not** (the ETB 500 preset is above ETB 300) and that the limit counts **spending**.

## 11. Winning and claiming

1. The drop ends and the winner sees **"You won the Galaxy A17!"**, which shows "Extra to pay for the phone: ETB 0", their spend, and **Claim my prize**.
2. **Confirm name & phone** (E1): full name is pre-filled from telebirr and must match the winner's ID and telebirr account. The phone is pre-filled and can be changed. Button: "Confirm & request a call".
3. **We'll call you** (E2): 1. we call you → 2. agree a delivery time and place → 3. show an ID that matches the telebirr name and receive the prize. Shows the number calls come from. "We'll never ask for your telebirr PIN."
4. **Prize status** (E3) timeline: Claim received → Our team will call you → Delivery arranged → Delivered. A photo is taken at hand-over. There's an optional tick: "Show my delivery photo in Recent winners".
5. Until claimed, the **Me smart button** shows "Claim your prize" (highest priority) and a notification says "Your Air fryer is waiting for you".

⚠ TO CONFIRM: claim deadline (e.g. 14 days), delivery outside Addis Ababa, and what happens to an unclaimed prize.

Starter drop prize: airtime is **sent automatically**, with no claim step.

## 12. Accounts, login and OTP

| Rule | Value |
|---|---|
| Inside telebirr | "Continue with telebirr": one tap, no code. telebirr shares name + number after its own consent prompt |
| Outside telebirr | Phone number + SMS code. Log in and sign up are the **same flow** |
| Phone format | `+251` fixed prefix + **9 digits starting with 9 or 7** (Ethio Telecom and Safaricom). Display as `911 234 142`. Accept pasted `0911…` / `+251911…` and normalise |
| Code | **6 digits**, auto-filled from SMS where the phone allows (one-time-code autocomplete) |
| Code lifetime | **5 minutes** |
| Resend | After **60 seconds** ("You can ask for a new code in 0:42"); options "Send SMS again" or "Call me with the code" |
| Wrong code | Max **3 tries**, then wait **10 minutes**. Show tries left ("2 tries left") |
| Rate limits (server) | Cap codes per number and per device per hour/day. Never reveal whether a number already has an account |
| New account fields | **Nickname only** (with "Suggest"), language, SMS drop alerts (default on), 18+ & Terms tick. Real name is asked **only at claim time** (pre-filled from telebirr if available) |
| Nickname | Public. Unique. ⚠ TO CONFIRM: rules (e.g. 3–16 chars, letters/numbers/underscore, no phone numbers, moderation) |
| Session | Stays logged in on the device. "Log out" on Me. Help can **log a player out of every device** |
| PIN | DROP **never asks for the telebirr PIN**, and says so on every code and payment screen |

## 13. Privacy and display of people

| Where | What is shown |
|---|---|
| Other players' screens (feed, leader, bid log, winners) | Nickname + masked phone `+251 9•• ••• •42` (last 2 digits), or "Verified · number hidden" if the player hid it |
| Own screens (Me) | `+251 9•• ••• 142` (last 3 digits) |
| Setting | Me → "Show my phone to others" (masked or hidden) |
| Real name | Never public. Used only for claim and delivery |

## 14. Notifications

| Type | Example | Opens | Channels |
|---|---|---|---|
| Outbid | "Meron_19 outbid you on Samsung Galaxy A17 · Bid back · ETB 10" | Live room | In-app (+ push/buzz while in app) |
| Prize waiting | "Your Air fryer is waiting for you · Confirm your name and phone so we can call you" | Claim confirm | In-app + SMS |
| Drop starting | "LG 55" Smart TV starts tonight at 8:00 PM · You're in" | Waiting room | In-app + SMS (15 min and 1 min before) |
| Top-up received | "ETB 100 added to your wallet · telebirr" | Transactions | In-app |
| Winner announced | "Hana_08 won the Tecno Spark 30 · See how it was won" | Result | In-app |
| Drop cancelled / refund | "Samsung 32" Smart TV drop was cancelled · ETB 15 is back in your wallet" | Transactions | In-app + SMS |

Drop alerts (new drops) are opt-in at sign-up (default on), and changeable in Me.

## 15. Dates, times, numbers

- **Money:** always `ETB` + space + number with thousands separator: `ETB 1,000`, `ETB 35,000`. No decimals in the UI.
- **Times:** 12-hour with `AM/PM` in both languages ("8:00 PM"), relative words first: Today / Tonight / Tomorrow / weekday.
- **Ethiopian calendar:** show the E.C. date next to the Gregorian moment on detail, join, waiting room and result screens: `Tomorrow, 7:30 PM · Hidar 17, 2019 E.C.` (Amharic: `ኅዳር 17፣ 2019 ዓ.ም.`). Use a tested Ethiopian calendar conversion.
- **Countdowns:** upcoming drops use boxes `days : hrs : min : sec`; the live clock uses `m:ss` with tabular figures.
- **Counts:** `1,284 in this drop`, `2,140 people in`, `312 bids`.

## 16. Open decisions (please decide before building these parts)

| # | Decision | Suggested default |
|---|---|---|
| 1 | Phase schedule and starting clock value | Time-based schedule per drop; start at 5:00 |
| 2 | Late join: clock hits 0:00 while paying entry | Don't charge; show the result |
| 3 | Refund entries when a drop has **no bids at all** (`no_winner`) | Refund the entry fee (it's cheap goodwill) |
| 4 | Claim deadline, delivery outside Addis, unclaimed prizes | 14 days; courier outside Addis at DROP's cost; then the prize is re-dropped |
| 5 | Is the daily limit also a top-up limit? | No; it caps spending only |
| 6 | Account closure and dormant balance | Balance goes back to telebirr on closure |
| 7 | Nickname rules and moderation | 3–16 chars, `A–Z a–z 0–9 _`, unique, no phone numbers or bad words |
| 8 | Ties in the server queue | Server receive order is final |

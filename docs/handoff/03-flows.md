# 03 · User flows and state machines

Each flow lists the **steps**, **what the player sees**, and **where each button goes**. Screen names match `04-screens.md`. Diagrams are Mermaid; they render on GitHub and most Markdown viewers.

---

## 1. Log in / sign up

### 1a. Inside telebirr (main path)

```mermaid
flowchart TD
  A["App opens, no session"] --> W["Welcome: Continue with telebirr"]
  W -->|"Continue with telebirr"| T["telebirr consent prompt (telebirr's own UI)"]
  T -->|"Allowed"| K{"Account exists for this number?"}
  T -->|"Declined or error"| W
  K -->|"Yes"| H["Home (returning)"]
  K -->|"No"| P["New account: nickname + 18+ tick"]
  P -->|"Create account"| HF["Home (first visit) with Get started checklist"]
  W -->|"Use a different number"| PH["Phone number"]
  W -->|"Try a free practice first"| PR["Practice (no account needed)"]
```

1. **Welcome**: DROP logo, prize illustration with a `0:30` chip, title "Win real prizes in live drops", 3 facts (join from ETB 5 · last bid before 0:00 wins · every bid on public record).
2. Tap **Continue with telebirr**. telebirr shows its own consent prompt. No SMS code.
3. If the account exists, go to **Home**. If it's new, go to **New account** (nickname, language, SMS alerts, 18+ tick), then **Home (first visit)**.
4. If telebirr fails or is declined, return to Welcome with a short error banner (*new copy:* "telebirr couldn't sign you in. Try again or use your number.").

### 1b. Phone + SMS code (fallback and web)

```mermaid
flowchart TD
  PH["Phone number +251"] -->|"Valid 9 digits"| S["Send code"]
  PH -->|"Invalid"| PE["Inline error, Send code disabled"]
  PE -->|"Fixed"| PH
  S --> C["Enter 6-digit code"]
  C -->|"Auto-filled or typed, Verify"| V{"Code correct?"}
  V -->|"Yes, existing account"| H["Home"]
  V -->|"Yes, new number"| P["New account: nickname + 18+"]
  V -->|"No, tries left"| CE["Wrong code: red boxes, N tries left"]
  CE --> C
  V -->|"3rd wrong try"| L["Locked: wait 10 minutes"]
  C -->|"After 60 s"| R["Resend: Send SMS again or Call me with the code"]
  R --> C
  C -->|"Change"| PH
  P -->|"Create account"| HF["Home (first visit)"]
```

| Step | Rules |
|---|---|
| Phone | `+251` prefix fixed. Accept 9 digits starting 9 or 7. Strip spaces, a leading 0 or a pasted +251. "Send code" stays disabled until valid. Error text: "Enter 9 digits starting with 9 or 7, for example 911 234 142." |
| Code | 6 boxes, numeric keypad, one-time-code autofill. Auto-submit when the 6th digit is in, **or** tap Verify. Shows the number with **Change** |
| Wrong code | Boxes turn red, "That code isn't right. You have 2 tries left." Clear the boxes and keep focus |
| Resend | Timer "You can ask for a new code in 0:42". After 60 s: "Send SMS again" and "Call me with the code" |
| Expiry | 5 minutes. Expired: "The code expired." with the resend options |
| Lockout | After 3 wrong tries: wait 10 minutes. Show the time left |
| Safety line | "DROP will never ask for your telebirr PIN." |
| Back | Code → Phone; Phone → Welcome |

### 1c. Log out

Me → **Log out** → Welcome. Sub-text: "Lost your phone? Help can log you out of every device." (Help & support ends all sessions server-side.)

---

## 2. First visit: Get started

```mermaid
flowchart LR
  HF["Home (first visit)"] --> G1["1. Signed in with telebirr (done)"]
  HF --> G2["2. Try a free practice drop"]
  HF --> G3["3. Join the starter drop"]
  G2 --> P1["Practice 1: watch a round"] --> P2["Practice 2: quiz, who wins?"] --> P3["Practice 3: you've got it"]
  P3 -->|"Practice on the live screen"| PL["Live room in practice mode (bots)"]
  P3 -->|"Try the starter drop"| ST["Starter drop detail"]
  G3 --> ST
  ST -->|"Top up ETB 10 and join"| SJ["Join starter sheet"] --> TB["telebirr"] --> J["Joining"] --> Y["You're in"]
```

- The checklist shows "1 of 3 done" and can be folded or hidden ("Don't show on Home").
- Steps tick themselves when done (practice finished; starter joined).
- After the player joins any **real** drop, the starter card and step 3 disappear; once all 3 steps are done the checklist disappears.

---

## 3. Join an upcoming drop

```mermaid
flowchart TD
  D["Drop detail"] --> B{"Balance vs ETB 10"}
  B -->|"Enough"| J["Join sheet: rows, limit check, Pay ETB 10 and join"]
  B -->|"Too low"| JL["Join sheet: Top up to join, amount chips"]
  B -->|"Already joined"| DW["Detail shows You're in, Open waiting room"]
  J --> FC{"First join ever?"}
  FC -->|"Yes"| CT["Consent tick required"] --> PAY["Pay from balance"]
  FC -->|"No"| PAY
  PAY -->|"OK"| Y["You're in"]
  PAY -->|"Fails"| E["Error banner, nothing charged, retry"]
  JL -->|"Top up ETB 100 and join"| TB["telebirr: approve with own PIN"]
  TB -->|"Paid"| WK["Almost there: top-up received, paying entry, you're in"] --> Y
  TB -->|"Cancelled or failed"| JL2["Back to sheet: Payment failed, you weren't charged"]
  Y -->|"Go to waiting room"| WR["Waiting room"]
  Y -->|"Invite a friend"| SH["Share sheet"]
  Y -->|"See other drops"| DR["Drops"]
```

**Join sheet contents (top to bottom):** product thumbnail + name + date (with E.C.) → close (×) → cost rows (Entry fee ETB 10 · From your balance ETB 85 · Bids during the drop ETB 2–40, max ETB 168) → **daily limit meter** ("Today's spending limit · ETB 28 of 300 used · Plenty left for this drop (max ETB 168)") → **consent tick** on the first join only → mint button → foot line.

**Low balance:** rows show "Your balance ETB 6 · You need ETB 4". Chips offer amounts with what they cover; ETB 100 is preselected; the maths line says "ETB 100 in, ETB 10 entry out: ETB 96 left, enough for 8 bids." Button: "Top up ETB 100 & join". Foot: "You approve it in telebirr with your own PIN".

**You're in:** title "You're in!", "We'll remind you before it starts.", countdown boxes, entry paid ETB 10, balance now, reminders (15 min before · 1 min before · by SMS too), buttons: **Go to waiting room** (mint) · See other drops · Invite a friend.

---

## 4. Join a live drop

```mermaid
flowchart TD
  C["Live card: Join live, ETB 10"] --> JS["Join sheet (live): warning, Pay ETB 10 and enter"]
  JS -->|"Enough balance"| PAY["Pay entry"] --> LR["Live room, toast: You're in, first bid ETB 2"]
  JS -->|"Low balance"| TB["Top up and join via telebirr"] --> LR
  PAY -->|"Clock hit 0:00 while paying"| RES["Result, not charged (to confirm)"]
```

- The sheet shows a red-tinted live warning: "It's already running and can end before you bid. The entry fee isn't refunded."
- After paying, the player lands **directly in the live room**, with no extra sheet. A toast confirms: "You're in. Entry ETB 10 paid. Tap Bid when you are ready." The bid button is ready immediately: "Bid · ETB 2", hint "Then ETB 3 · 10 bids at most".

---

## 5. Waiting room → live

```mermaid
flowchart LR
  WR["Waiting room: countdown and Get ready checklist"] -->|"Start time reached"| LR["Live room (auto-switch)"]
  WR -->|"Balance covers fewer than 10 bids"| TU["Top up link in checklist"]
  WR -->|"Practise once more"| PR["Practice"]
```

The **Get ready** checklist:
1. ✓ Entry paid · ETB 10
2. ⚠ Your ETB 75 covers 7 of your 10 bids → **Top up ›** (shown as a warning when it covers fewer than 10)
3. ✓ Your first bid is ETB 2, then a little more each time (up to ETB 40)
4. ✓ Every bid puts the clock back. The last bid before 0:00 wins.
5. ✓ Alerts on. We'll buzz you when it starts.

The bottom shows a disabled button "Starts in 4:12" with the note "The bid button appears here when the drop starts." When the drop goes live, the screen turns into the live room without a reload.

---

## 6. Live room bidding loop

### 6a. Player-in-drop state machine

```mermaid
stateDiagram-v2
  [*] --> JoinedNoBid: entry paid
  JoinedNoBid --> Sending: tap Bid
  Leading --> Outbid: someone else bids
  Outbid --> Sending: tap Bid back
  Sending --> Leading: server accepts
  Sending --> Outbid: rejected, someone was faster
  Sending --> TooLate: arrived after 0:00, not charged
  Outbid --> NeedsTopUp: balance under next price
  NeedsTopUp --> Outbid: top-up done, back in room
  Outbid --> AllUsed: 10 bids used
  Outbid --> LimitReached: daily limit hit
  Leading --> Won: clock hits 0:00
  Outbid --> Lost: clock hits 0:00
  AllUsed --> Lost: clock hits 0:00
  JoinedNoBid --> Lost: clock hits 0:00
  TooLate --> Lost
  Won --> [*]
  Lost --> [*]
```

### 6b. Bid button states

| State | Label | Hint under the button | Enabled |
|---|---|---|---|
| Ready (no bid yet) | "Bid · ETB 2" | "Then ETB 3 · 10 bids at most" | ✅ |
| Outbid | "Bid back · ETB 10" | "Then ETB 15" | ✅ |
| Sending | spinner + "Placing bid…" | "Locked until we confirm, so you can't pay twice" | ❌ |
| Leading | "You're leading" | "We'll buzz you if someone bids" | ❌ |
| Low balance | "Top up ETB 100 with telebirr" | "You come straight back here" | ✅ (opens telebirr) |
| All bids used | "All 10 bids used" | "Wait for the result" | ❌ |
| Daily limit | "Daily limit reached" | link "See my limits" | ❌ |
| Reconnecting | "Reconnecting…" | banner "your bids are safe" | ❌ |
| Ended | "Drop ended" | "Result coming" | ❌ |

### 6c. What updates in real time

- Clock (server-synced), phase label, final-phase banner.
- **Leader block**: avatar initial, nickname, masked number, the leader's bid count, and a one-line meaning for *you* ("You were outbid. Bid back to lead." / "If nobody bids before 0:00, you win.").
- **Latest bids** feed: last 3 bids, newest first (nickname, masked number, bid #, "now" / "6 s ago"); "(you)" on own rows.
- Players count ("1,284 in this drop"), balance chip, "6 of 10 bids left · spent ETB 28 of 168".
- Vibrate/sound when outbid (if sound is on), and when entering the final phase.

---

## 7. Drop end → result → claim

```mermaid
flowchart TD
  END["Clock hits 0:00"] --> WAIT["Drop ended, result coming"]
  WAIT --> R{"Outcome for this player"}
  R -->|"Won"| WON["You won! Extra to pay ETB 0, Claim my prize"]
  R -->|"Lost"| LOST["Result: winner card, how it was won, your result"]
  R -->|"Cancelled"| CAN["Drop cancelled: every birr back, balance now"]
  R -->|"No bids at all"| NW["No winner: product drops again soon, Tell me when"]
  WON -->|"Claim my prize"| E1["Confirm name and phone"]
  E1 -->|"Confirm and request a call"| E2["We'll call you"]
  E2 -->|"See prize status"| E3["Prize status timeline"]
  LOST -->|"See next drops"| DR["Drops"]
  LOST -->|"Share"| SH["Share sheet"]
  LOST -->|"See every bid"| BL["Bid log"]
```

**Result (lost) shows:** ENDED pill and time (with E.C.) → **shareable result card** (winner nickname, prize, value, "Won for ETB 20", "5 bids + ETB 10 entry · 1,912 bids from 980 people", Copy link + Share) → **How it was won** (mini timeline: bid #5 … bid #10 … clock hit 0:00; sentence "Nobody bid in the 30 seconds after Hana_08…"; See every bid) → **Your result** ("3 bids · spent ETB 20 · last bid 9:13:09 PM", "Not this time", See next drops) → **Problem with this drop?** (copies the drop code and opens support).

---

## 8. Top up from Wallet

```mermaid
flowchart LR
  W["Wallet: pick amount"] -->|"Top up ETB 200 with telebirr"| H["Handing over to telebirr"]
  H -->|"Approved with PIN"| OK["Top-up done, balance updated"]
  H -->|"Failed or cancelled"| F["Payment failed. You weren't charged."]
  OK --> W
  F --> W
```

The balance updates as soon as the server gets the payment confirmation. If the player returns before that, show *(new copy)* "Waiting for telebirr…" and poll. If it still hasn't arrived after 2 minutes, Transactions shows "Still missing? Chat with us".

---

## 9. Me smart button (priority order)

| Priority | Condition | Button | Sub-line | Goes to |
|---|---|---|---|---|
| 1 | Won a prize, not claimed | **Claim your prize** | "Air fryer, 3.5 L · confirm and we call you" | Claim confirm |
| 2 | In a live drop and outbid | **Back to the live drop** | "Samsung Galaxy A17 · you were outbid · 0:47" | Live room |
| 3 | Balance under ETB 10 | **Top up** | "Balance ETB 6 · not enough to join a drop" | Wallet |
| 4 | Everything else | **Top up** | "Balance ETB 85 · pay with telebirr" | Wallet |

Show only one: the highest priority that is true.

---

## 10. Share a drop (no rewards)

Opened from Detail, You're in, Starter and Result. The sheet shows:
- a **preview card** of what the friend sees (prize, value, time, entry, "Selam_42 shared this with you", "Opens in telebirr · DROP");
- an editable **message** ("Join me in the Philips blender drop tomorrow at 7:30 PM. Entry is ETB 10.");
- targets: Telegram · WhatsApp · SMS · Copy link.

The link deep-links to the drop detail inside telebirr. Outside telebirr it opens the web version, or a page that explains how to open it in telebirr. No reward is given for sharing.

---

## 11. Notifications → deep links

| Tap on | Opens |
|---|---|
| Outbid | Live room of that drop |
| Prize waiting | Claim confirm |
| Drop starting / reminder | Waiting room (or Live room if already live) |
| Top-up received | Transactions |
| Winner announced | Result |
| Cancelled / refund | Transactions (refund row highlighted) |

"Mark all read"; tabs All / Unread; alert status line "Alerts on this phone: On · Manage" → Me alerts settings.

---

## 12. Safer-play interruptions

| Trigger | What happens |
|---|---|
| Join or bid would pass the daily or monthly limit | Block with the reason and the amount left; link "See my limits" |
| 30 minutes of continuous play | Reality check screen (spent, take a 24 h break · continue · see my limits) |
| 3 drops in a row without a win | Same screen with the loss-streak line |
| On a break / self-excluded | Join and Bid buttons are replaced by *(new copy)* "On a break until …" |

Never show a reality check *during* the final phase of a live drop where the player is leading or outbid. Show it right after the drop ends.

---

## 13. Drop lifecycle (server)

```mermaid
stateDiagram-v2
  [*] --> scheduled: published
  scheduled --> live: start time
  scheduled --> cancelled: admin cancels
  live --> ended: clock 0:00
  live --> cancelled: technical problem
  ended --> settled: winner confirmed
  ended --> no_winner: no bids at all
  cancelled --> [*]: refunds paid
  settled --> [*]
  no_winner --> [*]
```

## 14. OTP state machine

```mermaid
stateDiagram-v2
  [*] --> EnterPhone
  EnterPhone --> CodeSent: valid number, Send code
  CodeSent --> Verifying: 6 digits in
  Verifying --> SignedIn: correct, existing account
  Verifying --> NewProfile: correct, new number
  Verifying --> CodeSent: wrong, tries left
  Verifying --> Locked: 3rd wrong try
  CodeSent --> ResendAvailable: 60 s passed
  ResendAvailable --> CodeSent: SMS again or voice call
  CodeSent --> Expired: 5 min passed
  Expired --> CodeSent: resend
  Locked --> EnterPhone: 10 min passed
  NewProfile --> SignedIn: Create account
  SignedIn --> [*]
```

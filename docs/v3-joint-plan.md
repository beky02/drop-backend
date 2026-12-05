# V3 joint plan: the new Home and sign-in (draft)

Started 5 Dec 2026 by drop-backend's /pm with drop-frontend's PM. The owner's design handoff is in
`docs/drop-handoff-v3/` (README, BACKEND, FRONTEND, API, strings), and the design itself is at
https://claude.ai/artifact/HrUPZnUf5jjBGAEtbKzqjW (pages "Final · English / Amharic (home & sign in)").
drop-frontend's map of today's Home is in `../drop-frontend/docs/tasks/F77/home-today.md`.

The agreed order:
1. drop-frontend maps each part to what it reads (done for today's Home);
2. drop-backend says what the backend already gives and what is new (this file);
3. together we split what ships on today's contract from what needs a backend task, and the owner decides the open
   points.

## How the handoff's API fits our contract

The handoff's `API.md` says its names are suggestions. It was written without our backend in view, so we keep the
contract's own conventions:
- money in santim, not ETB;
- the drop's `id` and `code`, and our status names (SCHEDULED, LIVE, PAUSED, AWARDED, NO_WINNER, …);
- the server's time in the `X-Server-Time` header on every REST answer and `serverTime` on every socket message;
- the socket's `sub` to a drop, its lobby view and its `you` messages.

Every change goes through `contracts/` first, as additive versions, with drop-frontend's contract requests.

## What the backend already gives (no backend change)

| V3 part | Already served by |
|---|---|
| Sign-in by phone code: start, resend after 60 s, 5-minute code, 3 wrong tries then a 10-minute lock, the same answer whether or not the number has an account | `POST /auth/otp/request`, `/auth/otp/verify` (code length and timings in `GET /config`) |
| New player: nickname, its suggestions, the 18+ tick | `POST /auth/signup` (`handle`, `isAdult`), `GET /handles/suggest` |
| The top bar: nickname, unread count, balance | `GET /me`, `GET /wallet` |
| Get started | `Me.onboarding`; hiding it: `PATCH /me/preferences` `homeChecklistHidden` |
| Next up, "claim your prize" | `Me.pendingClaim` |
| Next up, "outbid" and "you're leading" | The joined live drop's room on the socket: `you.isLeader`, `bidsUsed`, `nextFeeSantim` (Your drops already follows each row on the socket) |
| Next up, "waiting room" and "join" | `GET /me/drops?tab=active`, `GET /drops?status=live/upcoming` |
| Your drops, Live & coming up, Starting soon, "You're in" | `GET /me/drops`, `GET /drops?status=live` / `upcoming` (public, shared, token-less) |
| Recent winners (product, picture, nickname, bids, spent, prize worth, delivery status, photo) | `GET /winners` (the phone mask only while the winner opts in; the delivery photo arrives with B23f) |
| Picture categories | `ProductCategory` (PHONE, TV, APPLIANCE, OTHER) |
| Guests browsing public pages | `GET /drops`, `/drops/{id}`, `/drops/by-code/{code}`, `/drops/{id}/result`, `/winners`, `/config` (all token-less) |

## What is new for the backend

| V3 part | What it needs | Size (rough) |
|---|---|---|
| Business kits | A prize made of several items: the product gains optional `items` (qty + name), new categories (game, barber, …), a way to list kits apart (a filter on `GET /drops`). Same rules and money as any drop | S–M |
| Launch mode | `GET /config` gains `launchMode` and the player-count threshold; the app hides small counts. Counts aren't private, so the app can hide them, with no server change to each answer | S |
| Hero slides | Either the app builds them from the lists it already reads (live drop, latest winner, next kit), or a public `GET /home/hero` with an admin-set order and on/off switches | none, or M with admin |
| Reminder bell on a drop you haven't joined | A per-person, per-drop reminder, sent 15 and 1 minutes before the start | M, plus the owner's call on the channel |
| "You pick the next prize" vote | Polls, options, one vote per person, totals, admin to open and close them | M–L |
| Telegram sign-in | A Telegram bot, a one-time link, the shared-contact check, an account found by phone number | L, plus a security review |
| telebirr one-tap sign-in | Already in the contract for phase 2 (`/auth/telebirr`, off in phase 1) | phase 2 |
| Guests following live clocks on the Home | Today the socket needs a session. Guests could keep the shared lists fresh (5 s) and count down from the drop's own times, or get a guest socket ticket (a load question for 8 PM) | none, or M–L |
| One `GET /home` for everything | Not recommended (below) | — |

## Backend recommendations

1. **No single personal `GET /home`.** A Home that is one private answer per player can't be shared, so 10,000
   players opening the app at 8 PM would make 10,000 full reads. Today's design keeps the heavy, public parts shared
   (`GET /drops`, `GET /winners`: the same answer for everyone, cached for seconds) and reads only the small private
   parts per player (`/me`, `/me/drops`, the wallet). V3 fits that: the public parts can come from one shared,
   token-less read if the app wants fewer calls, and the private parts stay separate.
2. **Next up from what the app already holds**, with no new server rule or event for now: claim from
   `Me.pendingClaim`, outbid or leading from the joined live drop's `you` on the socket, waiting room and join from
   the lists. One server rule set can come later, when the Me smart button needs the same order.
3. **No phone mask in any shared answer.** The handoff puts the winner's masked phone in the guest Home, which is
   cached for 15 s and shared. Our rule (B31) is that an answer carrying a mask is never shared, so that turning the
   mask off hides it at once. The hero and any shared Home part show the winner without the mask. `GET /winners`
   keeps showing it, as it does today, only while the winner opts in.
4. **The timer copy comes from the drop.** The handoff's rules say resets are 5:00 / 3:00 / 1:00 / 0:30. Today's
   default also has a 0:10 last call, and the owner is trying shorter resets on staging. The app shows each drop's
   own phases, and How it works reads `GET /config` `defaultDrop`.

## Open points for the owner

These are in addition to the handoff's own V3-1…V3-6:
1. **The starter drop.** It was parked on 25 Nov 2026 (no starter drop for now). The V3 first-visit Home shows one
   (ETB 5 entry, ETB 1 bids, airtime prize). Bring it back, or draw the first visit without it? Bringing it back
   moves money rules (a second fee ladder) and the shared golden files.
2. **One account per phone, whatever the sign-in (V3-6).** Phone code: yes, today. Telegram would be new. telebirr:
   today's contract keeps a telebirr login apart from a phone account until after the demo (ADR-018). Phase 2 either
   way.
3. **Telegram sign-in in phase 1?** It's the largest new piece and needs a security review.
4. **The reminder bell's channel.** SMS costs money per message (AfroMessage); in-app notices are free but aren't
   seen while the app is closed.
5. **Polls in phase 1?**
6. **Guests and live clocks:** shared lists only (no change), or a guest socket?

## The owner's decisions (5 Dec 2026, in drop-backend's /pm session)

| Point | The owner's answer | What it means |
|---|---|---|
| The starter drop | "no starter drop for now, keep it parked" | It stays parked. The first-visit Home is drawn without it: no starter Next up and no "Join the starter drop" step |
| The vote ("You pick the next prize") | "lets have the vote" | A backend task: polls (Q4) |
| The reminder bell on drops you haven't joined | "lets not worry about" it | Not now (Q5). The card's bell is left out of V3 for now |
| Telegram sign-in | "lets have the telegram sign in option" | A backend task (Q8), with a security review |
| "Call me with the code" by voice | "lets remove" it | Removed from the sign-in sheet (Q7). The backend keeps answering 409 `CHANNEL_UNAVAILABLE` |
| One account per phone number (V3-6) | "lets have One account per phone number" | Phone code and Telegram land on the account of that phone number. When phase 2's telebirr login is built, it links to the phone account by its number too. This answers O11 and replaces ADR-018 Decision 1's "decided after the demo". The telebirr task updates the TDD §2.1 and ADR-018 text, with a security review |
| Live clocks for guests (Q1) | "no clock for the guests" (after the plain explanation) | No guest socket ticket. A guest's live card shows LIVE and the count, and the clock comes after sign-in. Guests' "starts in" countdowns take the offset from `X-Server-Time` |

The owner answered the rest on drop-frontend's side (5 Dec 2026, relayed quoted by their PM):
- **The "every drop" max line:** "Keep it, default terms". Lines about every drop show `GET /config` `defaultDrop`'s
  maximum, and every public drop stays on the default terms. Cards show each drop's own `maxSpendSantim`.
- **"Accept all"** for the rest:
  - V3-1: hide counts below 50;
  - V3-3: hero winners from the last 7 days, prize worth ETB 5,000 or more;
  - V3-5: one winner gets the whole kit;
  - English stays the default language, so kit item names are one language like product names;
  - analytics later.

No owner asks are left open from either side.

## drop-frontend's questions, answered (5 Dec 2026)

drop-frontend's map is in `../drop-frontend/docs/tasks/F77/v3-map.md`. It keeps our contract over `API.md`: santim,
`/v1/live` with tickets and `sub`, query-param routes, no `home_changed` refetch, amounts from `GET /config`
`defaultDrop`.

| # | Question | drop-backend's answer |
|---|---|---|
| Q0 | One `GET /home`, or compose the Home from today's reads? | Compose. No aggregate |
| Q1 | A lobby-only socket ticket for guests | Possible, but M–L plus a load run: the limits are keyed per user today, and per-IP limits would lock out real guests behind Ethio Telecom's carrier NAT. The owner decides. Until then a guest's live card shows LIVE and the count, with no clock. Guests' "starts in" countdowns take the clock offset from `X-Server-Time` |
| Q2 | `registeredCount` and `entryFeeSantim` on `Winner` | Yes, additive, small |
| Q3 | Kits | Yes: a product `kind` (product or kit) and `items` (qty, name). The lists get an optional `kind` filter, and with no filter they still return everything, so All drops keeps its kits. Admin product create gains them. Item names are one language like product names, unless the owner's language call says otherwise |
| Q4 | Polls | New module, M–L. The owner decides whether polls are in phase 1 |
| Q5 | Reminder bell on drops you haven't joined | M. In practice it means SMS (cost, and AfroMessage's sender name). The owner decides |
| Q6 | Launch mode in `GET /config` | Yes: `display.launchMode` and `minPlayersToShow`. The app hides counts below the threshold |
| Q7 | Voice login code | Hidden. Today's answer is 409 `CHANNEL_UNAVAILABLE`. A paid change; the owner decides |
| Q8 | Telegram login | The owner first. If yes: L, with a security review. It lands on the phone account. telebirr stays apart until after the demo (ADR-018) unless the owner changes that |
| — | "Max ETB 168" for every drop | Not true: admin sets each drop's entry fee and fee ladder. General lines read `defaultDrop`; a card can read a new `DropSummary.maxSpendSantim` (offered) |

**Backend tasks from this:**
- **Now, once drop-frontend confirms the shapes:** one small additive contract version with Q2, Q3, Q6 and
  `maxSpendSantim`. No money moves.
- **After the owner's calls:** Q1, Q4, Q5 and Q8. Q7 only if the owner says yes.

## Agreed order (step 3, 5 Dec 2026)

**Backend:**
1. B28b (the request-size limit, a security fix before outside demos), with B33 alongside (the small additions).
2. B34, polls.
3. B35, Telegram sign-in (the owner creates the bot).
4. B32, the close and cancel on the socket.

Each task starts on the owner's go.

**drop-frontend:**
- Lane A: F77 → F78 → F80 on today's contract, then the kits row and launch mode after B33, then F81 (the vote) after
  B34.
- Lane B: F79 (the phone sheet) → F76, then F82 (Telegram) after B35.

**drop-frontend's view on B35:**
- (a) number matching: 2 digits on the sheet, pick from 3 in the bot.
- (b) one SMS code the first time Telegram links to an existing account.

Both are in the B35 spec.

## Proposed order (for step 3, superseded by the agreed order above)

- **A: on today's contract.** The sign-in sheet over phone code; the signed-in Home (Next up, Get started, Your
  drops, Starting soon, Recent winners); the guest Home's lists and winners; a hero built in the app from those
  lists.
- **B: small backend tasks.** Kits, launch mode, then the hero's admin order if wanted.
- **C: after the owner's calls.** The reminder bell, polls, Telegram, the starter drop, guests on the socket.
  telebirr one-tap stays in phase 2.

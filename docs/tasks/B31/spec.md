# B31 — Lighter client load: the bell without a poll, shared public reads

**Status:** proposed 3 Dec 2026 by /pm. Source: drop-frontend's cost proposals (F57's API audit: 70 calls in 8½
minutes of browsing, about 65 in 8 minutes of a live drop for one player), sent after the owner told both PMs:
"We should not overload our backend server and increase cost. We should be very brave on it. If it is necessary
talk to our backend project manager." Its plan gate takes the recommended answers under the owner's standing
approval (27 Nov 2026), except item 3's privacy point, which goes to security-privacy and, if it weakens a
protection, to the owner.
Plan auto-approved under the owner's standing approval (3 Dec 2026): D4 keeps "an opt-out hides it at once", so
nothing went to the owner. Done: merged into main `589980a` (3 Dec 2026): the bell never polls; the anonymous 200s of
the drop lists, a drop, by-code, `/winners` and a result are shared (`public, max-age=0, s-maxage=` 5 / 10 / 30 s,
`Vary: Authorization, Origin`) and kept per process by a bounded single-flight cache; a body that shows a mask or a
photo is never shared. Contract 0.13.35 (answers drop-frontend's 024), no migration. make gate and make perf
AB=main owed (BACKLOG §3).
**Depends on:** none. Answers drop-frontend's contract request **024** (`docs/contract-requests/024-bell-on-return-and-
shared-public-reads.md` in drop-frontend, their `c9df15ca`, proposed 3 Dec 2026): A the bell on return (they use 30 s
away) and after the user's own actions, never on an interval; B `public, max-age=0, s-maxage=N` + `Vary: Origin` on
the anonymous 200s of the drop lists, `/drops/{id}`, by-code, `/winners` (with `q`/`cursor`) and a final drop's
`/result`; C `isRegistered` points token-less clients to `/me/drops`; D the privacy note on the N-second lag. Until
024 is in the contract, their bell keeps the 60 s poll.
**Blocks:** drop-frontend's F57 in full (it does its own part either way).
**Read first:** CLAUDE.md, `contracts/openapi.yaml` (the Cache-Control rule near the top; `GET /me/notifications`'
"refetch on focus and every 60 s"; `GET /drops`, `/drops/{id}`, `/drops/by-code/{code}`, `/drops/{id}/result`,
`/winners`), `app/entrypoints/api.py` (`_cache_headers`, `_PUBLIC_DROP_READ`: anonymous drop reads already go out
without `no-store`, with `Vary: Authorization, Origin`; `/winners` and `/result` are always `no-store`),
`app/modules/client_config` (the one ETag in the API), `app/modules/drops/router.py`, `app/modules/results`,
`app/modules/winners`.

## What /pm weighed (3 Dec 2026)
1. **Bell poll → (b) taken.** The contract stops asking for a 60-second poll. Refetch the unread count on return to
   the app and after the user's own actions. Wins and money already go by SMS, and in the live room the socket's
   `you` tells an outbid at once. Cost: contract text only, no server change. It removes the one load that grows
   with users online (about 167 req/s at 10k users). (a), a per-user push, is possible later: the gateway already
   holds a `user:<id>` channel per socket for `you`. But it helps only while a socket is open, and keeping a socket
   open on every tab page costs gateway capacity. Not now. (c) still polls: not taken.
2. **Shared public reads → taken.** Reads that need no per-user field go without a token: the drop lists, detail
   and by-code (`isRegistered` comes from `/me/drops`), `/winners`, and an ended drop's `/result` (the viewer's own
   outcome comes from `closed`'s `winnerHandle` and the last `you`). The server sends explicit
   `Cache-Control: public, max-age=0, s-maxage=N` on those anonymous 200s instead of none. **Plan question:** N per
   route (5–10 s for lists and detail; longer for an ended drop's result, whose status still moves AWARDED →
   FULFILLED/FORFEITED). **Plan question:** whether Render puts a shared cache in front of the API. If it doesn't, add
   a small in-process cache of those anonymous bodies (a few seconds, bounded in size), so the saving holds without
   a CDN and the close's burst of result reads becomes one database read per drop.
3. **Privacy point (security-privacy review):** `/winners` carries `winnerPhoneMask` (opt-in) and
   `deliveryPhotoUrl` (while the winner consents). Today `no-store` makes an opt-out take effect at once. With
   s-maxage it takes up to N seconds; the contract already allows 60 s for a removed photo. Say it in the contract.
   If the reviewer calls it a weakened protection, ask the owner.
4. **ETag + 304 on `/me`, `/wallet`, `/me/drops`, `/me/notifications`, `/drops/{id}/me` → not taken now.** A 304
   saves only bytes unless the version is known without the reads. `GET /me` alone runs five reads (profile,
   limits, unread count, pending claim, stats), and a per-user version would need every writer in several modules
   to bump it. Revisit with measurements (BACKLOG §4).
5. **Richer `closed` → not taken now.** Item 2 makes an ended drop's result shared, and the viewer's own outcome
   is already on the client. Adding the winner's bids and spend to `closed` stays a BACKLOG row, for when
   measurements show the result read still matters.
6. **Dropped sockets:** B30 (in flight). Each reconnect costs a ticket and a resync; the free plan's part is the
   owner's upgrade.

## Scope
Items 1–3: contract text (the bell's refresh rule; the Cache-Control rule for the shared reads; the privacy
sentence), `_cache_headers` for the anonymous shared reads (and `/winners` / an ended drop's `/result`), the
in-process cache if the plan finds no shared cache in front, and tests: headers per route, with and without a
token, per status; a cached body never carries a per-user field; the cache is bounded.

## Not in scope
Items 4 and 5 (BACKLOG); the gateway (B30); any per-user field in a shared body.

## Gates
`make check` and the task's own tests. `app/entrypoints/api.py` is a perf path: `make perf AB=main` is owed at the
owner's word (BACKLOG §3). Reviews: contract-keeper, security-privacy (shared caches, item 3).
Contract: a patch, the next free version after 0.13.34 (B21j may take one first; one bump at a time).

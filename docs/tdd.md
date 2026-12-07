# DROP — Technical Design Document v1.0

Nov 18, 2026 · @Bereket · Companion to *DROP — PRD v2.0*

**Version 1.1 · 19 Nov 2026.** Updated after the design review of *DROP — telebirr mini-app screens* (Claude Design, 49 screens × 2 languages). See §0 for what changed.

**Version 1.2 · 19 Nov 2026.** Two decisions:

1. **Two separate repositories.** `drop-backend` (Python, FastAPI) owns the API, the WebSocket gateway, the engine, the workers and the `contracts/` folder. `drop-frontend` (Next.js) holds the telebirr mini-app and the admin console.
2. **Backend framework: FastAPI** (replaces NestJS everywhere in this doc). The bid path is limited by the PostgreSQL row lock, not by the framework, so raw speed doesn't decide the choice. FastAPI wins because Kelal Sport already uses it, so the ledger, outbox, module-boundary checks and the `/task` workflow can be reused. FastAPI also generates the OpenAPI contract that the frontend builds its typed client from.

**Version 1.3 · 22 Nov 2026.** One decision: **DROP never sends money to telebirr** (ADR-016). §2.3, §3.4, §4, §7, §10.3 and §11 are updated. Where an older section or task document still mentions returns or refunds to telebirr, this wins.

**Note · 26 Nov 2026 (B18a).** **Paid bids only** (O36, request 018, ADR-009's amendment): no free bid token is granted, spent or given back; `FREE_TOKENS_ENABLED` is locked OFF in the database (migration 0013). The `free_tokens` table (§4) stays for its history. Where §5.2 (the token pre-check and branch) or §5.3 (tokens restored on cancel) say otherwise, this wins.

**Version 1.4 · 3 Dec 2026 (B25a).** **No funding gate** (the owner's O6, ADR-020 §4, ADR-003's amendment): a drop starts at its `start_at` whatever its registrations, and an entry fee is refunded **only when the drop is cancelled**. A postponed drop (an admin's postpone, B25: it stays SCHEDULED at a later start) and a NO_WINNER drop refund nothing. POSTPONED is no longer produced; old drops the T−30 gate stopped keep it. Admin create, publish and a postpone's new start need the start 15 minutes away (30 before); registration only has to open before the start. *B25e (the owner, 4 Dec 2026):* the lead is a setting (`MIN_START_LEAD_S`), 15 minutes by default and never less in production; dev, test and staging may go down to 1 minute for test drops. §0 row 1, §3.2 and §5.3 are updated; where §4 (`min_registrations`), §11's tree or §13's B7 row still name the gate, this wins.

The mini-app is built as a **Next.js static export** (`output: 'export'`) and served as flat files to the telebirr WebView. That rules out dynamic route segments without `generateStaticParams`, cookies, rewrites, Server Actions and default image optimisation. So routes use query parameters (`/drop?code=…` since B19a; `/drop?id=…` before), and all data is fetched on the client. Sections 1.3 and 12 below are updated; each repo's kickoff pack (`KICKOFF.md`) has its own repository structure.

## 0. Changes in v1.1 (design review)

| # | Design decision | Tech impact | Sections |
| --- | --- | --- | --- |
| 1 | **Entry fee to join a drop** (ETB 10, paid from DROP balance, non-refundable unless the drop is cancelled; *v1.4:* a postpone refunds nothing, B25a). Max cost per drop = entry + 10 bids = **ETB 168**. | `drops.entry_fee_santim` (configurable, can be 0); the join is now a money transaction; new ledger types; cancel refunds entry fees (*v1.4:* postpone doesn't); entry fees count toward daily and monthly limits. | 3, 4, 5.5, 7 |
| 2 | **Tap-to-bid, locked until the server answers** (replaces press-and-hold). | One idempotency key per tap; button states drive the UI; `expectedBidNumber` kept. | 9 |
| 3 | **Practice drop** (A5): bots, no money, no prize, same rules. | Runs **only on the client** (`packages/practice`), reuses the clock maths from `packages/core`; a lint rule stops server code from importing it. | 9, 12 |
| 4 | **Prize claim by phone call** (E1 confirm details → E2 "we'll call you" → E3 status; G7 "couldn't reach you" after 2 attempts). | `prize_claims` + `claim_contact_attempts`; admin call queue; a "call me again" request. | 4, 7 |
| 5 | **Settings**: language, drop reminders, SMS reminders, "show my number to bidders". | User preference columns; locale is used for SMS too. | 4, 7 |
| 6 | **Masked phone in the live feed** ("+251 9•• ••• •42") or "Verified telebirr user · number hidden". | **Opt-in, default OFF** (the design mock defaults to ON, so change that). The mask is computed on the server; the full number never goes to other clients. | 6, 8 |
| 7 | ~~**Spectators**~~ (B21a, ADR-019 §3: no watching without paying). | A live ticket needs a session; a player's `sub` gets the room, anyone else's a LIVE or PAUSED drop's lobby (its clock and counts), a SCHEDULED drop's lifecycle messages, or an ended drop's snapshot. Bids from a non-player are `NOT_REGISTERED`. | 6 |
| 8 | **Live bar shows today's spend vs the daily limit** (C11 at ≥ 80%). | The private `you` event carries `todaySpent` and `dailyLimit`. | 6 |
| 9 | **Edge states G1–G7** (loading, empty + "turn on drop alerts", offline, payment failed, joining closed, on a break, unreachable). | New `newDropAlerts` preference; break end time in `/me`; error codes mapped to screens. | 7, 9 |
| 10 | **Share** button on drop detail. | Deep link into the mini-app drop page. | 7 |
| 11 | **No returns to telebirr** (v1.3, ADR-016). Refunds of drops and disputes go into the DROP balance. | No returns API, refund call or refund webhook. A payment over the cap waits, then is credited. Open top-ups reserve room. | 2.3, 3.4, 4, 7 |
| 12 | **A drop's time never goes back** (B15, ADR-002 amended). | A bid's time is the later of `clock_timestamp()` and the drop's last bid (its start before the first). A database clock that steps back can't put a later bid before an earlier one in the public log. | 5.1, 5.2, 8.1 |

**Gaps found in the design** (to fix in Claude Design before build):

- The Wallet (F1) must say that **top-ups can't be returned to telebirr** and show a *paid, waiting* payment (v1.3). It needs no return action.
- E1 lets the winner **edit their name**. The name must stay locked to the telebirr KYC name (it is checked against ID at handover); allow a different *contact phone* only. *Amended by O16 (the owner, 25 Nov 2026; B23d): still true for an account with a telebirr KYC name; an account made by phone has none, so it types the recipient's name at the claim and may change it until a delivery is agreed (`Claim.nameEditable`).*
- "Show my number" defaults to **ON**; it must default to **OFF**.
- Masking is inconsistent (Settings shows the last 3 digits, the feed shows the last 2). Use the last 2 everywhere. *Superseded by O15 (the owner, 25 Nov 2026; `docs/v2-joint-plan.md`): others see the last 2, only if the player opts in; your own screens show the last 3 (`Me.phoneMaskedOwn`, B22d).*
- PRD v2.0 says *joining is free*; the design charges ETB 10. This doc supports both (`entry_fee_santim` = 0 or 1000). Confirm the business decision and update the PRD.

## 1. Architecture overview

### 1.1 Design rules

1. **PostgreSQL is the only source of truth** for money, bids, clocks and winners. Redis is used only for fan-out and caching.
2. **The database clock decides.** Every deadline comparison uses `clock_timestamp()` inside the transaction, never an app server's clock.
3. **One serialized write path per drop.** Every bid and the close take the same row lock on the drop.
4. **Commit first, broadcast second**, via a transactional outbox.
5. **Everything that moves ETB is idempotent and append-only.**
6. **Feature flags are enforced in the backend**, and default to off.

### 1.2 Components

```
 telebirr super-app
  └─ DROP mini-app (H5, Preact/React + Vite)
        │ HTTPS (REST)          │ WSS (live)
        ▼                       ▼
  ┌──────────────────────────────────────────┐
  │  API service (NestJS)    Realtime gateway (NestJS + ws)  │
  │   auth, drops, bids,      subscribes Redis channels,     │
  │   wallet, admin           pushes to clients              │
  │         │                         ▲                      │
  │         ▼                         │                      │
  │  PostgreSQL 16 (primary + sync replica)                  │
  │   drops, bids, ledger, outbox ──► Outbox relay ──► Redis│
  │         ▲                                                │
  │  Drop engine worker (scheduler, closer, sweeper)          │
  │  Payments worker (telebirr orders, notify, reconcile)     │
  │  Notifier (telebirr push, SMS: AfroMessage)               │
  └──────────────────────────────────────────┘
  Admin console (Next.js, VPN/IP-allowlisted, 2FA)
```

The API service and the realtime gateway are one codebase deployed as two processes, so each can scale separately.

### 1.3 Stack

| Layer | Choice (v1.2) | Why |
| --- | --- | --- |
| Mini-app | Next.js (App Router, `output: 'export'`), React, TypeScript, Tailwind | Static files for the telebirr WebView; client-side data |
| Admin | Next.js (normal server build, behind VPN) | Internal tables and forms; can use server features |
| API client | `openapi-typescript` + `openapi-fetch` + TanStack Query, generated from the backend's OpenAPI | Typed client with a tiny runtime |
| Backend | Python 3.12, FastAPI, Pydantic v2, uvicorn | Same stack as Kelal Sport; OpenAPI generated from code |
| DB access | SQLAlchemy 2.0 Core (async) on asyncpg; raw SQL in the bid and join paths; Alembic migrations | Full control of `FOR UPDATE` locking |
| Realtime | Starlette WebSocket in a separate `gateway` process; Redis pub/sub fan-out | Scales separately from the REST API |
| Jobs | Engine = its own asyncio process (Postgres only); `arq` (Redis) for non-critical jobs | Clock-critical logic never depends on Redis |
| Tests | pytest, pytest-asyncio, Hypothesis (property tests), Testcontainers (Postgres + Redis) | Real DB in tests; property tests for invariants |
| Quality | uv, Ruff, mypy (strict), import-linter (module boundaries) | One fast `make check` |
| Observability | OpenTelemetry → Grafana/Tempo/Loki, Sentry | Traces of the bid path |

### 1.4 Hosting

Everything runs **in Ethiopia** (data localisation, Proc. 1321/2024): Ethio Telecom cloud or a local data centre. Launch footprint: 2× API, 2× gateway, 1× engine (plus a hot standby), Postgres primary plus a synchronous replica, 1× Redis plus a replica, and object storage for images. Everything sits behind a load balancer with TLS 1.2+ and a WAF.

## 2. Telebirr integration

> Exact endpoint names, field names and signing details must come from Ethio Telecom's developer portal (`developer.ethiotelecom.et`) and the onboarding pack for **mini-app** merchants. The flow below is the shape to build to; isolate it behind a `TelebirrAdapter` interface with a **mock implementation** so development isn't blocked on onboarding.

### 2.1 Login (a phone number and an SMS code; ADR-018, B16)

Phone login is the permanent way in, in production too (the owner, 25 Nov 2026; ADR-018 replaces "no OTP, no
password"). The SMS provider sits behind `SmsPort` (AfroMessage first, B16b).

1. `POST /v1/auth/otp/request {phone, channel: sms, locale}`: the backend normalises the Ethiopian mobile number
   (`+2519…` / `+2517…`), stores an HMAC of a fresh 6-digit code (5 minutes; a new code voids the last), and after
   the commit hands the SMS to `SmsPort`. The same 202 whether or not the number has an account; a repeat before
   `resendAvailableAt` (60 s) sends nothing. Caps per number and client network (5 an hour, 10 a day, rolling),
   per number (20 a day) and per client IP. No voice codes in phase 1.
2. `POST /v1/auth/otp/verify {phone, code}` with an Idempotency-Key (a UUIDv4): `SIGNED_IN` with a session for the
   account that holds the number, or `PROFILE_REQUIRED` with a sign-up token (15 minutes, single use, bound to the
   number) for a new one. The 3rd wrong try in a row locks the number for 10 minutes. A replay of a lost answer
   mints a fresh session and revokes the first (rule 5's exception), never re-sends a secret.
3. A new number signs up with `POST /v1/auth/signup` (B16c): a handle, the locale, the 18+ tick and the consent,
   in one transaction; the session it returns needs no consent screen.
4. The **DROP session**: a 15-min access JWT and a refresh token, both in the JSON body (no cookies: the app is a
   static export). The refresh token is single-use and slides 30 days; a session ends 90 days after its login at
   the latest (O34). Presenting a used token revokes the session (reuse detection), except one lost-answer retry
   within `REFRESH_RETRY_WINDOW_S` (30 s) of the rotation while its successor is unused (B16g, 0.13.37, ADR-018). `POST /v1/auth/logout` ends one; support ends every session of a user at once
   (`POST /v1/admin/users/{userId}/sessions/revoke`, B16d: a lost phone).
5. Until the current consent version is accepted, every write API answers `CONSENT_REQUIRED`, except a withdrawal
   (contract 0.13.0): a `PATCH /me/preferences` that only turns notices or the mask off (B22d) and B23c's photo
   consent `{show: false}`.

**telebirr login is phase 2** (after Ethio Telecom accepts the proposal): the mini-app's JS bridge returns an auth
code, `POST /v1/auth/telebirr {authCode}` exchanges it server-to-server for the open id, MSISDN, name and KYC
fields, and the backend finds the account by `telebirr_open_id`. How it links to an account made by phone is
decided after the demo (O11); until then it never reaches or changes one (ADR-018 Decision 1), and the telebirr
mock's sign-in is served only by dev and test builds.

### 2.2 Top-up

1. `POST /v1/wallet/topups {amount, idempotencyKey}` creates a `topup_orders` row (PENDING) and calls telebirr **create order** (merchant app id, short code, amount, `merch_order_id` = our order id, `notify_url`), signed with our RSA private key.
2. Telebirr returns the payload the mini-app needs to open the **payment sheet** through the JS bridge.
3. The user enters their PIN inside telebirr; DROP never sees it.
4. Telebirr calls `POST /v1/webhooks/telebirr/payment` (the **notify** callback). We **verify the signature** with telebirr's public key, store the raw body in `payment_events`, and in one transaction mark the order PAID and credit the ledger (or leave it WAITING, §2.3), idempotent on `merch_order_id`.
5. The client never decides success. After the sheet closes, it polls `GET /v1/wallet/topups/:id` and refreshes the balance.
6. **Reconciliation job:** query telebirr for orders that have been PENDING for more than 2 min (every minute, then every third minute until 24 h: ADR-015, which replaces the 5 minutes first written here); daily, reconcile against the settlement report. Any mismatch raises an alert and opens a finance case.

### 2.3 Money only comes in (v1.3)

DROP never sends money to telebirr (ADR-016): there is no return, refund call or payout. Refunds of drops and disputes go into the DROP balance.

- **Room:** a new top-up must fit `cap − balance − waiting payments − open top-ups`. An open top-up is PENDING and under 20 minutes old (15 payable, 5 for a lost notify).
- **A payment that doesn't fit when it arrives** (for example, a drop refund came in meanwhile) is PAID and `WAITING`: not credited, a finance case. The worker credits it, whole and once, when the balance has room.
- **Exceptions** are finance's, outside DROP, recorded by two admins as an `ADMIN_ADJUSTMENT` (B09f).
- **A refund telebirr makes from its own side** reaches us in settlement or as a signed notify, and opens a finance case. A payment it names that isn't credited yet is never credited afterwards, and takes up no room.

### 2.4 Push and SMS

Use telebirr mini-app notifications if offered to merchants; otherwise SMS through the SMS provider behind `SmsPort`: AfroMessage (ADR-018 Decision 2; B16b, `SMS_MODE=afromessage`). Every outbound message is logged, and opt-in is respected.

*B10:* every notice is a `notifications` row (kind, channel, status; no text and no number), queued in the transaction that causes it or by the worker, and sent by the worker outside any transaction. Reminders at T−15 min (push + SMS by the user's switches; B22c: the only one, O21, the T−1 min push waits for phase 2); results, refund notices, new-drop alerts (marketing: not 23:00–07:00 Addis, at most 3 a week) and the claim's "couldn't reach you". The worker reads the `drops` topic from the outbox table. Until telebirr answers about push (§11.4 Q3) no push is queued. *B16b:* SMS go out through AfroMessage, within a global hourly budget per kind (login codes, notices) the owner sets; production requires it, with the token and an approved sender name (`app/adapters/sms/README.md`). See `modules/notifications/README.md`.

*B22a:* the in-app inbox (`GET /me/notifications`, the bell's unread count) is its own table, `inbox_notifications` (migration 0019), written only by the worker from committed rows (until B22f, below): OUTBID (one row per drop, updated in place) from the drop's committed bids by seq, PRIZE_WAITING / WINNER_ANNOUNCED (the drop's players only) and DROP_CANCELLED (with the player's refund) with B10's result and cancel fan-outs. Kept 90 days; no phone number or mask in a row. See `modules/notifications/README.md`.

*B22c:* the T−15 reminder fan-out also writes DROP_STARTING `{startAt}` to each player's inbox. No nudge (the reminder, a new-drop alert, DROP_STARTING, OUTBID) reaches a player on a break or excluded: checked when queued or written and again when sent, whatever `SAFER_PLAY_ENABLED` says.

*B22f:* two inbox types are written in the transaction that causes them, not by the worker: CLAIM_UPDATE `{status}` (the winner's, one per change of the claim's status after the award, whoever made it: the winner, the call desk, the delivery, a forfeit) and DEMO_CREDIT `{amountSantim}` (sign-up's and an admin's demo credit; no drop). Each comes before its transaction's audit row (a claim's also before its key store) and holds no personal field; a replayed request or a second job run writes none.

## 3. Domain model and state machines

### 3.1 Entities

`User` ─< `Registration` >─ `Drop` ─< `Bid`; `Drop` ─ `Product`; `User` ─ `Wallet` ─< `LedgerEntry`; `User` ─< `FreeToken`; `Drop` ─ `Award` ─ `Fulfilment`; `User` ─ `Limits` / `Exclusion`; `TopupOrder` ─< `PaymentEvent`; `Outbox`; `AuditLog`.

### 3.2 Drop lifecycle

```
DRAFT ──publish──► SCHEDULED (registration open)
   SCHEDULED ──admin postpone (2 approvals)──► SCHEDULED (later start_at; v1.4: no funding gate, B25a)
   SCHEDULED ──start_at──► LIVE
   LIVE ──pause (2 approvals)──► PAUSED ──resume──► LIVE
   LIVE ──deadline reached──► CLOSED        (no safety stop since B26a: ADR-020)
   CLOSED ──has winner──► AWARDED ──claimed & delivered──► FULFILLED
   CLOSED ──no bids──► NO_WINNER
   AWARDED ──not claimed in 14 days──► FORFEITED
   SCHEDULED | LIVE | PAUSED ──cancel (2 approvals)──► CANCELLED (auto refund)
```

Transitions happen only in the drop engine or through admin commands, each in one transaction that writes an `audit_log` row and an outbox event.

*v1.1:* moving to `POSTPONED` or `CANCELLED` refunds every entry fee (`ENTRY_FEE_REFUND`) and marks registrations `REFUNDED`. After a postponement, users join again for the new time. `CANCELLED` also refunds every bid fee. *v1.4 (B25a, O6; ADR-020 §5):* only `CANCELLED` refunds (every entry fee and bid fee). An admin's postpone keeps the drop `SCHEDULED` at a later start: registrations and entry fees carry over and nothing is refunded; joining stays open. `POSTPONED` is no longer produced (old drops the T−30 gate stopped keep it, final). *v1.4 (B25d, migration 0024):* the database holds it: an `ENTRY_FEE_REFUND` or `DROP_CANCEL_REFUND` is refused unless the drop of the debit it gives back is `CANCELLED`, and SCHEDULED → POSTPONED is no transition. *V2 (B21a, ADR-019 §3):* only players watch a `LIVE` drop's room; anyone else sees its lobby (the card's clock and counts).

### 3.3 Bid outcome

A bid request is either **ACCEPTED** (row in `bids`, ledger debit or token use, clock reset) or **REJECTED** with a reason code. Both are recorded in `bid_attempts`; nothing partial is ever stored.

Reason codes: `NOT_LIVE`, `TOO_LATE`, `NOT_REGISTERED`, `ALREADY_LEADING`, `NO_BIDS_LEFT`, `INSUFFICIENT_FUNDS`, `LIMIT_REACHED`, `EXCLUDED`, `FEE_CHANGED`, `RATE_LIMITED`, `DUPLICATE`, `FLAG_OFF`.

Join reason codes (v1.1): `JOIN_CLOSED` (G5), `INSUFFICIENT_FUNDS` with `shortfallSantim` (A4b), `LIMIT_REACHED`, `ON_BREAK` (G6), `EXCLUDED`, `FLAG_OFF`, `ALREADY_JOINED` (idempotent: returns the existing registration with 200).

### 3.4 Wallet ledger entry types

`TOPUP_CREDIT`, `BID_DEBIT`, `DROP_CANCEL_REFUND`, `DISPUTE_REFUND`, `ADMIN_ADJUSTMENT`, `TEST_CREDIT` (test environment only).

v1.1 adds `ENTRY_FEE_DEBIT` and `ENTRY_FEE_REFUND`. Both count in `spend_counters`, so the daily and monthly limits cover entry fees as well as bids. The per-drop guardrail becomes **entry fee + ladder total ≤ ETB 200** (the default is 10 + 158 = 168).

## 4. Database schema

Conventions: UUIDv7 primary keys (time-ordered), `timestamptz` in UTC, money as **integer santim** (`BIGINT`, 1 ETB = 100 santim), and enums as `text` + `CHECK`. All money tables are append-only; the app role has no `UPDATE`/`DELETE` on them.

```sql
-- Users & identity
CREATE TABLE users (
  id uuid PRIMARY KEY,
  telebirr_open_id text UNIQUE NOT NULL,
  msisdn text NOT NULL,
  display_name text NOT NULL,           -- from KYC, private
  handle text UNIQUE NOT NULL,           -- public pseudonym e.g. Abel_77
  kyc_level smallint NOT NULL,
  dob date,
  status text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','SUSPENDED','CLOSED')),
  consent_version text, consent_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE user_limits (
  user_id uuid PRIMARY KEY REFERENCES users,
  daily_limit_santim bigint NOT NULL DEFAULT 30000,
  monthly_limit_santim bigint NOT NULL DEFAULT 200000,
  pending_daily_limit_santim bigint, pending_monthly_limit_santim bigint,
  pending_effective_at timestamptz,          -- raises wait 24h
  break_until timestamptz,                   -- take-a-break / self-exclusion
  excluded_until timestamptz
);

CREATE TABLE spend_counters (                  -- locked in the bid tx
  user_id uuid REFERENCES users,
  period text NOT NULL,                      -- 'D:2026-11-18' or 'M:2026-11' (Addis local)
  spent_santim bigint NOT NULL DEFAULT 0,
  PRIMARY KEY (user_id, period)
);

-- Products & drops
CREATE TABLE products (
  id uuid PRIMARY KEY, name text NOT NULL, specs jsonb NOT NULL,
  condition text NOT NULL, cost_santim bigint NOT NULL,
  reference_price_santim bigint, reference_evidence jsonb NOT NULL, -- quotes, dates, files
  stock int NOT NULL CHECK (stock >= 0), created_at timestamptz DEFAULT now()
);

CREATE TABLE drops (
  id uuid PRIMARY KEY,
  product_id uuid NOT NULL REFERENCES products,
  status text NOT NULL CHECK (status IN ('DRAFT','SCHEDULED','POSTPONED','LIVE','PAUSED',
          'CLOSED','AWARDED','NO_WINNER','FULFILLED','FORFEITED','CANCELLED')),
  registration_opens_at timestamptz NOT NULL,
  start_at timestamptz NOT NULL,
  fee_ladder_santim bigint[] NOT NULL,       -- e.g. {200,300,500,800,1000,1500,2000,2500,3000,4000}
  phases jsonb NOT NULL,                     -- [{"from_s":0,"reset_s":300,"kind":"WARMUP"},...]; kind (B26b) optional, never hashed
  max_duration_s int NOT NULL DEFAULT 10800, -- unused since 0016 (B26a, ADR-020): no hard stop
  min_registrations int NOT NULL,
  started_at timestamptz, deadline_at timestamptz,
  paused_at timestamptz, paused_total_s int NOT NULL DEFAULT 0,
  last_seq bigint NOT NULL DEFAULT 0,
  leader_user_id uuid REFERENCES users,
  last_bid_hash bytea,                       -- head of fairness hash chain
  closed_at timestamptz,
  version int NOT NULL DEFAULT 0,
  CHECK (array_length(fee_ladder_santim,1) BETWEEN 1 AND 10)
);
CREATE INDEX ON drops (status, start_at);
CREATE INDEX ON drops (status, deadline_at) WHERE status = 'LIVE';

CREATE TABLE registrations (
  drop_id uuid REFERENCES drops, user_id uuid REFERENCES users,
  registered_at timestamptz NOT NULL DEFAULT now(),
  bids_used smallint NOT NULL DEFAULT 0 CHECK (bids_used BETWEEN 0 AND 10),
  spent_santim bigint NOT NULL DEFAULT 0,
  PRIMARY KEY (drop_id, user_id)
);
CREATE INDEX registrations_user_drop_idx ON registrations (user_id, drop_id);  -- 0021 (B22e): My drops, Me's stats

-- Bids (accepted only) and attempts (everything)
CREATE TABLE bids (
  id uuid PRIMARY KEY,
  drop_id uuid NOT NULL REFERENCES drops,
  seq bigint NOT NULL,
  user_id uuid NOT NULL REFERENCES users,
  bid_number smallint NOT NULL CHECK (bid_number BETWEEN 1 AND 10),
  fee_santim bigint NOT NULL,
  paid_with text NOT NULL CHECK (paid_with IN ('BALANCE','FREE_TOKEN')),
  ledger_entry_id uuid REFERENCES ledger_entries,
  free_token_id uuid REFERENCES free_tokens,
  accepted_at timestamptz NOT NULL,          -- clock_timestamp() in tx
  deadline_after timestamptz NOT NULL,
  prev_hash bytea NOT NULL, hash bytea NOT NULL,
  UNIQUE (drop_id, seq),
  UNIQUE (drop_id, user_id, bid_number),
  CHECK ((paid_with='BALANCE') = (ledger_entry_id IS NOT NULL))
);

CREATE TABLE bid_attempts (
  id uuid PRIMARY KEY, drop_id uuid, user_id uuid,
  idempotency_key text NOT NULL, expected_bid_number smallint,
  outcome text NOT NULL, reason text, bid_id uuid,
  received_at timestamptz NOT NULL, decided_at timestamptz NOT NULL,
  client_meta jsonb,
  UNIQUE (user_id, idempotency_key)
);

-- Wallet
CREATE TABLE wallets (
  user_id uuid PRIMARY KEY REFERENCES users,
  balance_santim bigint NOT NULL DEFAULT 0 CHECK (balance_santim >= 0 AND balance_santim <= 100000),
  version int NOT NULL DEFAULT 0
);

CREATE TABLE ledger_entries (
  id uuid PRIMARY KEY,
  user_id uuid NOT NULL REFERENCES users,
  type text NOT NULL,
  amount_santim bigint NOT NULL,             -- signed
  balance_before_santim bigint NOT NULL,
  balance_after_santim bigint NOT NULL,
  ref_type text NOT NULL, ref_id uuid NOT NULL,   -- TOPUP_ORDER | BID | DROP | DISPUTE | ADMIN
  idempotency_key text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  UNIQUE (user_id, idempotency_key),
  CHECK (balance_after_santim = balance_before_santim + amount_santim)
);

CREATE TABLE free_tokens (
  id uuid PRIMARY KEY, user_id uuid NOT NULL REFERENCES users,
  granted_at timestamptz NOT NULL, expires_at timestamptz NOT NULL,
  used_bid_id uuid, used_at timestamptz, voided_reason text
);
CREATE INDEX ON free_tokens (user_id) WHERE used_at IS NULL AND voided_reason IS NULL;

-- Telebirr
CREATE TABLE topup_orders (
  id uuid PRIMARY KEY, user_id uuid NOT NULL REFERENCES users,
  amount_santim bigint NOT NULL CHECK (amount_santim > 0),
  status text NOT NULL CHECK (status IN ('PENDING','PAID','FAILED','EXPIRED')),
  telebirr_trade_no text UNIQUE, refunded_santim bigint NOT NULL DEFAULT 0, -- always 0 since v1.3
  credit_outcome text CHECK (credit_outcome IN ('CREDITED','WAITING')),     -- set when PAID (§2.3)
  created_at timestamptz NOT NULL DEFAULT now(), paid_at timestamptz
);

CREATE TABLE payment_events (
  id uuid PRIMARY KEY, source text NOT NULL, raw_body jsonb NOT NULL,
  signature_valid boolean NOT NULL, merch_order_id uuid,
  received_at timestamptz NOT NULL DEFAULT now()
);

-- Awards, fulfilment, audit, outbox
CREATE TABLE awards (
  drop_id uuid PRIMARY KEY REFERENCES drops,
  winner_user_id uuid NOT NULL REFERENCES users,
  winning_bid_id uuid NOT NULL REFERENCES bids,
  closed_at timestamptz NOT NULL,
  claim_deadline timestamptz NOT NULL,
  fulfilment_status text NOT NULL DEFAULT 'UNCLAIMED',
  delivery jsonb, proof jsonb,
  show_delivery_photo boolean NOT NULL DEFAULT false,  -- 0022 (B23c, O24): the winner's photo consent, any time
  public_photo_url text  -- 0022: the call desk's publishable photo (DELIVERED; FULFILLED only; set once; hidden
                         -- from drop_readonly); never the ID check's; published by B23f (re-encoded, no metadata)
);

CREATE TABLE audit_log (
  id bigserial PRIMARY KEY, actor_type text, actor_id uuid, action text,
  entity text, entity_id uuid, data jsonb, ip inet,
  at timestamptz NOT NULL DEFAULT clock_timestamp(),
  prev_hash bytea, hash bytea NOT NULL
);

CREATE TABLE outbox (
  id bigserial PRIMARY KEY, topic text NOT NULL, payload jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(), published_at timestamptz
);

CREATE TABLE feature_flags (
  key text PRIMARY KEY, enabled boolean NOT NULL DEFAULT false,
  clearance_ref text, approved_by uuid[], changed_at timestamptz
);
```

**Invariants checked nightly** (alert on any violation): the sum of each user's ledger equals their wallet balance; `registrations.bids_used` equals the count of their bids; `awards.winning_bid_id` is the bid with `max(seq)` in that drop; every `BID_DEBIT` has exactly one bid; and the hash chain verifies.

*Notes:* `ledger_entries`, `bids`, `bid_attempts`, `payment_events` and `audit_log` are insert-only for the app role. `wallets`, `registrations`, `spend_counters` and `drops` are **projections** updated in the same transaction as their source rows. In migrations, create `ledger_entries` and `free_tokens` before `bids`.

### 4.1 Schema additions (v1.1)

```sql
ALTER TABLE drops ADD COLUMN entry_fee_santim bigint NOT NULL DEFAULT 0
  CHECK (entry_fee_santim BETWEEN 0 AND 5000);           -- ETB 0–50; default config 1000 = ETB 10

ALTER TABLE registrations
  ADD COLUMN entry_fee_santim bigint NOT NULL DEFAULT 0,
  ADD COLUMN entry_ledger_entry_id uuid REFERENCES ledger_entries,
  ADD COLUMN status text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','REFUNDED')),
  ADD CONSTRAINT entry_paid CHECK ((entry_fee_santim = 0) = (entry_ledger_entry_id IS NULL));

ALTER TABLE users
  ADD COLUMN locale text NOT NULL DEFAULT 'am' CHECK (locale IN ('am','en','om')),
  ADD COLUMN show_masked_phone boolean NOT NULL DEFAULT false,   -- opt-in
  ADD COLUMN reminders_enabled boolean NOT NULL DEFAULT true,
  ADD COLUMN sms_reminders boolean NOT NULL DEFAULT true,     -- 0021 (B22e, O14): sign-up sets it; no backfill
  ADD COLUMN new_drop_alerts boolean NOT NULL DEFAULT false,
  ADD COLUMN home_checklist_hidden boolean NOT NULL DEFAULT false;  -- 0021 (B22e): Home's checklist closed

ALTER TABLE products ADD COLUMN retailer_reference text;      -- "Sold in Addis at …"

CREATE TABLE prize_claims (
  drop_id uuid PRIMARY KEY REFERENCES awards(drop_id),
  recipient_name text NOT NULL,          -- copied from telebirr KYC, not editable (O16, B23d: an account made
                                         -- by phone types it, editable until DELIVERY_AGREED; 0017)
  contact_phone text NOT NULL,           -- may differ from the telebirr MSISDN
  status text NOT NULL CHECK (status IN ('DETAILS_CONFIRMED','CALLING','UNREACHABLE',
        'CALLBACK_REQUESTED','DELIVERY_AGREED','OUT_FOR_DELIVERY','DELIVERED','FORFEITED')),
  agreed_slot jsonb,                     -- time + place agreed on the call
  delivered_at timestamptz, proof jsonb, -- photo, ID check, agent
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE claim_contact_attempts (
  id uuid PRIMARY KEY,
  drop_id uuid NOT NULL REFERENCES prize_claims,
  agent_id uuid NOT NULL,
  attempted_at timestamptz NOT NULL DEFAULT now(),
  outcome text NOT NULL CHECK (outcome IN ('REACHED','NO_ANSWER','BUSY','WRONG_NUMBER')),
  note text
);
```

Claim rule: after **2 attempts with no answer** (at least 2 h apart), the status becomes `UNREACHABLE` and the winner sees G7 and gets an SMS. "Call me again" sets `CALLBACK_REQUESTED`. The 14-day claim deadline still applies, and every status change goes to `audit_log`.

*B10 (migration 0011, plan D1–D3, D13):* NO_ANSWERs count within a round of calls (since the details were confirmed or the last "call me again") after its last REACHED; BUSY doesn't count; WRONG_NUMBER makes the claim UNREACHABLE at once. The SMS goes to the account's own number, once a round. At the deadline only an UNCLAIMED or UNREACHABLE award is forfeited; a winner waiting for our call is shown as overdue to Ops. `awards.fulfilment_status` is UNCLAIMED → CLAIMED → FULFILLED, or FORFEITED, in step with the claim and the drop. The contact phone is deleted by setting it to NULL (with the agreed place) 90 days after the claim ended, delivered or forfeited; the row, the proof and the attempts stay. Triggers refuse any other change, and the read-only role can't read the phone or the place.

*B19a (migration 0015, contract 0.13.7):* every drop has a public **code**, `drops.code` = `DR-` + 5 Crockford base32
characters (`0-9A-HJKMNP-TV-Z`), NOT NULL and UNIQUE. The database gives it on insert (`DEFAULT drop_code()`: 25
random bits from `gen_random_uuid()`, drawn again while taken), DRAFT included, and a trigger (`BEFORE UPDATE OF
code`) refuses any change, so no bid's or engine's UPDATE ever runs it. `GET /drops/by-code/{code}` reads it in
any case, with or without `DR-`, O as 0 and I or L as 1 (`app/core/drop_codes.py`), and every link uses
`/drop?code=` (since B23e a share link opens the share page `https://<share host>/d/<code>` first, §7). `products.category` (PHONE | TV | APPLIANCE | AIRTIME | OTHER, NOT NULL, default OTHER) and
`products.image_small` / `image_medium` (nullable https URLs: request 012's 160 px and 720 px WebP sizes, set in
the catalogue) are served on `Product` and `DropSummary.product`. B33 (migration 0025): `products.kind` (PRODUCT |
KIT, NOT NULL, default PRODUCT) and `products.items` (jsonb `[{qty, name}]`, NOT NULL, default `[]`: none for a
PRODUCT, 2–12 for a KIT, qty 1–99), served on both too; a business kit is one prize, won whole, with the same rules,
money and clock as any drop. `products.category` adds GAMING, BARBER, CAFE, JUICE and TAILORING. B36 (migration 0028,
contract 0.13.45): the prize content on `products`, written once by admin create and read by every drop of the prize:
`description` (≤ 600, up to 3 line breaks), `key_facts` (0–4), `highlights` (0–4, PRODUCT only), `business_ideas`
(0–3, KIT only), `images_small` (none or one per image), kit items' `note`, `valueSantim` (all or none, adding up to
`reference_price_santim`) and `imageSmall`, and `spec_order` (the admin's key order of `specs`, which jsonb doesn't
keep; NULL for a product made before 0028). `DropDetail.joinedLastHour` counts the drop's ACTIVE registrations with
`registered_at` in the 60 minutes up to the read's database clock: a bare count, no joiner named.

## 5. Auction engine

### 5.1 Clock maths

```ts
// elapsed time excludes paused time
elapsed_s   = (now - started_at) - paused_total_s
reset_s     = phases.findLast(p => elapsed_s >= p.from_s).reset_s

// on an accepted bid (no hard stop since B26a: ADR-020, O4):
new_deadline = max(current_deadline, now + reset_s)
```

`max(current_deadline, …)` guarantees that **a bid never shortens the clock**, even right after a phase change. There is no safety stop (ADR-020): the default phases end in "Last call" (0:10 from 60 min), and every drop still ends because each player has at most 10 bids and each bid or resume moves the deadline to at most that moment plus the longest reset: a bound in bids, not time, which each late joiner raises (ADR-019, ADR-020 §3; B12a's drop-length alert watches it). `now` is always `clock_timestamp()` inside the transaction; for a bid it is never earlier than the drop's time floor: `now = max(clock_timestamp(), drops.time_floor_at)`, where the floor is the time of the drop's latest start, bid, pause or resume, read with the drop lock (B15, B21f, ADR-002). The floor is never below the last bid's `accepted_at`, and a resume moves it, so a step back of the database clock never takes a bid (or a pause) back across a resume.

### 5.2 Bid transaction (the hot path)

`POST /v1/drops/:id/bids {expectedBidNumber, useFreeToken, idempotencyKey}`

Lock order is always **drop → registration → wallet → spend\_counters**. This prevents deadlocks.

```sql
BEGIN;  -- READ COMMITTED is enough: every row we decide on is locked
-- 0. idempotency: if bid_attempts(user_id, key) exists → return stored outcome
SELECT * FROM drops WHERE id = $drop FOR UPDATE;               -- serialises the drop
  -- check: status = 'LIVE'                         else NOT_LIVE
  -- check: clock_timestamp() < deadline_at         else TOO_LATE
  -- check: leader_user_id <> $user                 else ALREADY_LEADING
SELECT * FROM registrations WHERE drop_id=$drop AND user_id=$user FOR UPDATE;
  -- exists                                         else NOT_REGISTERED
  -- bid_no := bids_used + 1 ; bid_no <= 10         else NO_BIDS_LEFT
  -- bid_no = $expectedBidNumber                    else FEE_CHANGED (UI showed a stale fee)
  -- fee := fee_ladder_santim[bid_no]
-- limits / exclusion check (user_limits)           else EXCLUDED / ON_BREAK / LIMIT_REACHED
--   (SAFER_PLAY_ENABLED off, §11.2: EXCLUDED only; spend still counted, never LIMIT_REACHED)
IF use free token:
  UPDATE free_tokens SET used_at=clock_timestamp(), used_bid_id=$bidId
   WHERE id = (SELECT id FROM free_tokens WHERE user_id=$user AND used_at IS NULL
               AND voided_reason IS NULL AND expires_at > now()
               ORDER BY expires_at LIMIT 1 FOR UPDATE SKIP LOCKED)
   RETURNING id;                                    -- none → fall back to balance
ELSE:
  SELECT balance_santim FROM wallets WHERE user_id=$user FOR UPDATE NOWAIT;  -- >= fee else INSUFFICIENT_FUNDS
    -- busy: roll back (the drop is free), try again twice, then 503 (ADR-015, B09c: never wait holding the drop)
    -- each retry first counts against the per-user bid limit; refused → that 503 at once (B09l)
  INSERT INTO spend_counters ... ON CONFLICT DO UPDATE ... RETURNING spent_santim;  -- <= limits else LIMIT_REACHED (§11.2)
  INSERT INTO ledger_entries (type='BID_DEBIT', amount=-fee, before, after, ref=bid) ...;
  UPDATE wallets SET balance_santim = balance_santim - fee, version = version + 1 ...;
-- accept
seq := drops.last_seq + 1
hash := sha256(drops.last_bid_hash || canonical(drop_id, seq, user_handle, bid_no, accepted_at))
INSERT INTO bids (... seq, accepted_at = now, deadline_after = new_deadline, prev_hash, hash);  -- now = max(clock_timestamp(), drops.time_floor_at), the floor read with the drop lock (B15, B21f)
UPDATE registrations SET bids_used = bid_no, spent_santim = spent_santim + fee ...;
UPDATE drops SET last_seq = seq, leader_user_id = $user, deadline_at = new_deadline,
                 last_bid_hash = hash, time_floor_at = now, version = version + 1
 WHERE id = $drop AND deadline_at <= new_deadline AND time_floor_at <= now;  -- B21f: neither moves back
INSERT INTO bid_attempts (... outcome='ACCEPTED', bid_id ...);
INSERT INTO outbox (topic='drop.'||$drop, payload = bid.accepted event);
COMMIT;
```

Rejections write a `bid_attempts` row (in its own small transaction) and return `409` with the reason code. Keep this transaction under **5 ms**: no network calls, no logging I/O inside it. A single hot drop row in PostgreSQL handles several hundred of these transactions per second, well above the launch target (§10).

**Before the transaction** (cheap rejections that never touch the lock): JWT valid, flag `PAID_BIDDING_ENABLED` (or `FREE_TOKENS_ENABLED` for token bids), Redis rate limit (one bid per user per drop per 700 ms), drop is LIVE in cache.

### 5.3 Drop engine (scheduler, closer, sweeper)

One active engine process; a standby takes over through a Postgres **advisory lock** (`pg_try_advisory_lock(42)`). Every action is **idempotent and re-checks state under `FOR UPDATE`**, so two engines running at once is still safe.

- ~~**Funding gate (T−30 min)**~~ *v1.4 (B25a, O6):* no funding gate. A drop starts at `start_at` whatever its registrations (`min_registrations` decides nothing); an admin postpones it by hand (two approvals) and only a cancel refunds.
- **Start (`start_at`):** `SCHEDULED → LIVE`, `started_at = clock_timestamp()`, `deadline_at = started_at + phases[0].reset_s`, outbox `drop.started`.
- **Closer:** keeps an in-memory timer per LIVE drop, set to `deadline_at + 50 ms`, updated from outbox events. When it fires:

```sql
BEGIN;
SELECT * FROM drops WHERE id=$d FOR UPDATE;
IF status='LIVE' AND clock_timestamp() >= deadline_at THEN
   UPDATE drops SET status='CLOSED', closed_at=deadline_at;
   IF last_seq = 0 THEN status → 'NO_WINNER'
   ELSE INSERT INTO awards (winner = leader_user_id, winning_bid = bid with seq=last_seq,
                             claim_deadline = closed_at + 14 days); status → 'AWARDED'
   INSERT outbox drop.closed + drop.result; INSERT audit_log;
ELSE  -- a bid extended the clock in the meantime
   reschedule timer to new deadline_at
COMMIT;
```

Because bids lock the same row and check `clock_timestamp() < deadline_at`, **a bid and the closer can never both succeed**. Whichever gets the lock first decides.

- **Sweeper (every 1 s):** `SELECT id FROM drops WHERE status='LIVE' AND deadline_at <= clock_timestamp()` closes any drop the closer missed, for example after a crash. This is the restart-recovery path: on boot the engine runs the sweeper first, then rebuilds its timers.
- **Pause/resume (admin, two approvals):** pause sets `paused_at` and status `PAUSED` (bids are rejected). Resume adds `now − paused_at` to `paused_total_s` and sets `deadline_at = now + max(remaining_at_pause, current reset_s)`, so nobody loses time (uncapped: no hard stop since B26a, ADR-020).
- **Cancel:** in one transaction, `CANCELLED` plus a `DROP_CANCEL_REFUND` ledger entry for every `BID_DEBIT` of that drop, and free tokens restored with a 30-day expiry. Refunds are idempotent per (drop, bid).

### 5.4 Outbox relay

A tiny loop: `SELECT … FROM outbox WHERE published_at IS NULL ORDER BY id LIMIT 500 FOR UPDATE SKIP LOCKED` → `PUBLISH` to Redis channel `drop:{id}` (and `user:{id}` for private events) → set `published_at`. Delivery is at-least-once, and clients dedupe on `seq`.

*B31a:* the `drops` channel carries a drop's lifecycle (publish, postpone as `drop.rescheduled`, start, pause, resume, cancel, close; never a bid or a join). The notifications worker reads it from the table (B10); each public API process subscribes to it in Redis and ends its shared-read cache's drop copies on every message and on every confirmed (re)subscription, so an admin's or the engine's change reaches the anonymous drop reads within the relay's lag (about a second; up to their 5 s while the subscription is down). Contract 0.13.38.

### 5.5 Join transaction (v1.1, entry fee; B20a: join while live; B20b: the entry-fee tick)

`POST /v1/drops/:id/registrations` with an `Idempotency-Key` header. **Joining is open until the end** (ADR-019,
O3): SCHEDULED from `registration_opens_at` (also past `start_at` until the engine starts the drop) and LIVE before
`deadline_at`; closed while PAUSED, CANCELLED or over (`core.schedule.join_open`, served as `joinOpen`). One try:

```sql
BEGIN;
SELECT pg_try_advisory_xact_lock(<drop, user>);  -- false: another join of this user to this drop runs → 503 (B09l)
SELECT pg_advisory_xact_lock(<user, key>);    -- one key on two drops runs one after the other (B05)
  -- the stored response for this key, if any → return it
SELECT … FROM registrations WHERE drop_id=$d AND user_id=$u;  -- ACTIVE → 200 ALREADY_JOINED; REFUNDED → JOIN_CLOSED
SELECT … , clock_timestamp() FROM drops WHERE id=$d;  -- no lock: paid entry, flag off → FLAG_OFF; closed → JOIN_CLOSED
SELECT entry_fee_ack_at IS NOT NULL FROM users WHERE id=$u;  -- no lock (B20b): the account's tick, set once
  -- not ticked, no {acknowledgeNonRefundable: true}: exclusion / break (unlocked) else ENTRY_FEE_ACK_REQUIRED
  -- (free too), answered without the drop lock: a join sure to fail never queues on the drop row
SELECT * FROM drops WHERE id=$d FOR SHARE;    -- before start_at: conflicts with the engine's FOR UPDATE at start
SELECT * FROM drops WHERE id=$d FOR UPDATE;   -- from start_at on (B20a D1): queues in turn with bids, close, start
  -- the clock after the lock (FOR UPDATE: bid_now with the last bid, and the user's row FOR KEY SHARE NOWAIT)
  -- join_open(status, opens_at, deadline_at, now)                else JOIN_CLOSED (O31: lost to the close)
  -- user_limits exclusion / break                                else EXCLUDED / ON_BREAK (off: EXCLUDED only, §11.2)
INSERT INTO registrations (drop_id, user_id, registered_at) VALUES ($d, $u, now)
  ON CONFLICT DO NOTHING RETURNING registered_at;   -- none → ALREADY_JOINED (200, return existing)
IF not ticked:  -- B20b: with this registration, at its time; rolled back by any later refusal
  WITH u AS (SELECT id FROM users WHERE id=$u AND entry_fee_ack_at IS NULL FOR NO KEY UPDATE NOWAIT)
  UPDATE users SET entry_fee_ack_at = now FROM u WHERE users.id = u.id;  -- a held row: the try is busy (retried)
IF drops.entry_fee_santim > 0:
  SELECT balance_santim FROM wallets WHERE user_id=$u FOR UPDATE;   -- < fee → INSUFFICIENT_FUNDS + shortfall
    -- FOR SHARE: waits a true 50 ms in all (statement_timeout), then 503 (ADR-015, B09c)
    -- FOR UPDATE: NOWAIT; a miss rolls the try back (the drop is free), two retries after 20 and 50 ms, then 503
  upsert spend_counters (day, month) … RETURNING spent;              -- over limit → LIMIT_REACHED (not while off, §11.2)
  INSERT INTO ledger_entries (type='ENTRY_FEE_DEBIT', amount=-fee, ref=registration);
  UPDATE wallets SET balance_santim = balance_santim - fee;
  UPDATE registrations SET entry_fee_santim = fee, entry_ledger_entry_id = <ledger id>;
INSERT INTO outbox (topic='drop.'||$d, payload = {type:'registered', seq: last_seq, registeredCount});
COMMIT;
```

The lock order is the same as for bids: drop → registration → wallet → spend counters; the user's row is only ever
taken NOWAIT under the drop (B20a's KEY SHARE, B20b's tick, once per account). Why the lock mode switches
at the start time (B20a, ADR-012's amendment): Postgres grants a new `FOR SHARE` ahead of a waiting `FOR UPDATE`,
so share-locking joins while the drop runs could keep every bid, the close and the start waiting for as long as
they kept coming; before the start nothing that bids or closes waits on the row.

**Leaving:** `DELETE …/registrations` is allowed only before the start **and only when no entry fee was paid** ("entry fee is non-refundable once paid").

**Low balance (A4b):** the client opens top-up for the shortfall (rounded up to a preset), and after the top-up is confirmed it calls join again with the **same** idempotency key, so the user can never be charged twice. If registration has closed in the meantime, the money stays in the balance and the user sees G5.

## 6. Real-time protocol

**Endpoint:** `wss://api.drop.et/v1/live?token=<short-lived ws ticket>`. The ticket comes from `POST /v1/live/ticket`, expires after 60 s and can be used once. *V2 (B21a, ADR-019 §3):* the ticket needs a session. A `sub` gives a player (registered in the drop) the room below; anyone else gets a LIVE or PAUSED drop's `lobby` and then `lobby.tick` (at most one a second, only on a change) and lifecycle messages, a SCHEDULED drop's lifecycle messages only (then a `lobby` after `started`), or an ended drop's snapshot. `contracts/ws-events.schema.json` is the source of truth.

### 6.1 Client → server

| Message | Payload | Notes |
| --- | --- | --- |
| `sub` | `{dropId}` | Join the drop channel; the server replies with a `snapshot` |
| `ping` | `{t0}` | Every 5 s; used for time sync |

Bids are **not** sent over the socket. They go through `POST /bids`, so idempotency, auth and status codes stay simple and testable.

### 6.2 Server → client

| Event | Payload (all include `dropId`, `seq`, `serverTime`) |
| --- | --- |
| `snapshot` | status, deadline, phase, nextPhaseAt, resetSeconds, bidCount, leaderHandle, last 20 bids, registeredCount, **you** {bidsUsed, spent, nextFee, balance, tokens, isLeader} |
| `bid` | seq, handle, at, deadline, leaderHandle, bidCount, phase |
| `phase.soon` | nextPhase, at, newResetSeconds |
| `paused` | reason, pausedAt (the drop's time: never before its last bid), remainingMs (the time left then; B21b) |
| `resumed` | deadline, pausedTotalMs |
| `closed` | closedAt, winnerHandle, totalBids, finalHash |
| `you` (private channel) | bidsUsed, spent, nextFee, balance, tokens, isLeader, limitWarnings |
| `pong` | `{t0, serverTime}` |

**Gap handling:** if the client sees `seq` jump by more than 1, it requests `sub` again and gets a fresh snapshot. The server is always right.

**Fan-out control:** under heavy load the gateway may coalesce `bid` events per drop to at most 5 per second per socket. It always sends the latest deadline and leader, and the full list is available in the bid log.

**v1.1 payload additions**

- `snapshot`: `entryFee`, `ladder` (array), `maxSpend` (entry + ladder), `registeredCount`, `isRegistered` (false only on an ended drop's snapshot for someone not in it, B21a: no bid bar).
- Each bid in `snapshot`/`bid`: `handle`, `seq`, `at`, and `phoneMask` **only if that bidder opted in**, otherwise `null` (the UI shows "Verified telebirr user · number hidden").
- `you`: adds `entryPaid`, `todaySpent`, `dailyLimit`, `monthSpent`, `monthlyLimit`, `breakUntil`. The client shows the C11 near-limit line at ≥ 80% and the C9c lock at 100%.
- `registered` event (before start): `registeredCount`, used on Home, Detail and the Waiting room.

### 6.3 Time sync

The client keeps `offset = serverTime − (t0 + rtt/2)` from the lowest-RTT pong of the last 5 and renders `remaining = deadline − (Date.now() + offset)`. This keeps the displayed clock within about ±150 ms of the server on typical mobile networks. The UI shows `0:00` and greys out the button at `remaining <= 0` and does not hide the server's decision: a bid sent at 0.2 s may still be rejected as `TOO_LATE`, and the UI explains why.

## 7. API specification (v1)

All JSON. Errors use `{code, message, details}`. Every POST that changes state needs an `Idempotency-Key` header.

### 7.1 User

| Method & path | Purpose |
| --- | --- |
| `POST /v1/auth/telebirr` | Exchange the telebirr auth code for a session |
| `POST /v1/auth/refresh` | Refresh the session |
| `POST /v1/me/consent` | Accept rules and terms (version) |
| `GET /v1/me` | Profile, handle, KYC level, limits, tokens |
| `PATCH /v1/me/handle` | Change the handle (B16e): O13's rule, once per 30 days, never while in a LIVE or PAUSED drop |
| `GET /v1/drops?status=live\|upcoming\|results` | Lists for the Home tabs |
| `GET /v1/drops/:id` | Detail: product, ladder, phases, rules, counts |
| `POST /v1/drops/:id/registrations` | Join (free) |
| `DELETE /v1/drops/:id/registrations` | Leave (only before start) |
| `GET /v1/drops/:id/me` | My state in this drop (bids used, spent, next fee) |
| `POST /v1/drops/:id/bids` | `{expectedBidNumber, useFreeToken}` → `201 {bidId, seq, receiptAt, deadline}` or `409 {code}` |
| `GET /v1/drops/:id/bids?afterSeq=` | The bid log (paged): its players only while LIVE or PAUSED (401 / 403 `NOT_REGISTERED`), public before the start and once it ends (B21b, ADR-019 §4) |
| `GET /v1/drops/:id/result` | Winner handle, totals, final hash |
| `GET /v1/wallet` | Balance, tokens, limits usage |
| `GET /v1/wallet/ledger` | History (plain-language labels; B24: groups, references, `?group=` / `?q=`) |
| `POST /v1/wallet/topups` | `{amount}` → telebirr order payload |
| `GET /v1/wallet/topups/:id` | Poll status |
| `PUT /v1/me/limits` | Lower immediately; raises are queued for 24 h |
| `POST /v1/me/break` | `{duration: 24h\|7d\|30d\|6m}` |
| `POST /v1/awards/:dropId/claim` | Delivery or pickup details |
| `POST /v1/support/cases` | Dispute or problem report (with bid receipt ids) |
| `POST /v1/live/ticket` | WebSocket ticket |

**v1.1 endpoint changes**

| Method & path | Change |
| --- | --- |
| `POST /v1/drops/:id/registrations` | Now charges the entry fee (§5.5). `201 {registration, balanceAfter}`, or `409 {code, shortfallSantim?}` |
| `DELETE /v1/drops/:id/registrations` | Only when the entry fee is 0 and the drop hasn't started |
| `GET /v1/me` | Adds `breakUntil`, `limits`, `todaySpent`, `preferences` |
| `PATCH /v1/me/preferences` | `{locale, showMaskedPhone, remindersEnabled, smsReminders, newDropAlerts}` |
| `GET /v1/me/drops?tab=active\|finished` | *B22b (contract 0.13.24):* My drops, the caller's registrations in pages of 20: Active (SCHEDULED, LIVE, PAUSED; running first, then the soonest start), Finished (the rest, newest end first), with the player's figures, the leader's handle and the outcome (a refund, the claim's status). A read: a session, no consent, one snapshot |
| `POST /v1/awards/:dropId/claim` | `{contactPhone}`; the name comes from KYC → `DETAILS_CONFIRMED` (E1 → E2). B10: the three award routes answer 403 to anyone but the winner, also for a drop with no award |
| `GET /v1/awards/:dropId` | Claim status, attempts count, agreed slot (E3, G7) |
| `POST /v1/awards/:dropId/callback` | "Call me again" → `CALLBACK_REQUESTED` |
| `GET /v1/drops/:id/share` | `{url, text}`: the share link, plus share text in the user's locale. *B23e (contract 0.13.14):* the link is the share page `https://<share host>/d/<code>`, not the deep link |
| `GET https://<share host>/d/:code` | *B23e:* the share page (the API's `GET /v1/share/:code` behind the share host's ingress): a link-preview crawler (by `User-Agent`) gets Open Graph tags from the drop's state, English, nothing about the sharer (O25); anyone else a 302 to `https://<web host>/drop?code=`, without a database read; 200 and 302 cached 60 s at the share host |
| `GET /admin/v1/claims` | Call queue: winners waiting, callbacks, unreachable |
| `POST /admin/v1/claims/:dropId/attempts` | Log a call (`REACHED`, `NO_ANSWER`, `BUSY`, `WRONG_NUMBER`) |
| `PATCH /admin/v1/claims/:dropId` | Agreed slot, out for delivery, delivered (photo + ID check) |

The **practice drop has no API**: it runs entirely in the mini-app.

### 7.2 Webhooks

`POST /v1/webhooks/telebirr/payment` (the only webhook since v1.3): signature verification, raw storage, idempotent processing, and a 200 response only after commit. Replays of a finished message cost no database work, webhooks get a few slots of the pool, and only the plain spelling of the path reaches it (B09d, ADR-015).

### 7.3 Admin (RBAC, 2FA, IP allowlist)

`/admin/v1/products` CRUD · `/admin/v1/drops` (create, validate ladder and phases, publish) · `/admin/v1/drops/:id/{pause,resume,cancel}` (second approver required) · `/admin/v1/awards` (verify, ship, proof; replaced by the v1.1 `/admin/v1/claims` routes, B10) · `/admin/v1/users` (search, suspend) · `/admin/v1/ledger` (read; adjustments need a second approver) · `/admin/v1/flags` (two approvals plus a clearance reference) · `/admin/v1/reports/{drop,finance,compliance}` · `/admin/v1/audit`.

### 7.4 Public transparency

`GET /public/v1/drops/:id/log.csv` (handle, seq, server time, hash) and `GET /public/v1/hash/daily/:date` (the daily root hash). The CSV is published once the drop ends: 409 `INVALID_STATE` while it is SCHEDULED, LIVE or PAUSED, for everyone (B21b, ADR-019 §4); while it runs, its players read the paged bid log.

## 8. Fairness log, security and fraud controls

### 8.1 Verifiable bid log

- Each drop has its own hash chain: `hash_n = SHA-256(hash_{n-1} ‖ dropId ‖ seq ‖ handle ‖ bidNumber ‖ acceptedAt)`, where `hash_0 = SHA-256(dropId ‖ start_at ‖ ladder ‖ phases)`.
- `acceptedAt` never goes down along a drop's chain: a bid's time is the database clock, never earlier than the drop's previous bid (ADR-002, B15). After a step back of the database clock, bids carry the previous bid's millisecond until it catches up. A verifier checks `seq` order, the links, each hash, and that `acceptedAt` is non-decreasing.
- When a drop closes, the final hash is shown on the result screen and in the public log.
- Every day at 00:05, a root hash over all final hashes of the day's drops is published on the Fairness page (and optionally sent to Ethio Telecom by email), so it can't be rewritten later.
- An open-source verifier script lets anyone recompute the chain from the CSV.

### 8.2 Security

- TLS everywhere; HSTS; strict CORS limited to the mini-app origin; CSP.
- The telebirr private key and app secret are kept in a secrets manager or HSM, never in env files or git; keys are rotated yearly.
- JWTs are signed with ES256, 15-min access tokens, refresh tokens rotate and can be revoked.
- All admin access is over VPN or an IP allowlist with TOTP 2FA; every admin action is in a hash-chained `audit_log`.
- The database app role has `INSERT`-only on append-only tables. A separate migration role exists, and only the read-only role can reach reporting replicas.
- Inputs are validated on the server with class-validator / zod; amounts are never trusted from the client (the fee is always looked up server-side).
- Backups: point-in-time recovery, daily snapshots kept in-country, and a quarterly restore drill.
- A third-party penetration test before any paid flag is turned on.

**Phone privacy (v1.1).** Other users never receive a full MSISDN. `phoneMask` (`+251 9•• ••• •NN`, last 2 digits) is built on the server and only sent when `show_masked_phone = true` (opt-in, off by default, consent logged). The owner sees their own full number only on E1 and E2. Contact phones in `prize_claims` are visible to the Ops and Support roles only and are deleted 90 days after delivery. *B10:* the API returns the owner's own contact phone in every `Claim` (the screens decide where to show it, plan D6); a forfeited claim's phone is deleted 90 days after the forfeit too.

### 8.3 Fraud and abuse

| Threat | Control |
| --- | --- |
| Multiple accounts to get more than 10 bids | One account per phone number proved by an SMS code (ADR-018, `users_msisdn_uq`), and per telebirr KYC identity once phase 2's telebirr login links to accounts; device fingerprint plus MSISDN clustering; manual review queue |
| Phone login abuse (guessing codes, SMS pumping, locking a stranger out) | 6-digit codes that work once, 3 wrong tries lock the number for 10 min (O10); codes capped per number and client network with a floor, per-IP and per-IPv6-site limits; the sign-up token is single use, 15 min, hashed; a replay mints and revokes, never re-sends (ADR-018 "As built" 3–5) |
| A handle that impersonates, offends or leaks a number | The O13 rule (`core.handles.handle_reason`): one script per name, at most 5 digits in all (no phone number, even split by `_`), the owner's blocked words (empty for the demo), unique ignoring case; past bids keep the handle they were hashed with. A rename (B16e) follows the same rule, at most once per 30 days and never while the user is in a LIVE or PAUSED drop, so a live room's names never change mid-drop; reserved names, look-alikes and holding a freed handle come before launch (ADR-018) |
| Staff or insider bidding | Staff MSISDN/ID blocklist; monthly audit of winners against the staff and supplier list |
| Bots and scripted bidding | Rate limits, ws-ticket binding, signals such as press-and-hold duration and interaction cadence, anomaly scoring; suspension + refund review |
| Collusion (friends taking turns) | Allowed within the rules (each person is capped at 10 bids); monitor clusters for multi-accounting |
| Payment replay / fake callbacks | Signature check, `merch_order_id` idempotency, reconciliation with telebirr |
| Abuse of the support refund process | Refund only against receipt ids; disputes need logs |

## 9. Frontend architecture (mini-app)

- **Shell:** Vite + Preact/React + TypeScript, served as static files from an in-country CDN or Nginx and whitelisted with telebirr.
- **Routes ↔ design frames:**

  | Route | Frames |
  | --- | --- |
  | `/welcome` | A1 |
  | `/` (Home, tabs Live/Upcoming/Results) | A2, G1, G2 |
  | `/drop/:id` | A3, G5 |
  | `/drop/:id` join sheet | A4, A4b |
  | `/practice` | A5a–c |
  | `/drop/:id/wait` | B1 |
  | top-up sheet + telebirr hand-off | B2–B4, G4 |
  | `/drop/:id/live` | C1–C11, F7 |
  | `/drop/:id/result` | D1–D4 |
  | `/claim/:dropId` | E1–E3, G7 |
  | `/wallet` | F1 |
  | `/settings`, `/settings/how`, `/settings/fairness`, `/settings/limits`, `/settings/help` | F2–F6, G6 |
- **Bottom nav:** Drops · Wallet · Settings (the active item is an indigo pill). Every inner page has a back button.
- **Design tokens (from the Claude Design system):**
  - indigo `#1B1A3A` (text, nav), indigo-2 `#2C2B57`, mint `#22DDB0` (primary action), link `#067A5C`
  - paper `#F5F6FA`, surface `#EEF1F6`, line `#E3E5EE`, text-2 `#55557A`, tag `#FFE55C` (one use only)
  - phases: warm-up `#1FB66B`, heating `#F2C230`, hot `#F27A1A`, final `#D62F33`
  - status: leading `#1FB66B` on `#E3F7EC`, outbid `#F5A524` on `#FFF3DC`, offline `#8C8BA8`
  - type: Inter + Noto Sans Ethiopic. Clock 56–64 px / 800 / tabular figures; body 15/24; Amharic minimum 13 px (12 px only for timestamps)
  - shape: radius 14–16 (cards 16–20, sheets 24); touch targets ≥ 48 px
  - These live in `packages/ui/tokens.ts` as CSS variables plus a Tailwind preset.
- **Bid button:** one tap → the button locks (`sending`, spinner, `aria-busy`) until the `201`/`409` arrives. A new idempotency key is created per tap; a retry after a timeout reuses it. States: `ready` ("Bid · ETB 2"), `back` (outbid: "Bid back · ETB 10"), `sending`, `leading` (disabled), `topup` (indigo, quick chips 50/100/200), `allused`, `daily` (lock icon + "See my limits"), `off` (reconnecting), `ended`, `practice`. The price is always on the button. Haptics: 1 short pulse when a bid is placed, 2 when outbid.
- **Live room layout:** a scrolling top part (product row, leader row, last 5 bids with masked phone or "number hidden") and a **pinned bottom bar** with the clock capsule, 4-segment phase bar, status line, bids left, spent `ETB x / 168` with a progress bar, today-vs-limit line at ≥ 80%, the button and a hint line ("Next bid ETB 10 · then ETB 15"). Phase banner (3 s), "too late" toast and "bid placed" toast sit above the bar.
- **Practice drop:** `packages/practice` runs a local engine (same `packages/core` clock maths, phases shortened to 1:00) with labelled bots (`Bot_1`…, "Practice bot") and a purple "Practice drop · no money, no prize" banner. It never calls the bid API. An ESLint `no-restricted-imports` rule bans it from `apps/api`, `apps/engine` and `apps/gateway`, so a bot can never reach a real drop.
- **State:** TanStack Query for REST; `useLiveDrop(dropId)` in `packages/live` owns the socket, snapshot, sequence-gap recovery and time sync. Server state always wins.
- **Edge states:** one `States` component for G1–G7, driven by API error codes: network → G3; `JOIN_CLOSED` → G5; `ON_BREAK` → G6 with a countdown to `breakUntil`; telebirr `FAILED` → G4; claim `UNREACHABLE` → G7.
- **i18n:** ICU messages, Amharic default, English (Afaan Oromo later). The language toggle in Settings saves `locale` on the server so SMS uses the same language.
- **Budget and resilience:** under 300 KB gzipped first load; product images as WebP; subsetted Ethiopic font; reconnect backoff 0.5 → 8 s; the bid button is disabled when the socket has been stale for more than 3 s.
- **Accessibility:** `role=timer` on the clock with `aria-live=off` (announce only phase changes, outbid and result via `aria-live=assertive`); reduced-motion mode with no confetti and no pulse.

## 10. Observability, performance and testing

### 10.1 Launch targets

| Metric | Target |
| --- | --- |
| Concurrent viewers per drop | 20,000 |
| Burst bid rate per drop | 200 bids/s |
| Bid API p95 (server) | ≤ 150 ms |
| Bid acknowledgement p95 (client, 4G) | ≤ 500 ms |
| Event fan-out p95 (commit → client) | ≤ 1 s |
| Close latency (deadline → `closed` event) | ≤ 1 s |
| Availability during live drops | 99.9% |

### 10.2 Observability

- OpenTelemetry traces across API → DB → outbox → gateway, with RED metrics per endpoint.
- Drop dashboards: bids/s, rejection codes, lock wait time on the `drops` row, deadline drift (close time − deadline), connected sockets, outbox lag.
- Alerts: outbox lag > 2 s, close drift > 1 s, nightly invariant violation, payment reconciliation mismatch, error rate > 1%.

### 10.3 Testing strategy

| Level | What |
| --- | --- |
| Unit | Fee ladder, phase/reset maths, limit maths, hash chain |
| Property-based (fast-check) | For random bid sequences: winner = last seq, bids per user ≤ 10, spend per user ≤ ladder total, the deadline never decreases |
| Integration (Testcontainers Postgres + Redis) | Bid transaction rejection codes; bid vs closer race; cancel → refunds; idempotent retries |
| Concurrency | 500 virtual users hammering one drop, checking the invariants after each run. *B12:* `make load`: the processes as at launch, 20k viewers and 200 bids/s, a Python harness in `tests/load/` instead of k6 (plan D2) |
| Chaos | Kill the engine mid-drop, fail over Postgres, cut Redis; the drop must still close correctly and on time (the sweeper takes over). *B12:* `make chaos` (`tests/chaos/`); "on time" is bounded per fault, since nothing closes while the database is down (plan D10) |
| Payments | Telebirr sandbox: success, failure, duplicate notify, late notify, forged signature, payment over the cap |
| E2E (Playwright, mobile viewport) | Join → top-up (mock) → bid → outbid → win → claim |
| Usability | 20-person moderated test (Addis and a regional town) before the pilot |
| Security | SAST and dependency scanning in CI; external penetration test before paid flags |

## 11. Environments, feature flags and milestones

### 11.1 Environments

`local` (mock telebirr, test credits, the phone login with the SMS sink) → `staging` (telebirr testbed/UAT app, synthetic users; the phone login only with a real SMS provider, B16b) → `production` (in-country). Production data never leaves production; staging uses generated data only. `TEST_CREDIT` ledger entries are **rejected by a DB check in production**.

### 11.2 Feature flags

Stored in `feature_flags`, cached for 5 s, and checked on the server before every guarded action. Turning on `TOPUP_ENABLED`, `PAID_BIDDING_ENABLED` or `PRIZE_FULFILLMENT_ENABLED` requires two admin approvals plus a `clearance_ref`; each change is written to `audit_log` and announced on the ops channel. The phone login is a setting, not a flag (it moves no money): `OTP_LOGIN_ENABLED` (on by default), served outside dev and test only with a real SMS provider (`Settings.otp_login_served`), which `GET /config` `flags.otpLogin` reports (ADR-018; B16, B16c).

**Safer play is a setting too, `SAFER_PLAY_ENABLED`, off in phase 1** (O20, ADR-021; B18 added it, B20c built it).
It is read when each process starts, not from `feature_flags`, and `GET /config` reports it (`flags.saferPlay`). Its
polarity is the other way round from the flags': off turns protections off (ADR-021 §2). While it is off, joins and
bids check no daily or monthly limit and no break (never `LIMIT_REACHED_*` or `ON_BREAK`), spend is still counted in
`spend_counters`, `EXCLUDED` (set by DROP operations) still applies, a new top-up still answers `ON_BREAK` for a
break taken while it was on, nudges still skip a player on a break or excluded, and `PUT /me/limits` and
`POST /me/break` answer 409 `FLAG_OFF` (a response stored while it was on still replays). The reality check has no
code yet (request 015, P5). **Production takes no paid entry, bid or top-up while it is off** (ADR-021 §4). B20d
built the guard for the join and the bid, in the process: `Settings.paid_play_allowed` (false in a deployment not
known to be dev, test or staging while the setting is off), which the routers pass on each request, so a paid join
and every bid answer 409 `FLAG_OFF` whatever the flag rows say and whichever changed first; a free entry goes
through, a stored answer replays, `/config` still reports the rows. The top-up half is B20e, before `TOPUP_ENABLED`
goes on in production (`docs/runbooks/paid-flags.md`).

### 11.3 Milestones (solo founder + 1–2 contractors, estimate)

| # | Weeks | Deliverable |
| --- | --- | --- |
| M1 | 1–2 | Monorepo (§12), CI with `make check` / `make verify`, schema + migrations, `packages/core` with golden tests, telebirr mock, auth, ledger, admin skeleton |
| M2 | 3–5 | Join transaction (entry fee), bid transaction, drop engine (scheduler, closer, sweeper), outbox, WebSocket gateway, invariant + concurrency tests |
| M3 | 6–8 | Mini-app from the design: tokens and UI kit, A1–A4b, B1–B4, **Live room C1–C11**, D1–D4, F1–F7, G1–G7, practice drop A5 |
| M4 | 9–10 | Telebirr testbed (auth, top-up, notify), reconciliation, SMS reminders |
| M5 | 11–12 | Admin: products, scheduler with guardrails, live monitor, **claims call desk** (E/G7 flow), reports, flags |
| M6 | 13–14 | Hardening: load and chaos tests, security review, Amharic copy review, 20-person usability test, fairness page + verifier |
| Pilot | 15+ | Practice + free-token pilot → capped paid pilot after written clearance |

### 11.4 Open questions for Ethio Telecom

1. The exact mini-app auth and payment JS bridge APIs, and whether a pre-authorization or hold is available.
2. Whether telebirr accepts a merchant balance that can't be withdrawn (v1.3), and how refunds it makes itself appear in settlement.
3. Merchant push notifications to mini-app users, and SMS short-code options.
4. Hosting requirements (Ethio Telecom cloud?) and the domain whitelisting process.
5. What HowLow's onboarding required (regulator letter, limits, reporting) so DROP can match it.
6. *B10:* the SMS provider's API. *Answered by B16b* (ADR-018 D2): AfroMessage, from its public docs (`app/adapters/sms/README.md`); the token and the approved sender name are the owner's (BACKLOG §2), and the first real send checks the rest.

## 12. Repository structure

> **Superseded in v1.2.** The single-monorepo layout below is replaced by two repos, `drop-backend` and `drop-frontend`; see each repo's `KICKOFF.md`. The boundary rules, commands and `/task` workflow still apply, now in each repo.

One monorepo (pnpm workspaces + Turborepo), set up the same way as the Kelal Sport backend: contracts first, docs in the repo, strict module boundaries, two check commands, and a `/task` workflow for Claude Code.

```
drop/
├─ CLAUDE.md                 # project rules for Claude Code (short; links to docs/)
├─ Makefile                  # make check (fast, ~5 s) · make verify (full gate)
├─ package.json · pnpm-workspace.yaml · turbo.json · .nvmrc (Node 22)
├─ .claude/
│  ├─ commands/task.md       # /task <ID> [auto]: plan → implement → verify → report
│  ├─ agents/                # reviewers: ledger-money, concurrency-clock, security-privacy, ui-design-match
│  ├─ hooks/                 # after edit: make check on touched packages; block edits to applied migrations
│  └─ settings.json          # permissions (no prod secrets, no network except registries)
├─ docs/
│  ├─ prd.md · tdd.md · design-review.md      # exported from the Claude Docs
│  ├─ design/                # screen PNGs per frame id (A1…G7), tokens.json, copy/am.json, copy/en.json
│  ├─ decisions/             # ADR-001 NestJS · ADR-002 DB clock decides · ADR-003 entry fee · ADR-004 practice is client-only
│  └─ tasks/<ID>/            # spec.md · plan.md · report.md (written by /task)
├─ contracts/
│  ├─ openapi.yaml           # REST contract — source of truth for api + api-client
│  ├─ ws-events.schema.json  # snapshot, bid, phase.soon, paused/resumed, closed, you, registered
│  └─ golden/                # clock_cases.csv · fee_ladder_cases.csv · limits_cases.csv · hash_chain_cases.csv
├─ apps/
│  ├─ api/                   # NestJS REST + webhooks
│  │  └─ src/modules/<module>/  controller.ts · service.ts · repo.ts · dto.ts · events.ts · index.ts (public interface) · *.spec.ts · README.md
│  │     modules: auth · users · preferences · limits · drops · registrations · bids · wallet · topups · awards · claims · notifications · flags · audit · admin · public-log
│  ├─ gateway/               # NestJS + ws: tickets, subscriptions, fan-out from Redis, coalescing
│  ├─ engine/                # drop engine: scheduler, funding gate, start, closer, sweeper, outbox relay
│  ├─ workers/               # telebirr reconcile · SMS/push sender · nightly invariants · daily hash publish · claim reminders
│  ├─ miniapp/               # Vite + Preact H5 for telebirr (routes = design frames, §9)
│  └─ admin/                 # Next.js back office (products, scheduler, live monitor, claims call desk, reports, flags)
├─ packages/
│  ├─ core/                  # PURE domain, no I/O: clock & phases, fee ladder + guardrails, limits, hash chain, money (santim)
│  ├─ db/                    # SQL migrations (append-only), Kysely types, seed data, test helpers (Testcontainers)
│  ├─ telebirr/              # TelebirrAdapter interface · real client (RSA signing, notify verify) · mock server
│  ├─ api-client/            # generated from contracts/openapi.yaml (CI fails on drift)
│  ├─ live/                  # useLiveDrop: socket, snapshot, seq-gap recovery, time sync
│  ├─ ui/                    # tokens.ts (from Claude Design) + BidButton, Clock, PhaseBar, StatusLine, Sheet, Toast, Chip, Tabs, Card, BottomNav, States
│  ├─ practice/              # client-only practice engine + bots (banned from server apps by lint)
│  ├─ i18n/                  # am (default), en; om later — ICU messages generated from docs/design/copy
│  └─ config/                # eslint (boundary rules), tsconfig, tailwind preset, vitest
├─ infra/
│  ├─ docker-compose.yml     # postgres 16, redis 7, telebirr-mock, mailhog-style SMS sink
│  ├─ deploy/                # in-country deployment (Ansible or k8s manifests), nginx, TLS
│  └─ observability/         # Grafana dashboards, alert rules, OTel collector config
└─ tools/
   ├─ verify-hash-chain/     # open-source verifier for the public bid log
   └─ load/                  # B12: see tests/load (make load) and tests/chaos (make chaos)
```

### 12.1 Boundary rules (enforced in `make check`)

- `packages/core` has no imports from Node I/O, `db`, `telebirr` or any app. Same inputs → same outputs.
- A module may import another module **only through its `index.ts`** and listen to its `events.ts`; no reaching into another module's repo or tables.
- Money moves only through `wallet` (ledger) inside one DB transaction; no other module writes `wallets` or `ledger_entries`.
- `packages/practice` may not be imported by `apps/api`, `apps/gateway`, `apps/engine` or `apps/workers`.
- Apps never import other apps. `packages/api-client` is generated, never hand-edited.
- Every REST route must exist in `contracts/openapi.yaml`, and every WebSocket payload must validate against `ws-events.schema.json`.

### 12.2 Commands

| Command | Runs |
| --- | --- |
| `make dev` | docker-compose up + api, gateway, engine, miniapp, admin in watch mode, with the telebirr mock |
| `make check` | Lint + typecheck on changed packages, unit tests, `core` golden CSVs, boundary rules (\~5 s) |
| `make verify` | Everything: full typecheck, all tests including Testcontainers integration and concurrency tests, contract drift (OpenAPI ↔ routes ↔ client), WS schema tests, invariant checks on a seeded DB, dependency and secret scans |
| `make e2e` | Playwright on a 360 × 800 viewport: join → top-up (mock) → bid → outbid → win → claim, plus the practice drop |
| `make load` | *B12:* the load scenarios (`tests/load/`), `make chaos` the chaos ones (`tests/chaos/`), against the processes started locally |

### 12.3 Claude Code workflow (`/task <ID>`)

1. **Plan:** reads `docs/tasks/<ID>/spec.md`, the relevant PRD and TDD sections, the contract and the design frames; writes `plan.md` mapping every acceptance criterion to a test, listing doc conflicts and files to change. Stops for approval (unless `auto`).
2. **Implement:** tests first for `core` and money paths, then code; contract changes go in `contracts/` first.
3. **Verify:** `make verify` must pass. UI tasks also attach screenshots compared with the design frame. The `ledger-money` and `concurrency-clock` reviewers run on any change touching wallet, registrations, bids or engine.
4. **Report:** `report.md` with what changed, test evidence and follow-ups; one PR per task.

### 12.4 First tasks (backlog seed)

| ID | Task |
| --- | --- |
| B1 | Repo skeleton, CI, docker-compose, `make check` / `make verify` |
| B2 | `packages/core`: clock and phases, fee ladder and guardrails, limits, hash chain + golden CSVs |
| B3 | Schema v1.1 migrations, ledger service, nightly invariant job |
| B4 | Telebirr adapter interface + mock; auth via telebirr auth code; sessions |
| B5 | Join transaction with entry fee (§5.5) + low-balance path |
| B6 | Bid transaction (§5.2) + concurrency tests |
| B7 | Drop engine: scheduler, funding gate (refunds), start, closer, sweeper, outbox relay |
| B8 | WebSocket gateway, snapshot and `you` events, phone masking |
| B9 | Top-up, notify webhook, reconciliation (no returns since v1.3) |
| B10 | Awards and claims (call desk API), notifications |
| F1 | `packages/ui` tokens + components from the design system boards |
| F2 | Home, Detail, Join sheets (A1–A4b), Waiting + Top-up (B1–B4) |
| F3 | Live room C1–C11 + F7 on `packages/live` |
| F4 | Results D1–D4, Claim E1–E3, Wallet / Settings F1–F6, States G1–G7 |
| F5 | Practice drop (A5) on `packages/practice` |
| A1 | Admin: products, scheduler with guardrails, live monitor, claims desk, reports, flags |

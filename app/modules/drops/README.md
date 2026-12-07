# modules/drops

Owns `drops` and `products`. Public drop list and detail, share links, admin create (guardrails) and publish,
and the drop locks join/leave take. **Task:** B05, B19a (codes and the catalogue), B16e (one read), B33 (kits, the kind filter, every summary's max spend), B36 (prize content, `joinedLastHour`, the specs' order) · **Status:** done. Import
`app.modules.drops.interface` only.

| Route | What |
|---|---|
| `GET /drops?status=live\|upcoming\|results&kind=product\|kit&cursor=` | Pages of 20 (keyset on `start_at, id`; opaque cursor tied to the status and, B33, the `kind` when one is given: `k` in the cursor, absent without `kind`, so pre-B33 cursors keep paging). live = LIVE, PAUSED; upcoming = SCHEDULED (soonest first); results = every final status, POSTPONED included since B07 (newest first). B33: `kind` keeps the drops whose product is a PRODUCT or a KIT (eight fixed statements, `repo._LIST`; the same `drops_status_start_at_idx` serves them, `products` joined by its key); without it every drop. Every item carries `maxSpendSantim`. Optional bearer → `isRegistered`; a bad token → 401. |
| `GET /drops/by-code/{code}` | B19a: as `GET /drops/{dropId}`, found by the drop's code (`core.drop_codes.parse`: any case, with or without `DR-`, O → 0, I/L → 1). A DRAFT's code, an unknown one and anything that isn't a code → 404 (never 422). Declared before every `/drops/{dropId}/…` route: `share` is a code (DR-SHARE). |
| `GET /drops/{dropId}` | `DropDetail`: product, ladder, phases (B26b: each with its `kind`, `DropView.phase_kinds`; null only for a drop of 6–8 phases made before B26c), `maxDurationS` always null (B26c), `maxSpendSantim` (`core.fees.max_spend`), `registrationOpensAt`, `registrationClosesAt` (= start). B36: the product's content (`description`, `keyFacts`, `highlights`, `businessIdeas`, `imagesSmall`), `specs` in the admin's order, and `joinedLastHour` (`registrations.detail_counts`, one statement with `registeredCount`, at the read's `db_now_ms`, read first). DRAFT and unknown → 404. |
| `GET /drops/{dropId}/share` | `{url, text}`: `SHARE_URL_TEMPLATE` with the drop's code (`{code}`; a template with `{drop_id}` refuses to start). B23e: the share page, `https://<SHARE_HOST>/d/<code>` (exactly that in staging and production; served by `modules/public_log`, which sends people on to `/drop?code=`); text in the user's locale (am, en; `om` → en for now). The copy is a draft for the M6 review. |

Reads run in a REPEATABLE READ, READ ONLY snapshot, so a page's drops and their counts agree. They never return
a DRAFT, or a drop whose product has no image (only a pre-0003 dev row can have none). The product's
acquisition cost is never in a public response.

**B19a (migration 0015, contract 0.13.7):** every drop has `code` (`DR-` + 5 Crockford base32, unique), given by
the database on insert (`drop_code()`, so the admin create's DRAFT has it at once) and never changed (a
`BEFORE UPDATE OF code` trigger). Products carry `category` (NOT NULL, OTHER by default) and `image_small` /
`image_medium` (https, nullable; request 012's 160 px / 720 px), served as `category`, `imageSmall`,
`imageMedium` (left out when null) on `Product` and `DropSummary.product`, with `referencePriceSantim` on the
summary too.

**B33 (migration 0025, contract 0.13.41):** products carry `kind` (PRODUCT, or KIT: a business kit won whole) and
`items` (jsonb `[{qty, name}]`: `[]` for a PRODUCT, 2–12 for a KIT, qty 1–99, a name as a product name's; 0025's
CHECKs and the admin schema), served on `Product` and `DropSummary.product` (`ProductView.kind` / `items`); five
more categories (GAMING, BARBER, CAFE, JUICE, TAILORING: `products.CATEGORIES`, one list for the admin schema and
the tests). `DropSummary.maxSpendSantim` (`DropView.max_spend_santim` = `core.fees.max_spend`: the entry fee + the
ladder, the cap the bid path enforces through `core.fees.next_fee`'s NO_BIDS_LEFT) on every summary, the detail
included.

**B36 (migration 0028, contract 0.13.45):** products carry their prize content: `description` (≤ 600, up to 3
line breaks), `key_facts` (0–4 `{value, label}`), `highlights` (0–4 `{title, line}`, PRODUCT only), `business_ideas`
(0–3, KIT only), `images_small` (none or one per image); kit items may hold `note`, `valueSantim` (all or none,
adding up to the reference price: the admin schema) and `imageSmall` (stored only when given, `items_json`); and
`spec_order`, the admin's key order of `specs`, which jsonb doesn't keep (`ordered_specs`; NULL before 0028:
jsonb's order). The content is read only where it is sent (`repo._ONE_COLS`, `content=True`: the drop detail by
id and by code, and admin create's answer) into `ProductView.content`; every other read (the lists, `/me`, the
share page, publish, the admin rows) leaves it out (None). `DropSummary.product.items` carries the items' new members.

**Catalogue (B29, `products.py`):** `create_product` (the image hosts against `PRODUCT_IMAGE_HOSTS` → 422
`product.image_host`, then the insert, `reference_evidence` `{}`) and `list_products` (the 500 newest, newest first,
with each one's drop count), called by `modules/admin`'s `POST` / `GET /admin/products`. Create only: no update or
delete (plan D1), so `products.name`, read live by the ledger's labels, never changes through the API.
The image hosts are checked at create only: a product made before `PRODUCT_IMAGE_HOSTS` was set or changed still
publishes (publish checks only that it has an image; B29 security NIT 8).

**Admin** (called by `modules/admin`):
- `create_draft(conn, DraftSpec, now)` checks, in this order:
  - the ladder and entry fee (`core.fees.validate_ladder_santim`): 422 `LADDER_INVALID` + `reason`, with
    `NOT_WHOLE_ETB` for non-multiples of 100 santim (plan D3);
  - the phases (`core.schedule.validate_phases`: 1–5 phases, resets 10 s to an hour, starts within three
    hours; B26c);
  - their kinds (`core.schedule.validate_phase_kinds`, B26c: in order, each at most once, the last FINAL or
    LAST; at `["body", "phases", i, "kind"]`);
  - the product (exists, has an image);
  - the schedule on the DB clock (`core.schedule.validate_schedule`).

  Everything after the ladder answers 422 `VALIDATION` with `errors[].loc` (`["body", "phases", 1, "resetS"]`) and
  `type` `guardrail.<rule>`. Times are floored to the millisecond (0003 CHECKs). The drop is inserted as DRAFT,
  each phase stored with its `kind`; B26c (B25c folded): `max_duration_s` takes the column's default (unused
  since B26a) and `min_registrations` is 0 (decides nothing since B25a): admin create takes neither.
- `lock_for_publish` (`FOR UPDATE`), then `publish(conn, drop, now, *, lead_ms)`: DRAFT → SCHEDULED, only while
  `start_at` is at least the start lead away (B25e: `MIN_START_LEAD_S`, 15 minutes by default and never less in
  production; B25a) and the product has an image (else 409 `INVALID_STATE`). The guardrails run
  again (B26c: so a DRAFT made before B26c with 6–8 phases or a reset over an hour is refused), and the stored kinds
  (`core.schedule.validate_stored_kinds`: a DRAFT made before B26c has none and is named by count, as served;
  a partial set is refused). The outbox gets
  `drop.published` on the `drops` topic (workers only: B10 new-drop alerts, never a socket).
- `list_all` for the admin table.

**Join locks** (called by `modules/registrations`):
- `peek_registration`: an **unlocked** read of status, window, deadline and entry fee, with the DB clock in the
  same statement. A refusal here is right when it is made (only a bid or a resume, under the drop's
  `FOR UPDATE`, moves a deadline), so joins sure to fail never queue on the drop row (past 0:00, paused).
- `lock_for_registration(…, exclusive=False)`: `FOR SHARE` (TDD §5.5), which conflicts with the engine's
  `FOR UPDATE` at start; `exclusive` (a join from the start time on, B20a D1) takes `FOR UPDATE`, which queues in
  turn with the bids, the close and the start. Read the DB clock after it. B16e's rename (`modules/users`) takes
  the share lock, on each SCHEDULED or POSTPONED drop the renaming user joined, in id order, so none of them goes
  LIVE under a rename.
- `DropView.join_open(now)`: `DropSummary.joinOpen` (B20a), the join's rule on the DB clock.
- `not_ended` (B16e): `{id: status}` of every SCHEDULED, (old) POSTPONED, LIVE and PAUSED drop, **unlocked** (the
  rename reads it, then the user's registrations among them, before its locks and again after its user lock).

Statuses and the `drops` CHECKs come from migrations 0001/0003. `start_at` changes after publish only by an
admin's postpone (B25, `move_start`): a SCHEDULED drop whose start hasn't come moves to a later start, stays
SCHEDULED and keeps its first start in `postponed_from_start_at` (0023: set once, always before `start_at`).
**No funding gate since B25a** (O6): nothing writes POSTPONED or `funding_checked_at` any more; the drops the old
T−30 gate stopped stay POSTPONED (final) and keep their `funding_checked_at`, and every reader keeps them.

**B25 (postpone):** `check_postpone_start` (the new start's 422s: `guardrail.start_not_later` and admin create's
schedule rules, `core.schedule.validate_postpone`), `move_start` (the UPDATE, under the caller's lock),
`peek_for_command` returns the start and the registration opening for the unlocked request check, and
`DropView` / `DropForLifecycle` / `NoticeDrop` carry `postponed_from_start_at` (`DropSummary` and
`AdminDropRow`'s `postponedFromStartAt`; the reminder's per-start ref).

**Bid locks** (B06, called by `modules/bids`):
- `lock_for_bid`: `FOR UPDATE` (TDD §5.2: every bid and the close serialise on this row); 404 for missing/DRAFT.
  Returns `DropForBid` (status, times, ladder, phases, safety stop, `paused_total_ms`, chain head, genesis, the
  time floor).
- `record_bid(conn, drop, seq=…, leader=…, deadline=…, last_hash=…, genesis=…, at=…)`: the projection after an
  accepted bid, guarded by `last_seq = seq - 1` and LIVE; fills `genesis_hash` once if the start didn't (B06
  plan D6; B07's start sets it); the time floor at the bid's time `at`.

**The time floor** (B21f, migration 0020, ADR-002): `drops.time_floor_at` is the time of the drop's latest
start, bid, pause or resume: `mark_live`, `record_bid`, `mark_paused` and `mark_resumed` set it in their own
UPDATE. The bid, lifecycle and join locks read it as `floor_at` = `greatest(time_floor_at, started_at)`, the
expression written out in each lock statement (`repo.py`): NULL before the start; a drop started outside the
engine (a test's stand-in) has its start.
A `FOR UPDATE` that waited re-reads the row's newest version, so the floor is current after the wait, as
`last_seq` is. No writer moves the floor or `deadline_at` back (plan D2: `AND deadline_at <= :dl` in the bid's
and the resume's UPDATE, `time_floor_at <= :at` in the bid's, the pause's and the resume's; a miss is a
caller bug). A join and a cancel write none.

**Lifecycle** (B07, called by `modules/lifecycle`):
- `lock_for_lifecycle` (`FOR UPDATE`, the whole row; read the DB clock after it) and the guarded writers
  `mark_live`, `mark_closed` (`closed_at = deadline_at`, only if due),
  `mark_phase_announced`, `mark_paused`, `mark_resumed`, `mark_cancelled`. Each names the status it leaves; the
  caller holds the lock, so a miss is a bug (RuntimeError).
- `due_work(conn, scheduled_until)`: every LIVE drop and the SCHEDULED ones starting by then (the engine's sweep),
  unlocked.
- `peek_for_command`: status and deadline with the DB clock, unlocked (an admin's request; the approval re-checks
  under the lock). `admin_view`: any drop for admin responses.
- Publish needs `start_at` at least the start lead away (409 `INVALID_STATE`); create and a postpone's new start
  (its request and its approval) need the same (422 `guardrail.start_too_soon`), and create
  `registrationOpensAt < startAt` (B25a plan D2: `core.schedule.MIN_START_LEAD_MS`, 15 minutes, players' notice;
  B07's 30 minutes and the T−30 registration rule, `guardrail.registration_after_funding_gate`, were the funding
  gate's, which B25a removed). B25e: the lead is a required `lead_ms` on `create_draft`, `publish` and
  `check_postpone_start` (and `lifecycle.postpone`), which the admin router takes from `MIN_START_LEAD_S`
  (`Settings.min_start_lead_ms`: 900 s by default and never less in production; dev, test and staging down to
  60 s, staging's admin service 60). The texts name it ("at least 1 minute").
- Migration 0005: `funding_checked_at` (the old gate's mark; written by nothing since B25a), `phase_soon_index`,
  `cancel_reason` (only on a CANCELLED drop), and
  `drops_status_guard`: only the TDD §3.2 transitions (no POSTPONED → SCHEDULED; finals never go back to LIVE).

- B07 review: `mark_cancelled(conn, drop_id, reason, now)` refuses a LIVE drop whose deadline has passed (the
  writer, not only the command check) and a reason with personal data; `cancel_reason` is final once set
  (`drops_cancel_reason_frozen`, 0005). POSTPONED drops are listed under `results`.

**Live gateway** (B08, called by `modules/live`): `live_view(conn, drop_id) -> LiveDrop | None`, unlocked, inside
the gateway's REPEATABLE READ snapshot: status, `start_at`, `started_at`, `deadline_at`, `paused_at`,
`paused_total_ms`, `closed_at`, ladder, phases, entry fee, safety stop, `last_seq`, `leader_user_id`, and the DB
clock of the same statement (`now`). None when REST would answer 404 (missing, DRAFT, no product image). It runs
as the read-only role.

**Wallet** (B09): `running(conn)` (the phase inputs of every LIVE and PAUSED drop, for "no top-ups in the final
phase") and `product_names(conn, drop_ids)` (wallet history labels). Both read only and unlocked.

**B10:** `lock_awarded` (the claim flow's drop `FOR UPDATE`; only awarded drops, which take no bids),
`mark_claim_ended` (AWARDED → FULFILLED / FORFEITED, the 0005 guard), `notice_info` (product, start, entry fee,
status for notices) and `starting_soon` (SCHEDULED drops starting within the reminders' 15 min).

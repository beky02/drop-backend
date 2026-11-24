# modules/support

Support cases (PRD S8 "Report a problem", TDD §7.1). **Task:** B11 · **Status:** done (cases are recorded and
listed; handling them is a later task). Owns `support_cases` (migration 0012). Import
`app.modules.support.interface` only.

| Route | What |
|---|---|
| `POST /support/cases` | `{category, dropId?, bidIds?, message}` (exact) + `Idempotency-Key` → 201 `{caseId, createdAt}`. Consent-gated, rate limited per user (`support`, default 5 an hour). |

- `bidIds`: at most 10, no repeats, each one of the **caller's** bids: an unknown id and another user's get the same
  422 (no probing of receipts). With `dropId` every bid must be in that drop; `dropId` must be a published drop.
- `message`: 1–2000 characters, not only spaces, no control characters but line breaks and tabs (NUL and lone
  surrogates would fail Postgres).
- The message is personal data: it is stored on the case only. Never logged, never in an audit row (no audit row at
  all: the case is the record), never in the outbox or the stored idempotent response; `drop_readonly` can't read the
  column. The app role has INSERT and SELECT only.
- `admin_page(conn, cursor)` serves `GET /admin/support/cases` (modules/admin, SUPPORT and OPS): newest first, 100
  a page, an opaque cursor; users named by id and handle.

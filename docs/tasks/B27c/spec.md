# B27c — `make dev` over wss on localhost, opt-in, for drop-frontend's live-room smoke

**Status:** proposed 30 Nov 2026 by /pm from drop-frontend's F12e ask (its real-backend smoke of the live room,
relayed by /pm). Not approved yet: approved at its plan gate (D1–D3, the owner's standing approval).
**Depends on:** none (B27 and B27b are merged)
**Blocks:** no task in this repo. drop-frontend's F12e real-backend smoke of the live room: its live client refuses
a ticket `url` that isn't `wss:` (a rule from its security re-review, which it keeps), and `make dev` hands out
`ws://localhost:8001/v1/live`, so a laptop can't open the room against this backend.
**Read first:** CLAUDE.md (rule 11; "Commands"), `tools/dev.sh`, `tools/dev_keys.py` (`_write_private`,
`ensure_keys`), `tools/dev_preflight.py` (B27), `app/shared/config.py` (`live_ws_url`, line 354; the staging and
production `wss://` rule, line 531), `app/modules/live/router.py:60` (the ticket's `url`), `tests/unit/test_dev_stack.py`,
`tests/unit/test_dev_preflight.py`, `tests/unit/test_dev_key_defaults.py`, `docs/tasks/B27b/spec.md`

## Goal
One opt-in switch makes `make dev` serve the gateway over TLS on localhost:8001 with a local cert and hand out
`wss://localhost:8001/v1/live` tickets, so drop-frontend's Playwright, trusting that cert, opens the live room
against this backend. Plain `make dev` stays as it is: ws, the same commands, the same output.

## Scope
1. **The switch:** `DEV_TLS=1 make dev` (D1; the plan picks the exact name). Read by `tools/dev.sh` only: no
   `Settings` field, nothing under `app/` reads it.
2. **The cert**, in `tools/keys/` (gitignored), made with `cryptography` (in the lock, 50.0.2; not openssl), in
   `tools/dev_keys.py` or a small `tools/dev_tls.py` beside it (the plan's call): a localhost cert and its key (D2),
   SANs `DNS:localhost`, `IP:127.0.0.1` and `IP:::1`; the key written 0600 as `_write_private` does; a short
   validity (e.g. 30 days). Idempotent: kept while both files exist, the SANs match and more than (e.g.) 7 days are
   left, else made again. Made only with the switch on (assumed: plain `make dev` and `make keys` write what they
   write today). The key's content is never printed or logged; the cert's path is printed.
3. **`tools/dev.sh` with the switch on:** makes the cert; exports `LIVE_WS_URL=wss://localhost:8001/v1/live` for
   the four processes (the environment beats `.env`'s `ws://` line, as pydantic-settings reads them); runs the
   gateway's uvicorn with `--ssl-keyfile` / `--ssl-certfile` on port 8001, its other flags unchanged; prints
   `https://localhost:8001/healthz`, `wss://localhost:8001/v1/live` and the cert's path (the file drop-frontend's
   Playwright trusts). The API stays http on 8000.
4. **`tools/dev_preflight.py` with the switch on:** the cert and key are readable files, the key is 0600, the cert
   hasn't expired, and the settings it loads hand out a `wss://` URL on the gateway's port. Each problem stops
   `make dev` with a line naming the path or the variable, never a file's content or a setting's value (rule 11).
5. **Docs:** README.md's Setup and CLAUDE.md "Commands" (the `make dev` line names the switch and the cert's path);
   the Makefile's `help` text only if D1 = B.

Not here: the API over https (the request is wss only; assumed the frontend's page and API calls stay as today);
any change to staging or production (they already require an explicit `wss://` `LIVE_WS_URL`,
`app/shared/config.py:531`, behind their own TLS); a new dependency; a contract change (`POST /live/ticket`'s
`url` is a plain string whose description already reads `wss://…`). No change to the gateway's app code is
expected (assumed: no scheme or Origin check found in `app/entrypoints/gateway.py` or `app/modules/live`). If
`app/entrypoints/gateway.py` or `app/modules/live` must change after all, that is a perf path: `make perf AB=main`
(B13), and the plan says so.

## Criteria
1. Cert (unit tests, beside `tests/unit/test_dev_preflight.py`): its SANs are exactly localhost, 127.0.0.1 and
   ::1; the key file is 0600; a second run writes nothing and keeps both files' bytes; an expired or near-expiry
   cert, or one with other SANs, is made again; the key's content never appears in the output (a test reads it).
2. Preflight with the switch on (unit): a missing cert, a missing key, a key wider than 0600 and a `ws://` URL each
   stop with their line; a good set passes. With the switch off, preflight's checks and output are today's (the
   existing tests pass unchanged).
3. `tools/dev.sh` (unit, read from the script as `test_dev_migrates_after_compose_before_processes` does): with the
   switch, the gateway's command carries `--ssl-keyfile` and `--ssl-certfile` and `LIVE_WS_URL=wss://…` is exported
   before the first process; without it, the gateway's command and the printed lines are today's. Nothing under
   `app/` reads the switch (a grep in the test).
4. A wss client trusting the cert gets a ticket's room: D3.
5. No new dependency; no contract, migration (head 0020) or golden change; nothing under `app/` changes.

## Open decisions (the owner's, at the plan gate)
- **D1** — the switch: **A** `DEV_TLS=1 make dev` (recommended: one script, the default path untouched, the shape
  drop-frontend asked for); **B** a `make dev-tls` target that sets it (a `help` line and `.PHONY`, same script).
- **D2** — the cert: **A** one self-signed localhost cert (one file to trust, no CA key on disk);
  **B** a dev CA and a localhost cert it signs, as mkcert does (two certs; a client that checks strictly may need
  this shape). Either way the plan checks which shape drop-frontend's Playwright and live client accept.
  **drop-frontend's answer (its PM, relayed by /pm, 30 Nov 2026): B.** Its Playwright runs with
  `ignoreHTTPSErrors` (either shape works there), but its Node-side clients trust a CA through
  `NODE_EXTRA_CA_CERTS`, which a bare self-signed leaf (`CA:false`) can fail, and a dev CA is the usual way onto a
  simulator or a LAN phone. Its two wishes: the CA key stays in `tools/keys/` (gitignored, 0600) and `make dev`
  never installs anything in the system trust store; `make dev` prints the CA cert's path as well as the leaf's.
  Its live client needs nothing beyond the `wss://` ticket `url`. So the recommendation is **B**, with both wishes
  in scope.
- **D3** — the proof for criterion 4: **A** by hand once on the owner's stack (`DEV_TLS=1 make dev`,
  `make seed-drop`, a ticket from `POST /live/ticket`, a client trusting the cert gets the room's first frame),
  quoted in the report or owed to the owner (recommended: a worktree has no `.env` and the owner's stack holds the
  ports, as B27b's criterion 1); **B** a slow test that starts the gateway's uvicorn with the cert on a free port
  and opens `/v1/live` over wss with `websockets` (in the lock) trusting it, on the integration fixtures' Redis.
  Its wait for the server is a clock read: the `perf` marker or a `tests/meta/timed_in_verify.py` entry (B13a).

## Gates
The owner's standing rule (27 Nov 2026): `make check` plus the task's own tests; `make gate` owed in BACKLOG §3
once it merges. `make gate` would reach `tools/` and `tests/unit` only, no slow test unless D3 = B (assumed:
`make gate DRY=1` prints the pick). **`make perf AB=main` not required**: no perf path (`tools/`, docs), unless the
gateway's app code changes (Not here). Load and chaos: none. Review: **security-privacy** (the key's mode and that
it is never printed, the cert only in gitignored `tools/keys/`, loopback only, staging and production unchanged).
No ledger-money, concurrency-clock or contract-keeper.

## Size
S (~1 h + gates): the cert (~40 lines in `tools/dev_keys.py` or `tools/dev_tls.py`), `tools/dev.sh` (~10 lines),
`tools/dev_preflight.py` (~15 lines), one or two unit test files, README.md and CLAUDE.md lines. No contract,
migration or golden. Run it in its own worktree: the main checkout serves the owner's `make dev`. It shares no file
with B22f, B22e or B21j (their specs name none of `tools/`, `tests/unit/test_dev_*`, README.md or CLAUDE.md);
CLAUDE.md "Commands" may need a one-line merge. Fold candidate for the plan gate: BACKLOG §4's
"`tools/dev_preflight.py` warns when a database URL's port differs from `POSTGRES_HOST_PORT`" (B27
security-privacy NIT, optional), the same file.

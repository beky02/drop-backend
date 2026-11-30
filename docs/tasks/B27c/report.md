# B27c — report

`DEV_TLS=1 make dev` serves the gateway over `wss://localhost:8001/v1/live` with a dev CA's localhost cert, and
hands out `wss://` tickets. Plain `make dev` is unchanged. Branch `task/B27c` (plan `30240b2`, code `ce9bb23`,
review fixes `1f6c738`), cut from main `5115c8e`. Chain mode under the owner's standing approval (27 Nov 2026): D1 = A, D2 = B, D3 = A,
and the backlog fold, all the recommended answers (plan.md).

## 1. What changed
- **`tools/dev_tls.py`** (new; `uv run --frozen python -m tools.dev_tls [--dir DIR]`). Four files in
  `tools/keys/` (gitignored, dockerignored):
  - `dev_tls_ca.pem` / `dev_tls_ca_key.pem`: the CA. `CA:true, pathlen:0` (critical), `keyCertSign, cRLSign`
    (critical), **name constraints** (critical) permitting only `DNS:localhost` (and names under it),
    `IP:127.0.0.1/32` and `IP:::1/128`, and **EKU `serverAuth` only** (security review MAJOR 1). So a leaked
    dev CA key can't vouch for another TLS server, nor sign mail, client or code-signing certs, in clients that
    apply a root's limits (OpenSSL, Node). 365 days.
  - `dev_tls_localhost.pem` / `dev_tls_localhost_key.pem`: the leaf. `CN=localhost`, SANs exactly
    `DNS:localhost, IP:127.0.0.1, IP:::1`, `CA:false`, `digitalSignature`, EKU `serverAuth`, SKI/AKI. 30 days.
  - EC P-256 keys, written 0600: the old file is unlinked first, then the new one is created with
    `O_CREAT | O_EXCL`, so no wider mode carries over and no symlink is followed. Certs are written the same
    way, at 0644.
  - Idempotent: a pair is kept while it loads, its key matches, its key file is owner-only, it is our shape, and
    more than 7 days are left; the leaf must also have exactly the three names and the current CA's signature. A
    new CA means a new leaf. A kept run writes nothing.
  - Prints made or kept, the leaf's last day, and the CA cert's and leaf's absolute paths. Never a key's content.
    Nothing goes in a trust store.
- **`tools/dev.sh`**:
  - `DEV_TLS` is read only here: unset, empty or `0` is today's `make dev`, `1` turns it on, and any other value
    stops with `make dev: DEV_TLS must be 1 (the gateway over wss) or unset`.
  - With the switch on, before the preflight (the lead's fix to criterion 3): `python -m tools.dev_tls`, then
    `export LIVE_WS_URL=wss://localhost:8001/v1/live`, which overrides `.env`'s `ws://` line for the preflight and
    all four processes.
  - It passes `--tls` to the preflight, and `--ssl-keyfile` / `--ssl-certfile` (the leaf) on the gateway's one
    command line, through arrays expanded as `${a[@]+"${a[@]}"}`. macOS's bash 3.2 errors on an empty array
    under `set -u`; this form doesn't.
  - It prints `https://localhost:8001/healthz  wss://localhost:8001/v1/live`, the CA cert's path ("trust this
    one") and the leaf's.
  - The gateway gets no `--host`, so it stays on 127.0.0.1 (X9). The API stays http on 8000.
- **`tools/dev_preflight.py`**:
  - `--tls` adds `tls_problems()`: the CA cert, leaf and leaf key are readable files; both keys are owner-only;
    both certs are valid now; the leaf and its key load as a pair, as uvicorn loads them
    (`ssl.SSLContext.load_cert_chain`, with an empty password, so an encrypted key fails instead of prompting);
    the CA signed the leaf; and `LIVE_WS_URL` is `wss` on `localhost` or `127.0.0.1`, port 8001. The leaf also
    names `::1`, but uvicorn binds 127.0.0.1 only. A malformed URL is a bad-URL line, never a traceback.
  - Each line names the path or the variable, never a file's content or the URL.
  - The fold, BACKLOG §4: `port_warnings()` prints `make dev: warning: GATEWAY_DATABASE_URL's port 5432 is not
    POSTGRES_HOST_PORT (5433)` for a loopback database URL on another port. It names variables and ports only,
    never a URL, and never stops `make dev`. It is skipped when `POSTGRES_HOST_PORT` is itself invalid.
  - `problems()` and its callers are unchanged. `check()` returns `(problems, warnings)`.
- **Docs:** README.md Setup (`DEV_TLS=1 make dev`, what it makes, `NODE_EXTRA_CA_CERTS=…/dev_tls_ca.pem`, no
  trust store, what the CA's limits hold for, "trust it only in dev clients"). CLAUDE.md "Commands": the `make dev` line only.
- **Not changed:** anything under `app/`, `contracts/`, `migrations/` (head 0020), `contracts/golden/`,
  `pyproject.toml`, `uv.lock`, the Makefile, `tools/dev_keys.py`, `.gitignore`.

## 2. Criteria ↔ evidence
| # | criterion | evidence |
|---|---|---|
| 1 | CA + leaf shape, SANs, 0600 keys, a second run keeps the bytes, remade when expired / near expiry / other SANs / another CA / broken / wide key / an older CA without the EKU / not EC, no key content in output | `tests/unit/test_dev_tls.py`, 26 passed: `test_ca_is_a_localhost_only_ca` (incl. the EKU), `test_ca_without_the_eku_is_remade`, `test_rsa_pair_is_remade`, `test_leaf_names_exactly_localhost_and_loopback`, `test_leaf_is_a_server_cert_signed_by_the_ca`, `test_keys_are_owner_only`, `test_a_wider_key_is_replaced_owner_only[ca_key,leaf_key]`, `test_second_run_keeps_every_file`, `test_expired_or_near_expiry_leaf_is_remade_by_the_same_ca[6-days-left,expired]`, `test_leaf_with_other_names_is_remade`, `test_leaf_from_another_ca_is_remade`, `test_unfit_ca_remakes_both[ca-5-days-left,clock-behind-the-files]`, `test_broken_file_is_remade[×4]`, `test_output_names_paths_never_key_content` (out and err) |
| 1g | a strict client (only the dev CA, `VERIFY_X509_STRICT`, hostname checked) accepts the chain for localhost, 127.0.0.1 and ::1 and refuses another name. The CA can't vouch for another server name, or for a client cert, even when its own key signs them | `test_strict_client_accepts_each_name[×3]`, `test_strict_client_refuses_another_name`, `test_ca_cannot_vouch_for_another_name` (OpenSSL: "permitted subtree violation"), `test_ca_cannot_vouch_for_a_client` (mutual TLS: "unsuitable certificate purpose"; it fails with the CA's EKU removed, checked by mutation); in-memory handshakes (`ssl.MemoryBIO`), no socket |
| 2 | preflight `--tls`: a good set passes; a missing file, a wide key, an expired or not-yet-valid leaf, a mismatched key, a leaf from another CA, an encrypted key and a bad or malformed `LIVE_WS_URL` each stop with their line; no key content or URL in output, also where the bytes are read; switch off unchanged | `tests/unit/test_dev_preflight.py`, 53 passed (the 22 B27 tests unchanged): `test_tls_good_set_passes`, `test_tls_missing_file_fails[×3]`, `test_tls_wide_key_fails[×2]`, `test_tls_expired_leaf_fails[×2]`, `test_tls_mismatched_key_fails`, `test_tls_leaf_not_from_the_ca_fails`, `test_tls_url_must_be_wss_on_the_gateway[×8]` (incl. `wss://[s3cret]:8001`, `wss://[::1]:8001`; `s3cret` never printed), `test_tls_loopback_ip_url_passes`, `test_tls_output_has_no_key_content_or_url`, `test_tls_failures_after_reading_print_no_key_content[key-as-cert,other-key,other-ca,encrypted-key]`, `test_tls_is_checked_only_with_the_switch`, `test_cli_passes_the_switch` |
| 3 | `dev.sh`: cert + wss export before the preflight; `--tls`; the gateway's one line carries the leaf's two flags (paths = `dev_tls`'s); https/wss and both cert paths printed; switch off = today's line and output; bad value stops; parses; nothing under `app/` reads `DEV_TLS` | `tests/unit/test_dev_stack.py`, 18 passed: `test_dev_tls_makes_the_cert_and_exports_wss_before_preflight`, `test_dev_tls_paths_match_dev_tls`, `test_dev_tls_prints_https_wss_and_both_cert_paths`, `test_dev_without_tls_is_unchanged`, `test_dev_tls_switch_values[×4]`, `test_dev_tls_other_value_stops[×4]` (run under `/bin/bash`), `test_dev_script_parses`, `test_nothing_under_app_reads_dev_tls`; `test_gateway_ws.py::test_dev_script_runs_the_gateway_with_the_safe_flags` unchanged and green (still one gateway line) |
| 4 | a wss client trusting the cert gets a ticket's room | **D3 = A: owed on the owner's stack** (§7). Here: 1g's handshake test, and the scratch runs in §3 (the real gateway app under uvicorn with `dev.sh`'s flags and the leaf gives a client trusting only the CA the room's `snapshot` + `you` over `wss://`; Node 26's https and built-in `WebSocket` with `NODE_EXTRA_CA_CERTS`, and curl `--cacert`, accept it, and are refused without it) |
| 5 | no new dependency; no contract, migration or golden change; nothing under `app/` | `git diff --stat main..task/B27c`: `CLAUDE.md`, `README.md`, `docs/tasks/B27c/{plan,report}.md`, `tests/unit/test_dev_{preflight,stack,tls}.py`, `tools/dev.sh`, `tools/dev_preflight.py`, `tools/dev_tls.py`. Nothing else |
| fold | the port warning: names and ports only, exit 0; matching ports, a remote host or an invalid `POSTGRES_HOST_PORT` print no warning | `test_port_mismatch_warns_with_names_and_ports_only`, `test_matching_ports_or_remote_host_print_nothing` |

## 3. Runs (the owner's rule: `make check` plus the task's own tests; no `make gate` / `perf` / `verify`)
- **`make check`**: green on the final code `1f6c738`: ruff, mypy on changed files, 4,148 passed (1 skipped,
  2 xfailed), import-linter 6 contracts kept. Also green on `ce9bb23`.
- **The task's test files** (`-o faulthandler_timeout=600`, output to a file):
  `tests/unit/test_dev_tls.py tests/unit/test_dev_preflight.py tests/unit/test_dev_stack.py
  tests/unit/test_gateway_ws.py tests/unit/test_dev_key_defaults.py`: **137 passed** on `1f6c738`.
- **`python -m tools.timing_scan`**: exit 0, with nothing listed for the three test files. The tests read no
  clock: their instants are fixed, and the handshake's certs come from `dev_tls.main`, which reads the clock in
  `tools/` and backdates an hour (B13a).
- **bandit** on `tools/dev_tls.py tools/dev_preflight.py`: clean (on `1f6c738`).
- **`make gate DRY=1`** (prints only): 9 changed paths; slow tests 2 of 171 files, 8 tests
  (`tests/meta/test_b13_gate.py` [3], `tests/meta/test_gates_catch_violations.py` [5], reached through
  `tools/`); **perf: no perf path changed**. Not run: owed (§7).
- **By hand, `tools/dev.sh` under macOS's `/bin/bash` 3.2**, cut just before `docker compose up` (the owner's
  stack holds the ports), in this worktree with a fresh `.env` from `.env.example`:
  - `DEV_TLS` unset: `.env` created, dev keys written, the preflight passes, `LIVE_WS_URL` not exported, exit 0.
  - `DEV_TLS=1`: "made a new CA and leaf", both paths printed, the preflight `--tls` passes over `.env`'s
    `ws://` line, `LIVE_WS_URL=wss://localhost:8001/v1/live`, exit 0. Keys `-rw-------`, certs `-rw-r--r--`.
  - `DEV_TLS=1` again: "kept the CA and leaf", and all four files' `shasum` are unchanged.
  - `DEV_TLS=yes`: `make dev: DEV_TLS must be 1 (the gateway over wss) or unset`, exit 1.
  - After the review fixes: the CA from `ce9bb23` (no EKU) was made again once ("made a new CA and leaf"), and
    then kept.
- **By hand, the room over wss** (scratchpad, not committed): `uvicorn b27c_app:make --factory` (the real
  `app.entrypoints.gateway.create_app` with the unit tests' fake ticket store, feed and source, one registered
  player) with `dev.sh`'s gateway flags (`--no-proxy-headers --no-access-log --ws-per-message-deflate false
  --ws-max-size 4096`) plus `--ssl-keyfile` / `--ssl-certfile`, on a free port. Uvicorn reported `running on
  https://127.0.0.1:<port>`. A `websockets` client trusting only `dev_tls_ca.pem`, with `VERIFY_X509_STRICT`:
  ```
  GET https://localhost:62184/healthz -> 200 {"status":"ok"}
  TLS: TLSv1.3 peer CN: localhost
  wss://localhost first frame: snapshot 0190f0a0-0000-7000-8000-000000000001 isRegistered True | second: you seq True
  ping -> pong
  wss://127.0.0.1 ping -> pong
  system trust only (no dev CA) -> refused: unable to get local issuer certificate
  plain ws:// on the TLS port -> refused: InvalidMessage
  ```
  Re-run on the final CA (with its EKU), same output. On that server, drop-frontend's way (Node v26.0.0) and
  curl:
  ```
  curl --cacert dev_tls_ca.pem https://localhost:<port>/healthz          -> {"status":"ok"}
  curl https://localhost:<port>/healthz                                 -> (60) unable to get local issuer certificate
  NODE_EXTRA_CA_CERTS=dev_tls_ca.pem node -e "https.get(…/healthz)"     -> 200 {"status":"ok"}
  node -e "https.get(…/healthz)"                                        -> error UNABLE_TO_VERIFY_LEAF_SIGNATURE
  NODE_EXTRA_CA_CERTS=dev_tls_ca.pem node nodews.mjs wss://localhost:<port>/v1/live?ticket=t0
                                                                        -> open, frame: snapshot, close 1005
  node nodews.mjs wss://localhost:<port>/v1/live?ticket=t1              -> error, close 1006
  ```

## 4. Reviews
**security-privacy** (the lead's panel) on `ce9bb23`: no BLOCKER, 1 MAJOR, 2 MINOR, 6 NIT. Every one was fixed
in `1f6c738` or is left below with a reason. **None open at BLOCKER or MAJOR.**
- **MAJOR 1: fixed.** Name constraints list DNS and IP names only, and the CA had no EKU. With
  `openssl verify -x509_strict`, a leaked dev CA key could sign an S/MIME leaf for any address, a clientAuth leaf
  with a URI SAN, and a codeSigning leaf, and all three verified.
  - Fix: the CA carries EKU `serverAuth` only, and `is_our_ca` requires it, so an older CA is made again.
  - Test: `test_ca_cannot_vouch_for_a_client` (mutual TLS refused; it fails with the EKU removed, checked by
    mutation).
  - README and the docstring now say what the limits hold for (TLS servers, in clients that apply a root's
    limits) and "trust it only in dev clients".
  - The reviewer notes that OpenSSL's `codesign` purpose still passes even with the CA's EKU. Verifiers that
    chain EKU through the CA refuse it; that wasn't tested.
- **MINOR 2: fixed.** `urlsplit` raised outside the `try` on `wss://[s3cret]:8001/v1/live`, printing a
  traceback with part of the value. It is now inside, and that URL and `wss://[::1:8001…` are test cases.
- **MINOR 3: fixed.** The no-leak test never reached the code that reads cert and key bytes (a mutation that
  printed them still passed). Added `test_tls_failures_after_reading_print_no_key_content` (key as cert, other
  key, other CA, encrypted key). `dev_tls`'s output test now reads stderr too.
- **NIT 5: fixed.** `load_pair` parses the key type and the extensions inside its `try`, so an odd pair is made
  again with no traceback (`test_rsa_pair_is_remade`).
- **NIT 6: fixed.** Certs are written with `O_EXCL` (0644), like the keys.
- **NIT 7: fixed.** `load_cert_chain` gets `password=lambda: b""`, so an encrypted key fails at once instead of
  prompting (in MINOR 3's test).
- **NIT 8: fixed.** The preflight accepts `localhost` and `127.0.0.1` only, since uvicorn binds 127.0.0.1. The
  leaf still names `::1`, as the spec asks.
- **NIT 4: left.** The DNS subtree `localhost` also permits `*.localhost`; OpenSSL accepts an `evil.localhost`
  leaf. Those names resolve to loopback, and an `excluded_subtrees=[".localhost"]` constraint is a compatibility
  risk on Apple's stack that wasn't tested. So the docs say "localhost (and names under it)" instead.
- **NIT 9: left, pre-existing.** uvicorn reads `UVICORN_HOST`, so a stray environment variable could move the
  API or the gateway off loopback in either mode. An explicit `--host 127.0.0.1` in `tools/dev.sh` would pin
  X9. Follow-up (§6).

## 5. Deviations
- Criterion 3's "exported before the first process" became "before the preflight" (the lead's scope; the
  preflight loads the settings first). The spec's Scope 2 and criterion 1 described one self-signed cert. With
  D2 = B they became the CA and the leaf, as the plan restates.
- Added beyond the spec, both in the plan: the CA's name constraints, and the preflight's pair and signature
  checks.

## 6. Follow-ups
- `tools/dev_keys._write_private` opens with `O_TRUNC`, which keeps an existing file's mode. `ensure_keys`
  rewrites a private key whose public half is missing, so a wider private file would stay wide. `dev_tls`
  avoids this (unlink + `O_EXCL`). Optional; take it in the next task that touches `tools/dev_keys.py`.
- `tools/dev.sh` passes an explicit `--host 127.0.0.1` to both uvicorns, so `UVICORN_HOST` can't move them off
  loopback (security NIT 9, pre-existing). A test in `test_dev_stack.py` would pin it. Take it in the next task
  that touches `tools/dev.sh`.

## 7. Board changes for the merge
The project-lead's close (text only, checked against the board), for /pm to apply after the merge. This session
doesn't edit `docs/tasks/README.md` or `docs/tasks/BACKLOG.md`. `<sha>` is the merge commit.

**Merge message:**
`Merge task/B27c: DEV_TLS=1 make dev serves the gateway over wss://localhost:8001/v1/live with a dev CA (name
constraints localhost/127.0.0.1/::1, EKU serverAuth, pathlen 0; 365 days) and a localhost leaf it signs (30 days,
renewed 7 days before the end) in gitignored tools/keys/ (keys 0600, never printed, never in a trust store);
dev.sh exports LIVE_WS_URL=wss://… before the preflight, and preflight --tls checks the files and the URL; folds
BACKLOG §4's database-port warning; no app/, contract, migration (0020), golden or dependency change, no perf
path; security-privacy MAJOR 1, MINOR 2-3, NITs 5-8 fixed (make gate owed at the owner's word)`

**BACKLOG §1, add at the end** (B22d's shape):
```
- [ ] **B27c** — review on `ce9bb23`: security-privacy 0 BLOCKER, 1 MAJOR, 2 MINOR, 6 NIT; ledger-money,
  concurrency-clock and contract-keeper not on the panel (no money, lock, clock or contract: `tools/`, unit tests,
  docs).
  - **Fix:** `1f6c738`: MAJOR 1 (the CA's EKU `serverAuth`, `is_our_ca` requires it), MINOR 2 (`urlsplit` inside
    the `try`), MINOR 3 (the no-leak test reaches the read bytes), NITs 5–8. No reviewer re-read the fixes.
  - **Runs:** see B27c's report §3 (`make check` 4,148 passed on `1f6c738`, green on `ce9bb23`, 1 skipped, 2 xfailed;
    the task's five test files 137 passed; bandit clean; `timing_scan`: no new clock read; `make gate DRY=1`: 2 of
    171 slow files, "perf: no perf path changed"). MAJOR 1's test fails with the EKU removed (mutation).
  - Merged `<sha>`; `make gate` owed (§3), no perf path. No BLOCKER or MAJOR open.
  - **Left:** NIT 4 (`*.localhost`) and NIT 9 (pre-existing `UVICORN_HOST`), both §4 No task yet
```

**BACKLOG §2, the F12e row** (`drop-frontend's F12e real-backend smoke of the live room over wss…`): replace its
tail ("waits on B27c's merge, then on drop-frontend: …") with:
> B27c merged `<sha>`: `DEV_TLS=1 make dev` serves the gateway at `wss://localhost:8001/v1/live`, and
> `POST /v1/live/ticket` hands out `wss://localhost:8001/v1/live?ticket=…`. The API stays
> `http://localhost:8000`. Trust the dev CA cert, which `make dev` prints:
> `/Users/bereketchane/Downloads/drop-backend/tools/keys/dev_tls_ca.pem` on the owner's checkout. Node, and
> Playwright's Node-side requests, use `NODE_EXTRA_CA_CERTS=<that path>`. A page's WebSocket runs in Playwright's
> browser, which doesn't read that variable (assumed, not run here), so set `ignoreHTTPSErrors: true` on that
> context. The leaf is `tools/keys/dev_tls_localhost.pem`. The CA is kept for 365 days. The leaf is renewed at
> `make dev` 7 days before its 30 days end, by the same CA, so nothing needs re-trusting. A new CA (expiry, a
> broken file, or a key with group or other bits) says "made a new CA and leaf (trust the new CA cert)". Nothing
> is installed in a trust store. The CA covers only TLS servers named localhost, 127.0.0.1 and ::1, and the
> gateway listens on 127.0.0.1. — waits on the owner's stack restarted with `DEV_TLS=1 make dev` (/pm; until
> then it serves `ws://`), then on drop-frontend: F12e opens the room over wss against it

**BACKLOG §3, new row** (B22d's shape):
```
- [ ] **B27c** (merged `<sha>`): `make gate` owed at the owner's word (27 Nov 2026), and its room proof by hand.
  - **Selection:** `make gate DRY=1` on `1f6c738`'s tree (9 changed paths): 2 of 171 slow files, 8 slow tests
    (`tests/meta/test_b13_gate.py` [3], `tests/meta/test_gates_catch_violations.py` [5], reached through `tools/`).
    "perf: no perf path changed"; no migration.
  - **Gate command:** `make gate DIFF=<sha>^1..<sha>`, or the combined `make gate DIFF=c6e974d..<sha>` (which also
    covers the rows from B21d's to B22d's). AC power, `make dev` stopped, alone, never beside a perf run.
  - **No perf row:** no perf path (`tools/`, unit tests, README, CLAUDE.md; nothing under `app/`).
  - **Ran instead:** see B27c's §1 row.
  - **By hand (D3 = A, criterion 4):** at the restart F12e needs (`DEV_TLS=1 make dev` on the owner's stack, /pm's),
    then `make seed-drop`: `POST /v1/live/ticket`'s `url` starts `wss://localhost:8001/`, a client trusting
    `tools/keys/dev_tls_ca.pem` gets the room's first frame (drop-frontend's F12e smoke counts), plain `make dev`
    unchanged. Proven here on free ports against the real gateway app with fake resources (report §3) — B27c
    report §3, criterion 4 — before the demo (assumed, as B22d's)
```

**BACKLOG §4:**
- **Remove** the folded row "`tools/dev_preflight.py` warns when a database URL's port differs from
  `POSTGRES_HOST_PORT`" (done in B27c: `port_warnings`, the variable and ports only, never a URL or a stop). The
  header says a ticked row goes once its task is merged, as B21h's close did.
- **Add in its place**, under "### No task yet" (no queued task touches `tools/dev.sh` or `tools/dev_keys.py`):
  > - [ ] `tools/dev.sh` passes an explicit `--host 127.0.0.1` to the API's and the gateway's uvicorn, so
  >   `UVICORN_HOST` in the environment can't move them off loopback (X9), pinned by a test in
  >   `tests/unit/test_dev_stack.py` — B27c security-privacy NIT 9 (pre-existing, left), report §4 — the next
  >   task that changes `tools/dev.sh`
  > - [ ] `tools/dev_keys._write_private` unlinks first and creates with `O_EXCL` (as `tools/dev_tls._write_key`),
  >   so a private key rewritten when its public half is missing can't keep a wider mode — B27c report §6
  >   (optional) — the next task that changes `tools/dev_keys.py`
  > - [ ] The dev CA's DNS constraint also permits `*.localhost` (OpenSSL accepts an `evil.localhost` leaf);
  >   `excluded_subtrees=[".localhost"]` would close it once Apple's stack (simulator) is checked with it —
  >   B27c security-privacy NIT 4 (left; the names resolve to loopback; the docs say "and names under it") —
  >   if a client outside dev is ever told to trust the CA

**README.md `## Next up`:** replace the bullets (keep the header paragraph) with the following. This text assumes
B27c merges first. If B22f merges first: "In flight: none", drop "merge B22f", and apply B22f's own close.
```
Updated 30 Nov 2026, main `<sha>` (contract 0.13.26, migration head 0020; next 0021). M1 left: B16b (the sender
ID). M2: B26b (V14). M3: B22e, B22f, B25 (V14); B23b, B23c. Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** [B22f](B22f/spec.md) — finished on `task/B22f` (review fixes `984aae1`; report written, not yet
  committed; contract 0.13.27): the owner's merge
- **Next:** [B26b](B26b/spec.md) part 1 — phase kinds served (`Phase.kind`: `DropDetail`, the snapshot, the lobby)
  (L as a whole, assumed from its scope; split at its scope, admin create with V14). After B22f's merge: both bump
  the contract. Perf owed (the lobby is `app/modules/live`)
- **Then (the owner's order, 30 Nov 2026, relayed by drop-frontend's PM: features and integration first):**
  [B22e](B22e/spec.md) — 0021's `registrations` index, Me's stats and onboarding; [B23b](B23b/spec.md);
  [B23c](B23c/spec.md) (022 asked at its plan); [B25](B25/spec.md). One at a time. [B21j](B21j/spec.md) later.
- **Alongside, own session:** none — every ready task bumps the contract or waits on perf; B16b waits on the sender ID
- **Your asks:** merge B22f; one quiet slot, deferred (30 Nov 2026): `make gate DIFF=c6e974d..<main>` (now B27c's
  too), then `make perf AB=788b43c`; B22e's D1; B21j's D1 or its top-up held; verify's wrong-try recount; rule 2,
  PRD; `endedAt`; join burst; KYC; `.env`.
- **Owed before launch:** §3 — demo: gates B21d…B22d and B27c, perf B20b…B20d, full verify, rule 2/11, PRD, B27b's
  `make dev`, B27c's wss room; staging: deploys, 0017, 0020, break count; paid production: B20e, KYC; pilot: B18
  A/B, B21a knee; launch: B12, the `registrations` index (B22e).
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.26 (0.13.18 first; 0.13.19 the bell; 0.13.20 with V5;
  0.13.22–0.13.26 told 29 Nov 2026); F12e → `DEV_TLS=1 make dev` (/pm), then drop-frontend; V5 → B21's deploy;
  V14 → B26b, B25; sender ID → B16b; 022 → B23c.
```

**Tell drop-frontend** (/pm), as the §2 row above:
- how to switch it on, and the URL tickets carry;
- the CA path to trust, and the leaf's;
- the Playwright caveat: a page's WebSocket runs in the browser, so use `ignoreHTTPSErrors`;
  `NODE_EXTRA_CA_CERTS` covers Node only;
- what renewal looks like, and that nothing goes in a trust store;
- the owner's stack serves `ws://` until /pm restarts it with `DEV_TLS=1`.

**Drift the lead noticed** (/pm's call): the worktree `.claude/worktrees/magical-yalow-bd54ca` is still on
`claude/b21a-2944b9`, while the board says there are no unmerged branches. B22f and B27c share no files, so their
merges won't conflict.

**Next (the lead):** B22f's merge (finished in its worktree), then `/task B26b` (the owner's order, scoped as a
split, phase kinds served first). It doesn't run alongside B22f: both bump the contract.

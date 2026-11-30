# B27c plan — `DEV_TLS=1 make dev`: the gateway over wss on localhost, with a dev CA

**auto-approved** (chain mode, /pm). D1–D3 and the fold below take the recommended answers under the owner's
standing approval (27 Nov 2026, "Yeah lets accept there recommendations"). Nothing here needs the owner: no money,
no golden file, no contract change, no protection removed (staging and production keep `config.py`'s explicit
`wss://` rule), no long run.

## Decisions
- **D1 = A — `DEV_TLS=1 make dev`.** Read by `tools/dev.sh` only, from the environment (not `.env`: the script
  doesn't read `.env` for itself). `1` turns it on; unset, empty or `0` is today's `make dev`; any other value stops
  the script with a line naming `DEV_TLS`. The script passes `--tls` to the preflight, so the switch has one reader.
  No Makefile change.
- **D2 = B — a dev CA and a localhost leaf it signs** (drop-frontend's answer, recorded in the spec). New
  `tools/dev_tls.py` (`python -m tools.dev_tls`), beside `tools/dev_keys.py`, which stays as it is (plain
  `make keys` and `make dev` write what they write today). Four files in `tools/keys/` (gitignored, dockerignored):

  | file | what |
  |---|---|
  | `dev_tls_ca.pem` | the CA cert: the file to trust (`NODE_EXTRA_CA_CERTS`, a simulator) |
  | `dev_tls_ca_key.pem` | the CA key, 0600 |
  | `dev_tls_localhost.pem` | the leaf cert uvicorn serves (`--ssl-certfile`) |
  | `dev_tls_localhost_key.pem` | the leaf key, 0600 (`--ssl-keyfile`) |

  - Keys: EC P-256 (quick to make, accepted by browsers, Node, OpenSSL and Apple's stack).
  - CA: `CA:true, pathlen:0` (critical), key usage `keyCertSign, cRLSign` (critical), **name constraints**
    (critical) permitting only `DNS:localhost`, `IP:127.0.0.1/32` and `IP:::1/128`, so a leaked dev CA key can't
    sign a cert any client would accept for another name; 365 days (a CA put on a simulator isn't re-installed
    monthly).
  - Leaf: `CN=localhost`, SANs exactly `DNS:localhost`, `IP:127.0.0.1`, `IP:::1`; `CA:false` (critical),
    `digitalSignature` (critical), EKU `serverAuth`, subject and authority key ids; 30 days.
  - Idempotent. The CA is kept while both its files load, the key matches the cert, it is our CA shape, its key
    file has no group or other bits and more than 7 days are left; else a new CA, and then a new leaf. The leaf is
    kept on the same terms plus: its SANs are exactly the three, and the current CA signed it; else a new leaf from
    the same CA. A kept run writes nothing (every file's bytes unchanged).
  - A key is written by unlinking the old file and creating the new one with `O_EXCL`, mode 0600: an existing
    wider file's mode can't carry over (`dev_keys._write_private` opens with `O_TRUNC`, which keeps an existing
    file's mode; out of scope here, noted as a follow-up).
  - The clock is a parameter (`now`); only `main()` reads it (B13a: the tests pass fixed instants).
  - Prints the CA cert's path and the leaf's, made or kept, and the leaf's last day. Never a key's content.
  - Nothing is installed in any trust store, and nothing tells the OS about the CA.
- **D3 = A — the end-to-end proof on the owner's stack is owed** (`DEV_TLS=1 make dev`, `make seed-drop`, a ticket
  from `POST /live/ticket` whose `url` starts `wss://localhost:8001/`, a client trusting `dev_tls_ca.pem` gets the
  room's first frame), as B27b's criterion 1: a worktree has no `.env` and the owner's stack holds 8000/8001.
  drop-frontend's F12e smoke covers the same path. Here, two proofs instead:
  1. a unit test (in `make check`): an in-memory TLS handshake (`ssl.MemoryBIO`, no socket, no server, no clock)
     between a server context holding the leaf and a strict client (`ssl.create_default_context(cafile=CA)`,
     hostname checked) for `localhost`, `127.0.0.1` and `::1`, and refused for another name;
  2. by hand, in the scratchpad (not committed): the real gateway app (`create_app` with the unit tests' fake
     resources) under uvicorn with `tools/dev.sh`'s gateway flags plus the leaf, on a free port, and a
     `websockets` client trusting only the CA opening `wss://localhost:<port>/v1/live?ticket=…` and getting a
     frame. The output goes in the report.
  D3 = B (a slow Testcontainers test) isn't taken: a slow test, a timed wait (B13a) and no more evidence than 1+2.
- **Fold (lead: take it): BACKLOG §4, "`tools/dev_preflight.py` warns when a database URL's port differs from
  `POSTGRES_HOST_PORT`"** (B27 security-privacy NIT). A warning, not a stop (exit code unchanged), on stderr,
  naming the variable and the two ports only, never a URL (they hold passwords: rule 11). Only for a URL whose host
  is loopback (`localhost`, `127.0.0.1`, `::1`); `POSTGRES_HOST_PORT` unset means compose's 5432. The four URLs:
  `DATABASE_URL`, `DATABASE_MIGRATOR_URL`, `DATABASE_READONLY_URL`, `GATEWAY_DATABASE_URL`. Kept apart from
  `problems()` (a new `warnings()`), so `problems()`'s callers and tests are unchanged.

## Criteria → tests (the spec's criteria, restated for D2 = B as the lead asked)
| # | criterion | test(s) |
|---|---|---|
| 1a | the CA is a CA for localhost only: `CA:true pathlen 0` critical, `keyCertSign`, name constraints | `tests/unit/test_dev_tls.py::test_ca_is_a_localhost_only_ca` |
| 1b | the leaf: SANs exactly localhost, 127.0.0.1, ::1; `CA:false`; `serverAuth`; signed by the CA | `::test_leaf_names_exactly_localhost_and_loopback`, `::test_leaf_is_a_server_cert_signed_by_the_ca` |
| 1c | both keys 0600, also when a wider file was there | `::test_keys_are_owner_only`, `::test_a_wider_key_is_replaced_owner_only` |
| 1d | a second run writes nothing and keeps all four files' bytes | `::test_second_run_keeps_every_file` |
| 1e | the leaf is made again (same CA) when expired, near expiry, other SANs, or not signed by the current CA; a new CA means a new leaf | `::test_expired_or_near_expiry_leaf_is_remade_by_the_same_ca` (parametrized), `::test_leaf_with_other_names_is_remade`, `::test_leaf_from_another_ca_is_remade`, `::test_near_expiry_ca_remakes_both`, `::test_broken_file_is_remade` |
| 1f | no key content in the output | `::test_output_names_paths_never_key_content` |
| 1g | a strict client accepts the chain for each name and refuses another (D2 = B's reason) | `::test_strict_client_accepts_each_name` (parametrized), `::test_strict_client_refuses_another_name` |
| 2a | preflight `--tls`: a good set passes | `tests/unit/test_dev_preflight.py::test_tls_good_set_passes` |
| 2b | missing CA cert / leaf / leaf key; a key wider than 0600; an expired leaf; a leaf and key that don't match; a leaf the CA didn't sign; a `ws://` URL; another port or a host the cert doesn't name: each stops with its line, naming the path or the variable | `::test_tls_missing_file_fails` (parametrized), `::test_tls_wide_key_fails` (parametrized), `::test_tls_expired_leaf_fails`, `::test_tls_mismatched_key_fails`, `::test_tls_leaf_not_from_the_ca_fails`, `::test_tls_url_must_be_wss_on_the_gateway` (parametrized) |
| 2c | no key content or URL value in its output | `::test_tls_output_has_no_key_content_or_url` |
| 2d | switch off: today's checks and output | the existing tests in `test_dev_preflight.py`, unchanged |
| 3a | `dev.sh` with the switch: makes the cert and exports `LIVE_WS_URL=wss://localhost:8001/v1/live` before the preflight (the lead's fix: "before the first process" is too late, the preflight loads `.env`'s `ws://`), passes `--tls` to it, and the gateway's one command line carries `--ssl-keyfile` / `--ssl-certfile` with `dev_tls.py`'s two paths | `tests/unit/test_dev_stack.py::test_dev_tls_makes_the_cert_and_exports_wss_before_preflight`, `::test_dev_tls_paths_match_dev_tls` |
| 3b | the printed lines: `https://…/healthz`, `wss://…/v1/live`, the CA cert's path and the leaf's; without the switch, the gateway's command and the printed lines are today's | `::test_dev_tls_prints_https_wss_and_both_cert_paths`, `::test_dev_without_tls_is_unchanged` (and `test_gateway_ws.py::test_dev_script_runs_the_gateway_with_the_safe_flags`, unchanged: still one gateway line) |
| 3c | `DEV_TLS` other than unset / empty / `0` / `1` stops the script; the script parses (`bash -n`) | `::test_dev_tls_other_value_stops`, `::test_dev_script_parses` |
| 3d | nothing under `app/` reads `DEV_TLS` | `::test_nothing_under_app_reads_dev_tls` |
| 4 | a wss client trusting the cert gets a ticket's room | D3 = A: owed on the owner's stack; 1g's handshake test; the scratch run in the report |
| 5 | no new dependency; no contract, migration (head 0020) or golden change; nothing under `app/` changes | `git diff --stat main..task/B27c` in the report |
| fold | a loopback database URL on another port than `POSTGRES_HOST_PORT` (default 5432) warns with the variable and the ports only; matching ports or a non-loopback host print nothing; exit code unchanged | `test_dev_preflight.py::test_port_mismatch_warns_with_names_and_ports_only`, `::test_matching_ports_or_remote_host_print_nothing` |

## Files
- **new** `tools/dev_tls.py` (~110 lines), `tests/unit/test_dev_tls.py`
- **changed** `tools/dev.sh` (the switch, the cert step and the export before the preflight, the gateway's TLS
  flags through a bash 3.2-safe array, the printed lines), `tools/dev_preflight.py` (`--tls`, `tls_problems()`,
  `warnings()`), `tests/unit/test_dev_preflight.py`, `tests/unit/test_dev_stack.py`, README.md (Setup),
  CLAUDE.md ("Commands": the `make dev` line only)
- **not changed:** anything under `app/`, `contracts/`, `migrations/`, `pyproject.toml`, `uv.lock`, the Makefile,
  `tools/dev_keys.py`, `.gitignore` (`tools/keys/` is already in it and in `.dockerignore`)
- No migration, no contract change, no golden change, no new dependency (`cryptography` 50.0.2 and `websockets`
  17.4 are in the lock; `ssl` is the standard library).

## Gates and review
- At the owner's word (27 Nov 2026, relayed by /pm): `make check` plus the new and changed test files
  (`-o faulthandler_timeout=600`, output to a file). `make gate` owed (BACKLOG §3) at the merge; it would reach
  `tests/unit` and `tests/meta` only (no slow test: `tools/` and docs).
- **No perf path**: nothing under `app/entrypoints/gateway.py` or `app/modules/live` changes. `make perf AB=main`
  not required. Load and chaos: none.
- Review: **security-privacy** (both keys 0600 and never printed; the files only in gitignored, dockerignored
  `tools/keys/`; name constraints; nothing in a trust store; the gateway stays on loopback: `dev.sh` passes no
  `--host`, so uvicorn binds 127.0.0.1, X9; staging and production unchanged; nothing under `app/` reads the
  switch; the fold's warning prints no URL).

## Risks
- **bash 3.2** (macOS `/bin/bash`): `"${arr[@]}"` on an empty array is an unbound-variable error under `set -u`;
  the gateway's flags use `${arr[@]+"${arr[@]}"}`. Checked by hand with `/bin/bash` (both switch states) and
  `bash -n` in a test.
- **One gateway line**: `test_gateway_ws.py` reads the one line of `dev.sh` naming the gateway's module, so the TLS
  flags ride on that line (no second branch, and no comment naming the module).
- **CA lifetime vs re-trust**: 365 days; a new CA (expiry, a broken file, a key with group or other bits) needs
  re-trusting where it was installed by hand. drop-frontend's Node and Playwright read the file's path, so a new CA
  at the same path needs nothing from them.
- **A LAN phone** would need the LAN IP in the SANs and a non-loopback bind, which X9's loopback rule refuses: not
  here.
- **API stays http** on 8000 (the spec's Not here): a page on `http://localhost:…` may open `wss://`; mixed-content
  rules only stop the reverse.

## Doc conflicts
None between documents. The spec disagrees with itself in two places, both restated above (the lead's scope):
Scope 2 and criterion 1 describe one self-signed cert where D2 = B makes a CA and a leaf; criterion 3's "exported
before the first process" is too late (the preflight loads the settings first).

## Board (for /pm at the merge; I don't edit README.md or BACKLOG.md)
BACKLOG §4's preflight-port row closes with this task; §2's F12e row moves to "waits on drop-frontend"; §3 gets
`make gate` owed and D3's by-hand room proof owed on the owner's stack. Exact text in the report's §7.

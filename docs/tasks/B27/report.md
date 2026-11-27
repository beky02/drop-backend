# B27 report — the dev stack starts

Branch `task/B27`, from `main` at ed772ba. Chain mode under /pm, parallel with B16e. D1 = B and D2 = A under the
owner's standing approval (27 Nov 2026), as in `plan.md`.

## What changed
- `app/shared/config.py`: all five `*_KEY_PATH` settings refuse an empty or blank value at load, naming the
  variable (`Path("")` is `.`, which the key loaders opened: the F26a crash). In `dev` and `test` with
  `TELEBIRR_MODE=mock`, an unset (not in `model_fields_set`) telebirr path becomes `DEV_KEYS_DIR /
  merchant_dev_private.pem` / `telebirr_mock_public.pem` (absolute, from the repo). An explicit value, even `None`,
  is kept. Staging, production and `TELEBIRR_MODE=real` get no default; their guards are unchanged.
- `tools/dev_preflight.py` (new), called by `tools/dev.sh` after `tools.dev_keys` and before `docker compose`:
  loads `Settings` as the processes do; exit 1 with `make dev: …` lines on a settings error (field and message
  only, never an input value), a `SettingsError` (unparsable JSON value), any key path that is set but not a
  readable file (`NAME=<path> is not a readable file: run `make keys`, or copy the line from .env.example`), an
  unset telebirr path, or a `POSTGRES_HOST_PORT` (environment over `.env`) that isn't a port number. Never opens a
  key; never prints text that looks like key content.
- `docker-compose.yml`: Postgres on `127.0.0.1:${POSTGRES_HOST_PORT:-5432}:5432` (`make up` uses the same file).
- `.env.example`: `POSTGRES_HOST_PORT=5432` with the D2 note (edit the four database URLs too); the key-path note.
  `README.md` (dev section) and `infra/README.md` (Payments, the worker's key note) read as built.
- `tests/unit/adapters/test_ports_conformance.py::test_build_requires_keys` now passes explicit `None` paths (the
  test env would otherwise get the dev default).

No contract, migration, golden, money, lock or clock change. No new dependency: `dotenv` is python-dotenv, already
locked through pydantic-settings (the reader the settings use).

## Criteria ↔ evidence
| # | Criterion | Evidence |
|---|---|---|
| 1 | preflight: empty, directory, missing → exit 1 naming the variable and `make keys`; dev keys → 0; no key content | `tests/unit/test_dev_preflight.py` (empty / directory / missing × 5 vars, dev keys pass, no key content, pasted PEM not echoed, settings and JSON errors hide values, bad port in env and `.env`): pass. By hand: `TELEBIRR_PRIVATE_KEY_PATH= python -m tools.dev_preflight` → `make dev: telebirr_private_key_path: Value error, TELEBIRR_PRIVATE_KEY_PATH is set but empty: unset it or name a key file (dev: `make keys`)`, exit 1; `TELEBIRR_PUBLIC_KEY_PATH=tools` → `make dev: TELEBIRR_PUBLIC_KEY_PATH=tools is not a readable file: run `make keys`, or copy the line from .env.example`, exit 1; defaults → exit 0. **Not run by hand:** `tools/dev.sh` itself with an empty key in `.env` (this worktree has no `.env`, and creating one was declined); the step it runs is the one checked above, and `set -e` stops the script there. Owed to the owner, once, on their own `.env`. |
| 2 | settings: empty refused; dev/test+mock default; real unset; staging/production no default, guards hold | `tests/unit/test_dev_key_defaults.py` (empty and blank × 5 vars, dev and test defaults absolute under `DEV_KEYS_DIR`, explicit path and `None` kept, real mode unset, staging gets no default and still refuses `tools/keys/`, staging/production never reach the default) and the existing `test_production_refuses_missing_or_dev_keys`: pass |
| 3 | compose port reads `POSTGRES_HOST_PORT`, default 5432, loopback | `tests/unit/test_dev_stack.py::test_postgres_port_is_configurable_and_loopback` and `::test_every_compose_port_is_loopback`: pass. By hand: `POSTGRES_HOST_PORT=5433 docker compose config` → `host_ip: 127.0.0.1, target: 5432, published: "5433"`; unset → `published: "5432"`. The reviewer tried `0.0.0.0:5432`, `[::]:5432`, `:5432` etc.: compose refuses each (an extra colon lands in the host IP), never binds publicly |
| 4 | docs read as built; no new dependency | the diff; `uv.lock` untouched |

`make check`: green (ruff, mypy, unit + golden + contract tests, import-linter 6 kept / 0 broken) on 9001684.

## Review: security-privacy
No BLOCKER, no MAJOR. Confirmed: no default outside dev/test+mock; staging and production guards unchanged
(`setattr` adds the two fields to `model_fields_set`, which no key-path guard reads, and only in dev/test); no
setting values in the preflight's output; compose stays loopback for any value. Fixed: MINOR 1 (`SettingsError`
gave a traceback), MINOR 2 (a PEM pasted into a path variable would have been echoed; now `<not a path: it looks
like key content>`, and `is_file()`'s `OSError` on such a value is caught), NIT (a non-numeric
`POSTGRES_HOST_PORT` is named before compose). Left: the NIT's suggestion to warn when `DATABASE_URL`'s port
differs from `POSTGRES_HOST_PORT` (D2 = A says edit by hand; a follow-up if it bites).

## Deviations
- No project-lead scope or close step: /pm's spec carried the scope, and B16e keeps the board files in this run.
- Outside dev, a fresh checkout without `make keys` now fails in `load_private_key` with a `FileNotFoundError`
  naming the dev key path instead of the adapter's "set …" message (the path now defaults). `make dev` catches it
  first through the preflight.

## Gates not run (owed)
- `make gate` on `task/B27` against `main` at ed772ba (`make gate`, or after the merge `make gate DIFF=ed772ba..<merge>`):
  `docker-compose.yml` is a fallback file, so it selects every slow test (~30+ min), on AC power, alone on the
  machine. Not run at the owner's word (27 Nov 2026). `make perf AB=main`: not required (no perf path).
- `tools/dev.sh` by hand with `TELEBIRR_PRIVATE_KEY_PATH=` in `.env` (criterion 1's last clause): the owner, once.

## Board changes for the merge (for /pm; this run doesn't edit the board)
- BACKLOG §3 (owed runs): "B27: `make gate` (every slow test: compose is a fallback file), base ed772ba, at the
  owner's word" and "B27: `make dev` by hand with an empty `TELEBIRR_PRIVATE_KEY_PATH` in `.env`, owner".
- BACKLOG (follow-up, optional): the preflight warns when a database URL's port differs from `POSTGRES_HOST_PORT`.
- README Next up: B27 done; drop-frontend's real-backend e2e (F26a smoke, F27) unblocked once the owner's `.env`
  has the right key paths (or none: dev defaults now apply) and, beside a local Postgres, `POSTGRES_HOST_PORT=5433`
  plus the four URLs.

# B27 — The dev stack starts: key paths checked early, mock defaults, the Postgres port

**Status:** proposed 27 Nov 2026 by /pm from drop-frontend's F26a report (its real-backend smoke: `make dev`'s API
died at startup with `IsADirectoryError: [Errno 21] Is a directory: '.'`); the owner said "let's do it" (27 Nov
2026, relayed by /pm). Not approved yet: approved at its plan gate (D1, D2).
**Depends on:** none
**Blocks:** no task in this repo. drop-frontend's real-backend e2e (F26a's `e2e/live-backend.smoke.ts`, F27) runs
against this repo's `make dev`.
**Read first:** CLAUDE.md (rule 11; "Commands": `make dev`, `make keys`), `tools/dev.sh`, `tools/dev_keys.py`,
`app/shared/config.py` (`telebirr_private_key_path`, `telebirr_public_key_path`, `_KEY_PATHS`, `DEV_KEYS_DIR`,
`_is_dev_key`, the staging and production guards), `app/adapters/telebirr/__init__.py` (`build_telebirr`'s "set …"
error), `app/adapters/telebirr/signing.py` (`load_private_key`), `docker-compose.yml`, `.env.example`,
`tests/unit/test_dev_stack.py`, `tests/unit/test_shared_basics.py`, `infra/README.md` (:139), and drop-frontend's
`docs/tasks/F26a/report.md` ("Gaps": the trace)

## Goal
`make dev` on a fresh or stale checkout either starts the API or stops before Docker with a message that names the
variable and the fix, and a machine whose own Postgres holds 5432 can run the stack beside it.

## Scope
1. **Fail early (`tools/dev.sh`).** After `tools.dev_keys` and before `docker compose up`, check the effective
   `TELEBIRR_PRIVATE_KEY_PATH` and `TELEBIRR_PUBLIC_KEY_PATH` (the environment over `.env`, as the settings read
   them): set but empty, or not a readable file → exit 1 with a message naming the variable and the fix (`make
   keys`, or the `.env.example` line). It prints the path (a dev key path is no secret), never a key's content
   (rule 11). The cause today: an empty value reads as `Path("")`, which is `.`, and the adapter opens it. Where
   the check lives is the plan's call (assumed: a small Python preflight that loads `Settings` itself, so the
   script and the settings can't disagree and it is unit-tested; macOS ships bash 3.2).
2. **Settings (`app/shared/config.py`).** An empty `TELEBIRR_*_KEY_PATH` is refused at load (a `ValueError`
   naming the variable), never read as `.`. In `dev` and `test` with `TELEBIRR_MODE=mock`, an unset path defaults
   to the dev key `make keys` writes, `tools/keys/merchant_dev_private.pem` and `tools/keys/telebirr_mock_public.pem`
   (the files `.env.example` names), resolved from the repo (`DEV_KEYS_DIR`), not the working directory. Never in
   `staging` or `production`, whose guards don't change (staging refuses `tools/keys/` paths; production requires
   `TELEBIRR_MODE=real` and production keys). With `TELEBIRR_MODE=real` an unset path stays unset (the adapter's
   "set …" error).
3. **Compose.** The Postgres port is `127.0.0.1:${POSTGRES_HOST_PORT:-5432}:5432` (still loopback only: B09 review
   X9, `test_every_compose_port_is_loopback`); `.env.example` gains `POSTGRES_HOST_PORT=5432` with a comment.
   `make up` uses the same file. The four database URLs name the port too: D2.
4. **Tests** (fast, unit) for 1 and 2, and the compose line (read from the YAML, no Docker).

Not here: Redis's or the mock's ports, the JWT and admin key paths (unless D1 = B), any `make` target.

## Criteria
1. The preflight: an empty value, a directory and a missing file each exit 1 with a message naming the variable and
   `make keys`; the dev keys exit 0; no key content in its output (unit tests). `make dev` with
   `TELEBIRR_PRIVATE_KEY_PATH=` in `.env` stops before Docker starts (by hand once, quoted in the report).
2. The settings: an empty path is refused naming the variable; unset in `dev` and in `test` with mock → the two dev
   keys (absolute, under `DEV_KEYS_DIR`); unset with `TELEBIRR_MODE=real` → unset; `staging` and `production` get
   no default and their existing refusals still hold (each tested).
3. Compose: the Postgres port entry reads `POSTGRES_HOST_PORT` with the 5432 default and stays loopback (a unit
   test beside `test_every_compose_port_is_loopback`); `docker compose config` with `POSTGRES_HOST_PORT=5433`
   publishes `127.0.0.1:5433` (by hand, quoted).
4. `.env.example`'s comments and `infra/README.md`'s dev note read as built. No new dependency.

## Open decisions (the owner's, at the plan gate)
- **D1** — the empty-path refusal and the preflight cover: **A** the two telebirr paths, as asked; **B** all five
  `_KEY_PATHS` (`JWT_PRIVATE_KEY_PATH`, `JWT_PUBLIC_KEY_PATH` and `ADMIN_JWT_PUBLIC_KEY_PATH` read `""` as `.` the same
  way; the same check, a few more test cases).
- **D2** — a changed `POSTGRES_HOST_PORT`: **A** also means editing the four database URLs in `.env`
  (`DATABASE_URL`, `DATABASE_MIGRATOR_URL`, `DATABASE_READONLY_URL`, `GATEWAY_DATABASE_URL`; a comment in
  `.env.example` says so); **B** in `dev` and `test` the settings build those URLs' port from `POSTGRES_HOST_PORT`
  when they are unset, and `.env.example` drops its four URL lines.

## Gates
`make gate` (B13b), owed at the owner's word (no `make gate` / `make perf` / `make verify` runs for now, 27 Nov
2026): `docker-compose.yml` is a fallback file, so it selects **every** slow test (~2,181, ~30+ min), on AC power,
alone on the machine. Until then: `make check` and the new unit tests. **`make perf AB=main` not required**: no
perf-path file (`config.py`, `dev.sh`, compose and `.env.example` aren't perf paths; assumed, `make gate DRY=1`
prints it). B13a: no clock read or deadline expected. Review: **security-privacy** (dev keys never defaulted
outside `dev` and `test`, the staging and production guards unchanged, no key content printed). No money, lock,
clock or contract change: no ledger-money, concurrency-clock or contract-keeper.

## Size
S (~45–60 min + gates): four files (`tools/dev.sh`, `app/shared/config.py`, `docker-compose.yml`, `.env.example`),
a preflight module if the plan takes it, two test files; no contract, no migration, no golden. It shares no file
with B16e or B19b (`contracts/`, `app/modules/{users,drops,public_log}` and their tests); the one risk is a B16e
plan that puts the rename's 30 days in a setting (`config.py`, `.env.example`): a small merge.

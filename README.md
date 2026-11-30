# drop-backend

Backend for **DROP** — live product drops as a telebirr mini-app. FastAPI · PostgreSQL · Redis.

- Start here: [KICKOFF.md](KICKOFF.md) · rules for Claude Code: [CLAUDE.md](CLAUDE.md)
- Design: [docs/tdd.md](docs/tdd.md) · Product: [docs/prd.md](docs/prd.md) · API: [contracts/](contracts/)

## Setup
Needs [uv](https://docs.astral.sh/uv/) and Docker (Docker Desktop on macOS).

```bash
make install    # uv sync (Python 3.12 + all deps)
make dev        # postgres, redis, telebirr-mock, sms-sink + api :8000, gateway :8001, engine, worker
```

`make dev` creates `.env` from `.env.example` if it's missing. Ctrl-C stops the four processes;
`make down` stops the containers.
Before Docker starts it checks that the settings load and every `*_KEY_PATH` names a readable file
(`tools/dev_preflight.py`); a failure names the variable and the fix (`make keys`). A local Postgres already on
5432? Set `POSTGRES_HOST_PORT=5433` in `.env` and the same port in its four database URLs.
Once the containers are up it migrates the dev database to head (`tools/dev_migrate.py`, as `make migrate`), so
an empty or older database needs no extra step. A database at a revision this checkout doesn't have (another
branch's migration) stops `make dev` before the processes, with the revision named.

```bash
DEV_TLS=1 make dev          # the same, with the gateway on wss://localhost:8001/v1/live (the API stays http)
```

`DEV_TLS=1` (B27c) makes a dev CA and a localhost cert it signs in `tools/keys/` (`tools/dev_tls.py`; gitignored,
keys 0600, kept while valid, the leaf renewed a week before its 30 days end), serves the gateway with it and hands
out `wss://` tickets (`LIVE_WS_URL`, over `.env`'s `ws://` line). It prints the CA cert's path: trust that file in
the client (`NODE_EXTRA_CA_CERTS=…/tools/keys/dev_tls_ca.pem`, Playwright, a simulator). Nothing is installed in
the system trust store. The CA is limited to TLS servers named `localhost` (and names under it), `127.0.0.1`
and `::1` (name constraints and a `serverAuth`-only EKU) in clients that apply a root's limits (OpenSSL, Node):
trust it only in dev clients.

```bash
make seed-drop              # a SCHEDULED drop starting in 5 min and a LIVE one (runs make seed first)
make seed-drop MINUTES=15   # the SCHEDULED one starts 15 min from now (at least 1)
```

`make seed` is idempotent and times its drops from its first run; `make seed-drop` adds two fresh drops on every
call, on the seed phone, and prints their codes, ids, start and deadline. Both are dev/test only (`DROP_ENV` and
the database's `deployment` row) and switch `PAID_BIDDING_ENABLED` on first.

## Gates
```bash
make check      # ~5 s: ruff, mypy (changed files), unit + golden + contract tests, import-linter
make verify     # full: + mypy all, Testcontainers integration, gate self-tests, contract drift, bandit, pip-audit
make golden     # regenerate contracts/golden and fail if anything changed
make openapi    # dump build/openapi.generated.json and diff routes vs contracts/openapi.yaml
```

`make help` lists every target.

#!/usr/bin/env bash
# make dev: infra in Docker, the four processes locally with reload. Ctrl-C stops everything.
set -euo pipefail
cd "$(dirname "$0")/.."

[ -f .env ] || { cp .env.example .env; echo "created .env from .env.example"; }

uv run --frozen python -m tools.dev_keys  # dev-only JWT / merchant / telebirr-mock keys (idempotent)
uv run --frozen python -m tools.dev_preflight  # B27: settings load, key paths are files; else stop here
DROP_UID="$(id -u)" DROP_GID="$(id -g)" docker compose up -d --wait postgres redis telebirr-mock sms-sink
# B27b: alembic upgrade head, as `make migrate` (it loads .env: 0001 reads DROP_ENV from the process env only);
# a database at a revision this checkout doesn't know stops here, before the processes
(set -a; . ./.env; set +a; uv run --frozen python -m tools.dev_migrate)

pids=()
cleanup() {
  trap - INT TERM EXIT
  echo "stopping api, gateway, engine, worker…"
  kill "${pids[@]}" 2>/dev/null || true
  wait 2>/dev/null || true
}
trap cleanup INT TERM EXIT

export LOG_JSON="${LOG_JSON:-false}"

uv run --frozen uvicorn app.entrypoints.api:app --no-proxy-headers --reload --reload-dir app --port 8000 & pids+=($!)
uv run --frozen uvicorn app.entrypoints.gateway:app --no-proxy-headers --no-access-log --ws-per-message-deflate false --ws-max-size 4096 --reload --reload-dir app --port 8001 & pids+=($!)
uv run --frozen watchfiles --filter python "python -m app.entrypoints.engine" app & pids+=($!)
uv run --frozen arq app.entrypoints.worker.WorkerSettings --watch app & pids+=($!)

echo "api      http://localhost:8000/healthz   (docs: /docs)"
echo "gateway  http://localhost:8001/healthz   ws://localhost:8001/v1/live"
echo "telebirr http://localhost:9090/healthz   sms-sink http://localhost:9091/messages"
wait

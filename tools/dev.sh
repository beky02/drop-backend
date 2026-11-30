#!/usr/bin/env bash
# make dev: infra in Docker, the four processes locally with reload. Ctrl-C stops everything.
# DEV_TLS=1 make dev (B27c): the gateway serves wss://localhost:8001/v1/live with a dev CA's localhost cert
# (tools/dev_tls.py, in tools/keys/; nothing goes in a system trust store). The API stays http on 8000.
set -euo pipefail
cd "$(dirname "$0")/.."

case "${DEV_TLS:-}" in
  "" | 0) tls=false ;;
  1) tls=true ;;
  *) echo "make dev: DEV_TLS must be 1 (the gateway over wss) or unset" >&2; exit 1 ;;
esac

[ -f .env ] || { cp .env.example .env; echo "created .env from .env.example"; }

uv run --frozen python -m tools.dev_keys  # dev-only JWT / merchant / telebirr-mock keys (idempotent)
preflight=()
gateway_tls=()
if [ "$tls" = true ]; then
  uv run --frozen python -m tools.dev_tls  # dev CA + localhost cert, kept while fit (idempotent)
  export LIVE_WS_URL="wss://localhost:8001/v1/live"  # beats .env's ws:// line, for the preflight and every process
  preflight=(--tls)
  gateway_tls=(--ssl-keyfile tools/keys/dev_tls_localhost_key.pem --ssl-certfile tools/keys/dev_tls_localhost.pem)
fi
# B27: settings load, key paths are files (B27c: and the TLS files with DEV_TLS=1); else stop here.
# `${a[@]+"${a[@]}"}`: an empty array under `set -u` is an error in macOS's bash 3.2
uv run --frozen python -m tools.dev_preflight ${preflight[@]+"${preflight[@]}"}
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
uv run --frozen uvicorn app.entrypoints.gateway:app --no-proxy-headers --no-access-log --ws-per-message-deflate false --ws-max-size 4096 --reload --reload-dir app --port 8001 ${gateway_tls[@]+"${gateway_tls[@]}"} & pids+=($!)
uv run --frozen watchfiles --filter python "python -m app.entrypoints.engine" app & pids+=($!)
uv run --frozen arq app.entrypoints.worker.WorkerSettings --watch app & pids+=($!)

echo "api      http://localhost:8000/healthz   (docs: /docs)"
if [ "$tls" = true ]; then
  echo "gateway  https://localhost:8001/healthz  wss://localhost:8001/v1/live"
  echo "dev TLS  CA cert (trust this one) $PWD/tools/keys/dev_tls_ca.pem"
  echo "         leaf cert $PWD/tools/keys/dev_tls_localhost.pem"
else
  echo "gateway  http://localhost:8001/healthz   ws://localhost:8001/v1/live"
fi
echo "telebirr http://localhost:9090/healthz   sms-sink http://localhost:9091/messages"
wait

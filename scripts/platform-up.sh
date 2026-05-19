#!/usr/bin/env bash
# Boot OSB API + Sovereign + auth-service together for a manual demo.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VENV="$ROOT/.venv"
PY="$VENV/bin/python"

if [[ ! -x "$PY" ]]; then
  echo "venv not found at $VENV — run 'make install' first." >&2
  exit 1
fi

pids=()
cleanup() {
  echo
  echo "Shutting down platform..."
  for p in "${pids[@]:-}"; do
    kill "$p" 2>/dev/null || true
  done
  wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM

OSB_BACKEND=memory OSB_PORT=8080 "$PY" -m osb.main &
pids+=($!)

OSB_BACKEND=memory SOVEREIGN_PORT=9090 "$PY" -m sovereign.main &
pids+=($!)

(
  cd "$ROOT/auth-service" && \
  AUTH_LISTEN=127.0.0.1:7070 AUTH_KEYS="demo-key:demo-secret" cargo run --quiet
) &
pids+=($!)

sleep 2
echo
echo "OSB:        http://127.0.0.1:8080/v2/catalog   (basic auth broker:broker, header X-Broker-API-Version: 2.16)"
echo "Sovereign:  http://127.0.0.1:9090/healthz"
echo "auth-svc:   http://127.0.0.1:7070/healthz"
echo
echo "Ctrl-C to stop."
wait

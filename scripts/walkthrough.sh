#!/usr/bin/env bash
# End-to-end OSB lifecycle exercised against a freshly-booted broker.
# Self-contained — boots `osb.main` itself, runs curl through the lifecycle,
# tears the server down on exit.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VENV="$ROOT/.venv"
PY="$VENV/bin/python"

BASE=${BASE:-http://127.0.0.1:8080}
AUTH=(-u broker:broker -H "X-Broker-API-Version: 2.16" -H "Content-Type: application/json")
IID=demo-$$

say() { printf '\n\033[1;36m▶ %s\033[0m\n' "$*"; }

if [[ ! -x "$PY" ]]; then
  echo "venv not found at $VENV — run 'make install' first." >&2
  exit 1
fi

server_pid=""
if ! curl -fsS "$BASE/v2/catalog" -u broker:broker -H "X-Broker-API-Version: 2.16" >/dev/null 2>&1; then
  say "Booting broker (OSB_BACKEND=memory) on :8080"
  OSB_BACKEND=memory OSB_PORT=8080 "$PY" -m osb.main >/tmp/osb-walkthrough.log 2>&1 &
  server_pid=$!
  trap 'kill $server_pid 2>/dev/null || true; wait 2>/dev/null || true' EXIT
  # Wait up to 10s for /v2/catalog to come up.
  for _ in $(seq 1 50); do
    sleep 0.2
    if curl -fsS "${AUTH[@]}" "$BASE/v2/catalog" >/dev/null 2>&1; then break; fi
  done
fi

say "GET catalog"
curl -fsS "${AUTH[@]}" "$BASE/v2/catalog" | head -c 400; echo

say "PUT provision $IID (async)"
PROV_BODY=$(curl -fsS "${AUTH[@]}" -X PUT "$BASE/v2/service_instances/$IID?accepts_incomplete=true" \
  -d '{"service_id":"svc-edge-cdn","plan_id":"plan-edge-cdn-default","parameters":{"origin":"https://app.example.com"}}')
echo "$PROV_BODY"
OP=$(echo "$PROV_BODY" | "$PY" -c 'import json,sys; print(json.loads(sys.stdin.read())["operation"])')

say "Poll last_operation until terminal"
for i in $(seq 1 20); do
  STATE=$(curl -fsS "${AUTH[@]}" "$BASE/v2/service_instances/$IID/last_operation?operation=$OP" \
    | "$PY" -c 'import json,sys; print(json.loads(sys.stdin.read())["state"])')
  echo "  attempt $i: $STATE"
  [[ "$STATE" == "succeeded" || "$STATE" == "failed" ]] && break
  sleep 0.5
done

say "GET fetch-instance"
curl -fsS "${AUTH[@]}" "$BASE/v2/service_instances/$IID"; echo

say "PATCH update (change cache_ttl)"
curl -fsS "${AUTH[@]}" -X PATCH "$BASE/v2/service_instances/$IID?accepts_incomplete=true" \
  -d '{"service_id":"svc-edge-cdn","parameters":{"origin":"https://app.example.com","cache_ttl":300}}'
echo
sleep 0.5

say "PUT binding"
curl -fsS "${AUTH[@]}" -X PUT "$BASE/v2/service_instances/$IID/service_bindings/b-1" \
  -d '{"service_id":"svc-edge-cdn","plan_id":"plan-edge-cdn-default"}'; echo

say "GET fetch-binding"
curl -fsS "${AUTH[@]}" "$BASE/v2/service_instances/$IID/service_bindings/b-1"; echo

say "DELETE binding"
curl -fsS "${AUTH[@]}" -X DELETE "$BASE/v2/service_instances/$IID/service_bindings/b-1?service_id=svc-edge-cdn&plan_id=plan-edge-cdn-default" -w 'HTTP %{http_code}\n'

say "DELETE instance (async)"
curl -fsS "${AUTH[@]}" -X DELETE "$BASE/v2/service_instances/$IID?service_id=svc-edge-cdn&plan_id=plan-edge-cdn-default&accepts_incomplete=true" -w '\nHTTP %{http_code}\n'
sleep 1

say "GET last_operation after deprovision (expect 410)"
curl -sS "${AUTH[@]}" "$BASE/v2/service_instances/$IID/last_operation" -w '\nHTTP %{http_code}\n'

say "All steps complete."

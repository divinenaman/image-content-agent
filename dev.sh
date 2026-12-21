#!/usr/bin/env bash
# Run the backend (port 8000) and the frontend (port 5173) together.
# Ctrl+C stops both. Backend output is also written to backend.log.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
PY="$ROOT/backend/.venv/bin/python"

if [[ ! -x "$PY" ]]; then
  echo "Missing $PY. Run: cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
  exit 1
fi
if [[ ! -d "$ROOT/frontend/node_modules" ]]; then
  echo "Installing frontend dependencies..."
  (cd "$ROOT/frontend" && npm install)
fi
for port in 8000 5173; do
  if lsof -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "Port $port is already in use. Stop that process first." >&2
    exit 1
  fi
done

pids=()
cleanup() {
  trap - INT TERM EXIT
  echo "Stopping..."
  # the whole process group: npm/vite and python run as grandchildren
  kill 0 2>/dev/null || true
}
trap cleanup INT TERM EXIT

echo "Backend  -> http://127.0.0.1:8000 (log: backend.log)"
(cd "$ROOT/backend" && "$PY" ../workspace/serve.py 2>&1 | tee "$ROOT/backend.log") &
pids+=($!)

echo "Frontend -> http://localhost:5173"
(cd "$ROOT/frontend" && npm run dev) &
pids+=($!)

# stop everything as soon as either side exits (polling: macOS bash 3.2 has no wait -n)
while kill -0 "${pids[0]}" 2>/dev/null && kill -0 "${pids[1]}" 2>/dev/null; do
  sleep 1
done

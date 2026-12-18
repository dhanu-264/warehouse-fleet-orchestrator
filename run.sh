#!/usr/bin/env bash
# One-command launcher: sets up Python + dashboard if needed, picks a free port,
# starts the server and opens the browser straight into the narrated live demo.
#   ./run.sh            # live demo
#   NODEMO=1 ./run.sh   # open the plain dashboard instead
#   PORT=9000 ./run.sh  # preferred port (next free one is used if busy)
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-python3}"
command -v "$PY" >/dev/null || { echo "python3 not found - install Python 3.11+ (brew install python@3.13)"; exit 1; }
command -v node >/dev/null || { echo "node not found - install it first (brew install node)"; exit 1; }

if [ ! -d .venv ]; then echo "==> creating virtual environment"; "$PY" -m venv .venv; fi
# shellcheck disable=SC1091
source .venv/bin/activate
if ! python -c "import fastapi, langgraph, sqlalchemy" 2>/dev/null; then
  echo "==> installing Python dependencies"; pip install -q -r requirements.txt
fi

if [ ! -f frontend/dist/index.html ] || [ -n "$(find frontend/src -newer frontend/dist/index.html -print -quit 2>/dev/null)" ]; then
  echo "==> building dashboard"
  (cd frontend && npm install --no-audit --no-fund --loglevel=error && npm run build --silent)
fi

PORT="${PORT:-8000}"
while lsof -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; do PORT=$((PORT + 1)); done

URL="http://localhost:$PORT/"
[ -z "${NODEMO:-}" ] && URL="${URL}?demo=1"
echo "==> dashboard: $URL   (Ctrl+C to stop)"
( sleep 2; (open "$URL" || xdg-open "$URL") >/dev/null 2>&1 || true ) &
cd backend
exec python -m uvicorn app.main:app --port "$PORT"

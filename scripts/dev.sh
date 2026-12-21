#!/usr/bin/env bash
# Start the API (:8000) and the UI (:5173). SQLite and in-process background jobs: no Docker, Postgres or Redis.
# Used by `make dev` and by the GitHub Codespaces config. Pass --no-seed to skip the demo account.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p data

python -c "import fastapi, uvicorn" 2>/dev/null || python -m pip install --quiet -r backend/requirements-dev.txt
[ -d frontend/node_modules ] || (cd frontend && npm ci --no-audit --no-fund)

# A stable local signing key (kept in the git-ignored data/ folder) so logins survive a restart.
if [ ! -s data/.dev-secret ]; then
  python -c "import secrets; print(secrets.token_urlsafe(48))" > data/.dev-secret
  chmod 600 data/.dev-secret
fi
export TDB_SECRET_KEY="$(cat data/.dev-secret)"
export TDB_JOBS_MODE="${TDB_JOBS_MODE:-thread}"

python -m uvicorn backend.main:app_factory --factory --host 0.0.0.0 --port 8000 &
API_PID=$!
trap 'kill "$API_PID" 2>/dev/null || true' EXIT

for _ in $(seq 1 60); do
  curl -fs http://127.0.0.1:8000/api/health >/dev/null 2>&1 && break
  sleep 0.5
done

if [ "${1:-}" != "--no-seed" ]; then python scripts/seed_demo.py || echo "(demo seeding skipped)"; fi

cd frontend
exec npm run dev -- --host 0.0.0.0 --port 5173

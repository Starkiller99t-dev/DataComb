#!/usr/bin/env bash
# Install what is needed to run and test the project: Python deps and Node deps.
# The browser for the end-to-end test is installed by `make e2e`, so a fresh Codespace starts fast.
set -euo pipefail
cd "$(dirname "$0")/.."
python -m pip install --quiet -r backend/requirements-dev.txt
(cd frontend && npm ci --no-audit --no-fund)
echo "Setup done. Start the app with:  make dev"

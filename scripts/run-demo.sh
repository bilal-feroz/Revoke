#!/usr/bin/env bash
# Starts the REVOKE gateway and console on http://127.0.0.1:8000. No credentials needed.
# First run creates backend/.venv, installs the pinned dependencies and builds the console.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
port="${REVOKE_PORT:-8000}"
if [ -x "$root/backend/.venv/Scripts/python.exe" ]; then python="$root/backend/.venv/Scripts/python.exe"; else python="$root/backend/.venv/bin/python"; fi

if [ ! -x "$python" ]; then
  echo "Creating backend/.venv and installing dependencies"
  "$(command -v python3 || command -v python)" -m venv "$root/backend/.venv"
  if [ -x "$root/backend/.venv/Scripts/python.exe" ]; then python="$root/backend/.venv/Scripts/python.exe"; fi
  "$python" -m pip install --quiet --disable-pip-version-check -r "$root/backend/requirements.txt"
fi

if [ ! -f "$root/frontend/dist/index.html" ]; then
  echo "Building the console"
  (cd "$root/frontend" && npm install --no-audit --no-fund && npm run build)
fi

printf '\nConsole  http://127.0.0.1:%s\nMCP      http://127.0.0.1:%s/mcp\nStop with Ctrl+C\n\n' "$port" "$port"
exec "$python" -m uvicorn app.main:app --app-dir "$root/backend" --host 127.0.0.1 --port "$port" --log-level warning

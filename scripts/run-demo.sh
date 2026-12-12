#!/usr/bin/env bash
# Starts the REVOKE gateway and console on http://127.0.0.1:8000. No credentials needed.
# First run creates backend/.venv, installs the pinned dependencies and builds the console.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
port="${REVOKE_PORT:-8000}"
if [ -x "$root/backend/.venv/Scripts/python.exe" ]; then python="$root/backend/.venv/Scripts/python.exe"; else python="$root/backend/.venv/bin/python"; fi

# The first interpreter on PATH that really is Python 3.11+. On Windows "python3" can be a Store stub that only prints a hint.
find_python() {
  for candidate in python3 python py; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
      echo "$candidate"; return 0
    fi
  done
  return 1
}

if [ ! -x "$python" ]; then
  base="$(find_python)" || { echo "Python 3.11 or newer is required on PATH." >&2; exit 1; }
  command -v npm >/dev/null 2>&1 || { echo "Node 20.19 or newer (with npm) is required on PATH." >&2; exit 1; }
  echo "Creating backend/.venv and installing dependencies"
  "$base" -m venv "$root/backend/.venv"
  if [ -x "$root/backend/.venv/Scripts/python.exe" ]; then python="$root/backend/.venv/Scripts/python.exe"; fi
  "$python" -m pip install --quiet --disable-pip-version-check -r "$root/backend/requirements.txt"
fi

if [ ! -f "$root/frontend/dist/index.html" ]; then
  echo "Building the console"
  (cd "$root/frontend" && npm install --no-audit --no-fund && npm run build)
fi

printf '\nConsole  http://127.0.0.1:%s\nMCP      http://127.0.0.1:%s/mcp\nStop with Ctrl+C\n\n' "$port" "$port"
exec "$python" -m uvicorn app.main:app --app-dir "$root/backend" --host 127.0.0.1 --port "$port" --log-level warning

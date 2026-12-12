#!/usr/bin/env bash
# Runs the backend test suite, then type-checks and builds the console.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [ -x "$root/backend/.venv/Scripts/python.exe" ]; then python="$root/backend/.venv/Scripts/python.exe"; else python="$root/backend/.venv/bin/python"; fi
[ -x "$python" ] || { echo "Run scripts/run-demo.sh once first: it creates backend/.venv." >&2; exit 1; }

(cd "$root/backend" && "$python" -m pytest tests -q)
(cd "$root/frontend" && npm run build)

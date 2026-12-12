#!/usr/bin/env bash
# Runs the benchmark suite on this machine and prints the comparison. Results also go to backend/var/benchmark.json.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [ -x "$root/backend/.venv/Scripts/python.exe" ]; then python="$root/backend/.venv/Scripts/python.exe"; else python="$root/backend/.venv/bin/python"; fi
[ -x "$python" ] || { echo "Run scripts/run-demo.sh once first: it creates backend/.venv." >&2; exit 1; }

cd "$root/backend" && exec "$python" -m app.benchmarks --out var/benchmark.json "$@"

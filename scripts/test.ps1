# Runs the backend test suite, then type-checks and builds the console.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root "backend\.venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw "Run scripts\run-demo.ps1 once first: it creates backend\.venv." }

Push-Location (Join-Path $root "backend")
try { & $python -m pytest tests -q; if ($LASTEXITCODE -ne 0) { throw "Backend tests failed." } } finally { Pop-Location }

Push-Location (Join-Path $root "frontend")
try { npm run build; if ($LASTEXITCODE -ne 0) { throw "The console did not build." } } finally { Pop-Location }

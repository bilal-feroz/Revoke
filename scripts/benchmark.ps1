# Runs the benchmark suite on this machine and prints the comparison. Results also go to backend\var\benchmark.json.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root "backend\.venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw "Run scripts\run-demo.ps1 once first: it creates backend\.venv." }

Push-Location (Join-Path $root "backend")
try { & $python -m app.benchmarks --out (Join-Path $root "backend\var\benchmark.json") @args; if ($LASTEXITCODE -ne 0) { throw "The benchmark run failed." } } finally { Pop-Location }

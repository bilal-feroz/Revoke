# Starts the REVOKE gateway and console on http://127.0.0.1:8000. No credentials needed.
# First run creates backend\.venv, installs the pinned dependencies and builds the console.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root "backend\.venv\Scripts\python.exe"
$port = if ($env:REVOKE_PORT) { $env:REVOKE_PORT } else { "8000" }

if (-not (Test-Path $python)) {
    Write-Host "Creating backend\.venv and installing dependencies"
    python -m venv (Join-Path $root "backend\.venv")
    if ($LASTEXITCODE -ne 0) { throw "Python 3.11 or newer is required on PATH." }
    & $python -m pip install --quiet --disable-pip-version-check -r (Join-Path $root "backend\requirements.txt")
    if ($LASTEXITCODE -ne 0) { throw "Installing the backend dependencies failed." }
}

if (-not (Test-Path (Join-Path $root "frontend\dist\index.html"))) {
    Write-Host "Building the console"
    Push-Location (Join-Path $root "frontend")
    try {
        npm install --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { throw "npm install failed. Node 20 or newer is required." }
        npm run build
        if ($LASTEXITCODE -ne 0) { throw "Building the console failed." }
    } finally { Pop-Location }
}

Write-Host ""
Write-Host "Console  http://127.0.0.1:$port"
Write-Host "MCP      http://127.0.0.1:$port/mcp"
Write-Host "Stop with Ctrl+C"
Write-Host ""
& $python -m uvicorn app.main:app --app-dir (Join-Path $root "backend") --host 127.0.0.1 --port $port --log-level warning

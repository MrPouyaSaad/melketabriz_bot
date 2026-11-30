$ErrorActionPreference = 'Stop'

# Manual, foreground launcher for the isolated local test bot.
# Runs the official read-only preflight, then worker.py with live logs.
# Does NOT change worker logic and does NOT touch production.

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Python = Join-Path $RepoRoot '.venv\Scripts\python.exe'
$TargetBotId = 'test_bot'

if (-not (Test-Path -LiteralPath $Python)) {
    throw "Python virtual environment not found: $Python"
}

$env:BOT_ENVIRONMENT = 'test'
$env:ADVISOR24_PUBLISHING_DRY_RUN = 'true'
$env:ADVISOR24_AUTO_SCHEMA = '0'
$env:BOT_RUNTIME_ALLOWED_IDS = $TargetBotId
$env:BOT_RUNTIME_DISABLED_IDS = 'tenant_001,sales_bot'
$env:ADVISOR24_LOCAL_WORKER_DIAGNOSTICS = '1'

# Pin the local SQLite database explicitly (the test bot token is read from .env).
if (-not $env:DATABASE_URL) {
    $dbPath = Join-Path $RepoRoot 'platform.local.db'
    $env:DATABASE_URL = 'sqlite:///' + ($dbPath -replace '\\', '/')
}

Push-Location $RepoRoot
try {
    & $Python -B -m scripts.verify_local_test_bot --bot-id $TargetBotId
    if ($LASTEXITCODE -ne 0) { throw "Local test-bot preflight failed" }
    & $Python -u worker.py
}
finally {
    Pop-Location
}
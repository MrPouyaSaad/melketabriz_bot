# Run the AI Chat CRM panels locally (same style as run-local-test-bot.ps1).
#   .\scripts\run-ai-chat-crm-local.ps1
# Manager: http://localhost:8085   Advisor: http://localhost:8086
# Ctrl+C stops both. Nothing here touches production.
$ErrorActionPreference = 'Stop'

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Python = Join-Path $RepoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python)) {
    # worktrees share the main checkout venv
    $Python = Join-Path (Split-Path $RepoRoot -Parent) 'melketabriz_bot\.venv\Scripts\python.exe'
}
if (-not (Test-Path -LiteralPath $Python)) {
    throw "Python virtual environment not found. Create it first: python -m venv .venv"
}

$env:BOT_ENVIRONMENT = 'test'
$env:PYTHONUTF8 = '1'

Push-Location $RepoRoot
try {
    & $Python -u scripts\run_ai_chat_crm_local.py
    if ($LASTEXITCODE -eq 2) { Write-Host 'Panels already running. Nothing was started.'; exit 0 }
    if ($LASTEXITCODE -ne 0) { throw "AI Chat CRM local runner exited with code $LASTEXITCODE" }
}
finally {
    Pop-Location
}

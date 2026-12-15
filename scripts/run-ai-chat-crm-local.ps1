# Run the AI Chat CRM panels locally — one command, done.
#   .\scripts\run-ai-chat-crm-local.ps1
# It closes any old copy on ports 8085/8086, starts fresh, and opens both
# panels in your browser. Manager manager1 / advisor advisor1, no password.
# Ctrl+C in this window stops everything.
$ErrorActionPreference = 'Stop'

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Python = Join-Path $RepoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python)) {
    $Python = Join-Path (Split-Path $RepoRoot -Parent) 'melketabriz_bot\.venv\Scripts\python.exe'
}
if (-not (Test-Path -LiteralPath $Python)) {
    throw "Python virtual environment not found. Create it first: python -m venv .venv"
}

# Close old copies on our two ports (no manual cleanup needed).
foreach ($port in 8085, 8086) {
    $line = (netstat -ano | Select-String ":$port\s" | Select-String 'LISTENING' | Select-Object -First 1)
    if ($line) {
        $pidText = (($line.ToString() -split '\s+') | Where-Object { $_ -match '^\d+$' } | Select-Object -Last 1)
        if ($pidText) { Stop-Process -Id ([int]$pidText) -Force -ErrorAction SilentlyContinue }
    }
}
Start-Sleep -Seconds 1

$env:BOT_ENVIRONMENT = 'test'
$env:PYTHONUTF8 = '1'

Push-Location $RepoRoot
try {
    Write-Host 'Starting panels... manager http://localhost:8085  advisor http://localhost:8086'
    Write-Host 'Browser will open in a few seconds. Press Ctrl+C to stop.'
    Start-Process 'http://localhost:8085/'
    Start-Process 'http://localhost:8086/'
    & $Python -u scripts\run_ai_chat_crm_local.py
    if ($LASTEXITCODE -ne 0) { throw "AI Chat CRM local runner exited with code $LASTEXITCODE" }
}
finally {
    Pop-Location
}

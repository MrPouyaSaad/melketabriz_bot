$ErrorActionPreference = 'Stop'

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

$LauncherMutex = New-Object System.Threading.Mutex($false, 'Global\Advisor24-local-test-bot')
$MutexHeld = $false
Push-Location $RepoRoot
try {
    if (-not $LauncherMutex.WaitOne(0)) {
        throw "Another local test-bot launcher is already active; refusing a duplicate supervisor."
    }
    $MutexHeld = $true
    & $Python -B -m scripts.verify_local_test_bot --bot-id $TargetBotId
    if ($LASTEXITCODE -ne 0) { throw "Local test-bot preflight failed" }

    $currentWorkers = Get-CimInstance Win32_Process | Where-Object {
        $_.ProcessId -ne $PID -and
        $_.Name -match '^python(\.exe)?$' -and
        $_.CommandLine -and
        $_.CommandLine -match [regex]::Escape($RepoRoot) -and
        $_.CommandLine -match '(^|[\\/\s])worker\.py([\s"]|$)|-m\s+worker([\s"]|$)'
    }
    if ($currentWorkers) {
        $ids = ($currentWorkers | ForEach-Object { $_.ProcessId }) -join ', '
        throw "A worker for this repository is already running (PID $ids); refusing a duplicate supervisor. Stop it gracefully first."
    }

    Write-Host "Starting isolated local test bot: $TargetBotId (Ctrl+C requests graceful shutdown)."
    $launchStartedAt = Get-Date
    & $Python -u worker.py
    $exitCode = $LASTEXITCODE
    if ($exitCode -ne 0) {
        $events = Join-Path $RepoRoot "runtime_data\test\$TargetBotId\runtime_events.jsonl"
        $gracefulStop = $exitCode -eq 1 -and (Test-Path -LiteralPath $events) -and
            ((Get-Item -LiteralPath $events).LastWriteTime -ge $launchStartedAt) -and
            ((Get-Content -LiteralPath $events -Tail 1 -ErrorAction SilentlyContinue) -match '"event"\s*:\s*"stopped"')
        if ($gracefulStop) {
            Write-Host "Local worker stopped gracefully."
        }
        else {
            throw "Local worker exited with code $exitCode"
        }
    }
}
finally {
    if ($MutexHeld) {
        $LauncherMutex.ReleaseMutex()
    }
    $LauncherMutex.Dispose()
    Pop-Location
}

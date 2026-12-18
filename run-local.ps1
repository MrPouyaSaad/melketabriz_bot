#requires -Version 5.1
<#
Advisor24 local development runner (Windows PowerShell).

Usage:
    .\run-local.ps1              # start every local service + run smoke checks
    .\run-local.ps1 -SkipSmoke   # start services without smoke checks

Everything runs against isolated SQLite files under runtime_data\local_dev.
No production token, database or external API is used. Press Ctrl+C to stop
only the processes that this script started.
#>
[CmdletBinding()]
param(
    [switch]$SkipSmoke
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $RepoRoot

$script:Owned = New-Object System.Collections.Generic.List[object]

function Write-Pass([string]$Name) {
    Write-Host ("[PASS] " + $Name) -ForegroundColor Green
}
function Write-FailMsg([string]$Name, [string]$Reason) {
    Write-Host ("[FAIL] " + $Name + " - " + $Reason) -ForegroundColor Red
}
function Stop-Owned {
    foreach ($svc in $script:Owned) {
        try {
            if ($svc.Process -and -not $svc.Process.HasExited) {
                Stop-Process -Id $svc.Process.Id -Force -ErrorAction SilentlyContinue
            }
        } catch { }
    }
    $script:Owned.Clear()
}
function Show-Logs([string]$Name, [int]$Lines = 20) {
    $svc = $script:Owned | Where-Object { $_.Name -eq $Name } | Select-Object -First 1
    if (-not $svc) { return }
    foreach ($file in @($svc.Out, $svc.Err)) {
        if (Test-Path -LiteralPath $file) {
            $tail = Get-Content -LiteralPath $file -Tail $Lines -ErrorAction SilentlyContinue
            if ($tail) {
                Write-Host ("--- " + $file + " ---") -ForegroundColor DarkYellow
                $tail | ForEach-Object { Write-Host $_ }
            }
        }
    }
}
function Test-PortOpen([int]$Port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect('127.0.0.1', $Port, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne(300, $false)) { return $false }
        $client.EndConnect($async)
        return $true
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}
function Wait-Http([string]$Url, [int]$Seconds = 45) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 3 -ErrorAction Stop
            if ([int]$response.StatusCode -eq 200) { return $true }
        } catch { }
        Start-Sleep -Milliseconds 500
    }
    return $false
}

Write-Host "====================================="
Write-Host "        ADVISOR24 LOCAL DEV"
Write-Host "====================================="
Write-Host ""

try {
    # ---------------------------------------------------------------- Python
    $VenvPython = Join-Path $RepoRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $VenvPython)) {
        $systemPython = $null
        $py = Get-Command python -ErrorAction SilentlyContinue
        if ($py) { $systemPython = $py.Source }
        if (-not $systemPython) {
            $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
            if ($pyLauncher) { $systemPython = $pyLauncher.Source }
        }
        if (-not $systemPython) {
            Write-FailMsg 'Python Environment' 'Python not found. Install Python 3.11 or newer.'
            throw 'python-missing'
        }
        Write-Host "Creating virtual environment in .venv ..."
        & $systemPython -m venv (Join-Path $RepoRoot '.venv')
    }
    if (-not (Test-Path -LiteralPath $VenvPython)) {
        Write-FailMsg 'Python Environment' 'Virtual environment could not be created.'
        throw 'venv-failed'
    }
    $Python = $VenvPython
    & $Python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
    if ($LASTEXITCODE -ne 0) {
        Write-FailMsg 'Python Environment' 'Python 3.11 or newer is required.'
        throw 'python-version'
    }
    $pyVersion = & $Python -c "import sys; print('%d.%d.%d' % sys.version_info[:3])"
    Write-Pass "Python Environment ($pyVersion)"

    # ---------------------------------------------------------- Dependencies
    & $Python -c "import fastapi, uvicorn, sqlalchemy, cryptography, argon2, baleRobot, pydantic, httpx, dotenv, PIL" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Installing Python dependencies ..."
        & $Python -m pip install --disable-pip-version-check -r requirements.txt -r requirements-ai-chat.txt
        if ($LASTEXITCODE -ne 0) {
            Write-FailMsg 'Dependencies' 'pip install failed. Check your network and requirements files.'
            throw 'deps-failed'
        }
        & $Python -c "import fastapi, uvicorn, sqlalchemy, cryptography, argon2, baleRobot, pydantic, httpx, dotenv, PIL"
        if ($LASTEXITCODE -ne 0) {
            Write-FailMsg 'Dependencies' 'Required packages are still missing after install.'
            throw 'deps-missing'
        }
    }
    Write-Pass 'Dependencies'

    # ------------------------------------------------------------ Local env
    $EnvLocalPath = Join-Path $RepoRoot '.env.local'
    $EnvTemplate = Join-Path $RepoRoot '.env.local.example'
    if (-not (Test-Path -LiteralPath $EnvLocalPath)) {
        if (-not (Test-Path -LiteralPath $EnvTemplate)) {
            Write-FailMsg 'Local Environment' '.env.local.example is missing.'
            throw 'env-template-missing'
        }
        Copy-Item -LiteralPath $EnvTemplate -Destination $EnvLocalPath
        $fernet1 = & $Python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
        $fernet2 = & $Python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
        $fernet3 = & $Python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
        $fernet4 = & $Python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
        $secret1 = & $Python -c "import secrets; print(secrets.token_urlsafe(48))"
        $secret2 = & $Python -c "import secrets; print(secrets.token_urlsafe(32))"
        $generated = @{
            APP_SECRET_KEY = $secret1
            TOKEN_ENCRYPTION_KEY = $fernet1
            AI_CHAT_REPORTER_ENCRYPTION_KEY = $fernet2
            AI_CHAT_CONTACT_ENCRYPTION_KEY = $fernet3
            AI_CHAT_CRM_TOKEN_ENCRYPTION_KEY = $fernet4
            AI_CHAT_CONTACT_INDEX_KEY = $secret2
        }
        $lines = Get-Content -LiteralPath $EnvLocalPath -Encoding UTF8
        $out = foreach ($line in $lines) {
            foreach ($key in $generated.Keys) {
                if ($line -match ('^' + [regex]::Escape($key) + '=\s*$')) {
                    $line = $key + '=' + $generated[$key]
                }
            }
            $line
        }
        Set-Content -LiteralPath $EnvLocalPath -Value $out -Encoding UTF8
        Write-Host "Created .env.local with fresh local-only secrets."
    }

    $EnvMap = @{}
    foreach ($line in Get-Content -LiteralPath $EnvLocalPath -Encoding UTF8) {
        $trim = $line.Trim()
        if (-not $trim -or $trim.StartsWith('#')) { continue }
        $idx = $trim.IndexOf('=')
        if ($idx -lt 1) { continue }
        $key = $trim.Substring(0, $idx).Trim()
        $value = $trim.Substring($idx + 1).Trim()
        $EnvMap[$key] = $value
        [Environment]::SetEnvironmentVariable($key, $value, 'Process')
    }

    $LocalDir = Join-Path $RepoRoot 'runtime_data\local_dev'
    $LogDir = Join-Path $LocalDir 'logs'
    New-Item -ItemType Directory -Force -Path $LocalDir | Out-Null
    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
    $PlatformDb = Join-Path $LocalDir 'platform.local.db'
    $ChatDb = Join-Path $LocalDir 'ai_chat.sqlite3'

    # Hard safety overrides: local SQLite only, external messaging disabled.
    $dbUrl = 'sqlite:///' + ($PlatformDb -replace '\\', '/')
    [Environment]::SetEnvironmentVariable('DATABASE_URL', $dbUrl, 'Process')
    [Environment]::SetEnvironmentVariable('AI_CHAT_DB_PATH', $ChatDb, 'Process')
    [Environment]::SetEnvironmentVariable('BOT_ENVIRONMENT', 'test', 'Process')
    [Environment]::SetEnvironmentVariable('ADVISOR24_PUBLISHING_DRY_RUN', '1', 'Process')
    [Environment]::SetEnvironmentVariable('ADVISOR24_LOCAL_MINIAPP_MOCKS', '1', 'Process')
    [Environment]::SetEnvironmentVariable('ADVISOR24_CENTRAL_CHAT_ENABLED', '1', 'Process')
    [Environment]::SetEnvironmentVariable('ADVISOR24_CENTRAL_AI_ENABLED', '0', 'Process')
    [Environment]::SetEnvironmentVariable('AI_CHAT_SCRIPTED_FLOW_ENABLED', '1', 'Process')
    foreach ($tokenKey in @('BALE_TOKEN', 'TELEGRAM_BOT_TOKEN', 'AI_CHAT_CRM_BALE_BOT_TOKEN', 'AI_CHAT_CRM_REPORTER_BALE_BOT_TOKEN', 'FREE_AI_API_KEY', 'CONTENT_CREATION_API_KEY', 'API_BASE_URL', 'PROPERTY_LOOKUP_API_KEY')) {
        [Environment]::SetEnvironmentVariable($tokenKey, '', 'Process')
    }

    function Get-LocalPort([string]$Name, [int]$Default) {
        $value = $EnvMap[$Name]
        if ($value -and $value -match '^\d+$') { return [int]$value }
        return $Default
    }
    $WebPort = Get-LocalPort 'WEB_PORT' 8080
    $AiChatPort = Get-LocalPort 'AI_CHAT_LOCAL_PORT' 8081
    $ManagerPort = Get-LocalPort 'CRM_MANAGER_PORT' 8085
    $AdvisorPort = Get-LocalPort 'CRM_ADVISOR_PORT' 8086
    $SuperadminPort = Get-LocalPort 'CRM_SUPERADMIN_PORT' 8087

    [Environment]::SetEnvironmentVariable('WEB_HOST', '127.0.0.1', 'Process')
    [Environment]::SetEnvironmentVariable('WEB_PORT', "$WebPort", 'Process')
    [Environment]::SetEnvironmentVariable('APP_BASE_URL', "http://127.0.0.1:$WebPort", 'Process')
    [Environment]::SetEnvironmentVariable('MINIAPP_BASE_URL', "http://127.0.0.1:$WebPort", 'Process')
    [Environment]::SetEnvironmentVariable('PANEL_TRUSTED_HOSTS', '127.0.0.1,localhost', 'Process')
    [Environment]::SetEnvironmentVariable('AI_CHAT_LOCAL_PORT', "$AiChatPort", 'Process')
    [Environment]::SetEnvironmentVariable('CRM_MANAGER_PORT', "$ManagerPort", 'Process')
    [Environment]::SetEnvironmentVariable('CRM_ADVISOR_PORT', "$AdvisorPort", 'Process')
    [Environment]::SetEnvironmentVariable('CRM_SUPERADMIN_PORT', "$SuperadminPort", 'Process')
    [Environment]::SetEnvironmentVariable('AI_CHAT_CRM_MANAGER_ALLOWED_ORIGINS', "http://localhost:$ManagerPort", 'Process')
    [Environment]::SetEnvironmentVariable('AI_CHAT_CRM_ADVISOR_ALLOWED_ORIGINS', "http://localhost:$AdvisorPort", 'Process')
    [Environment]::SetEnvironmentVariable('AI_CHAT_CRM_SUPERADMIN_ALLOWED_ORIGINS', "http://localhost:$SuperadminPort", 'Process')
    [Environment]::SetEnvironmentVariable('AI_CHAT_CRM_REPORTER_MANAGER_BASE_URL', "http://localhost:$ManagerPort", 'Process')
    [Environment]::SetEnvironmentVariable('AI_CHAT_CRM_REPORTER_ADVISOR_BASE_URL', "http://localhost:$AdvisorPort", 'Process')
    [Environment]::SetEnvironmentVariable('PYTHONUTF8', '1', 'Process')
    [Environment]::SetEnvironmentVariable('PYTHONUNBUFFERED', '1', 'Process')
    Write-Pass 'Local Environment (.env.local)'

    # -------------------------------------------------------------- Database
    & $Python -m scripts.local_seed
    if ($LASTEXITCODE -ne 0) {
        Write-FailMsg 'Local Database' 'Seed or migration failed.'
        throw 'db-seed-failed'
    }
    Write-Pass 'Local Database'
    Write-Pass 'Database Migrations'

    # ------------------------------------------------------------- Services
    function Start-LocalService {
        param(
            [string]$Name,
            [string[]]$Arguments,
            [string]$EnvName = '',
            [string]$EnvValue = ''
        )
        $outFile = Join-Path $LogDir ($Name + '.out.log')
        $errFile = Join-Path $LogDir ($Name + '.err.log')
        if ($EnvName) { [Environment]::SetEnvironmentVariable($EnvName, $EnvValue, 'Process') }
        $process = Start-Process -FilePath $Python -ArgumentList $Arguments -WorkingDirectory $RepoRoot `
            -RedirectStandardOutput $outFile -RedirectStandardError $errFile -WindowStyle Hidden -PassThru
        if ($EnvName) { [Environment]::SetEnvironmentVariable($EnvName, $null, 'Process') }
        $svc = [pscustomobject]@{ Name = $Name; Process = $process; Out = $outFile; Err = $errFile }
        $script:Owned.Add($svc)
        return $svc
    }

    function Start-CheckedHttpService {
        param([string]$Label, [string]$Name, [string[]]$Arguments, [int]$Port, [string]$HealthUrl, [string]$EnvName = '', [string]$EnvValue = '')
        if (Test-PortOpen $Port) {
            Write-FailMsg $Label ("port " + $Port + " is already in use. Stop the previous local run first.")
            throw ("port-in-use-" + $Port)
        }
        $svc = Start-LocalService -Name $Name -Arguments $Arguments -EnvName $EnvName -EnvValue $EnvValue
        if (Wait-Http -Url $HealthUrl -Seconds 45) {
            Write-Pass $Label
            return $svc
        }
        if ($svc.Process.HasExited) {
            Write-FailMsg $Label ("process exited with code " + $svc.Process.ExitCode)
        } else {
            Write-FailMsg $Label ("health check failed: " + $HealthUrl)
        }
        Show-Logs $Name
        throw ("service-failed-" + $Name)
    }

    Start-CheckedHttpService -Label 'Main Web' -Name 'web' -Arguments @('web_server.py') `
        -Port $WebPort -HealthUrl "http://127.0.0.1:$WebPort/health" | Out-Null

    Start-CheckedHttpService -Label 'AI Chat' -Name 'ai_chat' `
        -Arguments @('-m', 'uvicorn', 'ai_chat.web.ai_chat_app:app', '--host', '127.0.0.1', '--port', "$AiChatPort", '--log-level', 'warning') `
        -Port $AiChatPort -HealthUrl "http://127.0.0.1:$AiChatPort/ai-chat" | Out-Null

    Start-CheckedHttpService -Label 'CRM Manager' -Name 'crm_manager' `
        -Arguments @('deploy/run_ai_chat_crm_panel.py', 'manager') `
        -Port $ManagerPort -HealthUrl "http://127.0.0.1:$ManagerPort/" `
        -EnvName 'AI_CHAT_CRM_PANEL_PORT' -EnvValue "$ManagerPort" | Out-Null

    Start-CheckedHttpService -Label 'CRM Advisor' -Name 'crm_advisor' `
        -Arguments @('deploy/run_ai_chat_crm_panel.py', 'advisor') `
        -Port $AdvisorPort -HealthUrl "http://127.0.0.1:$AdvisorPort/" `
        -EnvName 'AI_CHAT_CRM_PANEL_PORT' -EnvValue "$AdvisorPort" | Out-Null

    Start-CheckedHttpService -Label 'CRM Superadmin' -Name 'crm_superadmin' `
        -Arguments @('deploy/run_ai_chat_crm_panel.py', 'superadmin') `
        -Port $SuperadminPort -HealthUrl "http://127.0.0.1:$SuperadminPort/" `
        -EnvName 'AI_CHAT_CRM_PANEL_PORT' -EnvValue "$SuperadminPort" | Out-Null

    $worker = Start-LocalService -Name 'worker' -Arguments @('worker.py')
    Start-Sleep -Seconds 3
    if ($worker.Process.HasExited) {
        Write-FailMsg 'Background Worker' ("process exited with code " + $worker.Process.ExitCode)
        Show-Logs 'worker'
        throw 'worker-failed'
    }
    Write-Pass 'Background Worker'

    $reporter = Start-LocalService -Name 'reporter_mock' -Arguments @('-m', 'scripts.local_reporter_mock')
    Start-Sleep -Seconds 2
    $reporterLog = ''
    if (Test-Path -LiteralPath $reporter.Out) { $reporterLog = Get-Content -LiteralPath $reporter.Out -Raw -ErrorAction SilentlyContinue }
    if ($reporter.Process.HasExited -or ($reporterLog -notmatch 'LOCAL MOCK')) {
        Write-FailMsg 'Reporter' 'mock reporter did not stay healthy'
        Show-Logs 'reporter_mock'
        throw 'reporter-failed'
    }
    Write-Pass 'Reporter (LOCAL MOCK)'

    # ----------------------------------------------------------- Smoke tests
    $smokeOk = $true
    if (-not $SkipSmoke) {
        & $Python -m scripts.local_smoke_test
        if ($LASTEXITCODE -ne 0) {
            $smokeOk = $false
            Write-FailMsg 'Smoke Tests' 'one or more local smoke checks failed'
        } else {
            Write-Pass 'Smoke Tests'
        }
    }

    Write-Host ""
    Write-Host "====================================="
    Write-Host "       ALL SERVICES READY"
    Write-Host "====================================="
    Write-Host ""
    Write-Host ("Main Web:      http://127.0.0.1:" + $WebPort)
    Write-Host ("AI Chat:       http://127.0.0.1:" + $AiChatPort + "/ai-chat  (also http://127.0.0.1:" + $WebPort + "/ai-chat)")
    Write-Host ("Superadmin:    http://localhost:" + $SuperadminPort)
    Write-Host ("Manager:       http://localhost:" + $ManagerPort)
    Write-Host ("Advisor:       http://localhost:" + $AdvisorPort)
    Write-Host ("Admin panel:   http://127.0.0.1:" + $WebPort + "/login")
    Write-Host "Reporter:      LOCAL MOCK"
    Write-Host ""
    Write-Host ("Database:      LOCAL ONLY (" + $PlatformDb + ")")
    Write-Host ("AI Chat DB:    " + $ChatDb)
    Write-Host "External APIs: MOCK MODE (Bale/Telegram tokens disabled)"
    Write-Host ("Logs:          " + $LogDir)
    if ($SkipSmoke) { Write-Host "Smoke Tests:   SKIPPED" }
    elseif ($smokeOk) { Write-Host "Smoke Tests:   PASS" }
    else { Write-Host "Smoke Tests:   FAIL" }
    Write-Host ""
    Write-Host "Local accounts (test data only):"
    Write-Host ("  Platform admin: " + $EnvMap['LOCAL_OWNER_USERNAME'] + " / " + $EnvMap['LOCAL_OWNER_PASSWORD'])
    Write-Host ("  Superadmin:     " + $EnvMap['LOCAL_SUPER_USERNAME'] + " / " + $EnvMap['LOCAL_SUPER_PASSWORD'])
    Write-Host ("  Manager:        " + $EnvMap['LOCAL_MANAGER_USERNAME'] + " / " + $EnvMap['LOCAL_MANAGER_PASSWORD'])
    Write-Host ("  Advisor:        " + $EnvMap['LOCAL_ADVISOR_USERNAME'] + " / " + $EnvMap['LOCAL_ADVISOR_PASSWORD'])
    Write-Host ""
    Write-Host "Press Ctrl+C to stop all local services."
    Write-Host "====================================="

    while ($true) {
        Start-Sleep -Seconds 2
        foreach ($svc in $script:Owned) {
            if ($svc.Process.HasExited) {
                Write-Host ("[WARN] service " + $svc.Name + " exited with code " + $svc.Process.ExitCode) -ForegroundColor Yellow
            }
        }
    }
}
catch {
    if ($script:Owned.Count -gt 0) { Stop-Owned }
    Write-Host ("Local start failed: " + $_.Exception.Message) -ForegroundColor Red
    Write-Host "See runtime_data\local_dev\logs for service logs." -ForegroundColor DarkYellow
    exit 1
}
finally {
    Stop-Owned
    Write-Host "All local services started by this script were stopped."
}

[CmdletBinding()]
param(
    [switch]$CheckOnly,
    [switch]$ApplyMigrations,
    [switch]$SkipTests,
    [string]$JobId,
    [string]$ArchivePath,
    [string]$MigrationApprovalReference,
    [string]$MigrationApprovalFingerprint,
    [string]$ReviewedWebDropinSha256,
    [switch]$Follow,
    [ValidateRange(2, 60)][int]$PollSeconds = 5,
    [string]$ConfigFile = "",
    [ValidateSet("FULL_RELEASE", "FEATURE_RELEASE")][string]$Scope = "FULL_RELEASE",
    [string]$FeatureModule = ""
)

$ErrorActionPreference = 'Stop'
$script:FailureCode = 1
$Root = (Resolve-Path -LiteralPath (Split-Path -Parent $PSScriptRoot)).Path
if ([string]::IsNullOrWhiteSpace($ConfigFile)) {
    $ConfigFile = Join-Path $PSScriptRoot 'publish.config.psd1'
}
Set-Location -LiteralPath $Root

function Invoke-Step {
    param([string]$File, [string[]]$Arguments, [string]$Name)
    & $File @Arguments
    $code = if ($null -eq $LASTEXITCODE) { 0 } else { [int]$LASTEXITCODE }
    if ($code -ne 0) {
        $script:FailureCode = $code
        throw "$Name failed with exit code $code"
    }
}


function Invoke-ScpUpload([string]$Source, [string]$Destination, [string]$Name) {
    $maxAttempts = 3
    for ($attempt = 1; $attempt -le $maxAttempts; $attempt++) {
        Write-Host ("{0}: attempt {1}/{2}" -f $Name, $attempt, $maxAttempts)
        & scp.exe -P $remotePort -C -o "ServerAliveInterval=15" -o "ServerAliveCountMax=3" -o "TCPKeepAlive=yes" -- $Source $Destination
        $code = if ($null -eq $LASTEXITCODE) { 0 } else { [int]$LASTEXITCODE }
        if ($code -eq 0) { return }
        if ($attempt -ge $maxAttempts) {
            $script:FailureCode = $code
            throw "$Name failed with exit code $code"
        }
        Start-Sleep -Seconds 5
    }
}

function BashQuote([string]$Value) {
    $single = [string][char]39
    $replacement = $single + [string][char]92 + $single + $single
    return $single + $Value.Replace($single, $replacement) + $single
}

function Require-ConfigValue($Config, [string]$Name) {
    $value = [string]$Config[$Name]
    if ([string]::IsNullOrWhiteSpace($value)) { throw "Missing non-secret deployment setting: $Name" }
    return $value
}

function Convert-RemoteJson([object[]]$Output, [string]$Name) {
    $text = ($Output -join "`n")
    try {
        return ($text | ConvertFrom-Json -ErrorAction Stop)
    }
    catch {
        throw "$Name returned invalid JSON"
    }
}

function Invoke-SshCapture([int]$Port, [string]$Remote, [string]$Command) {
    $savedErrorAction = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $combined = @(& ssh.exe -p $Port $Remote $Command 2>&1)
        $code = [int]$LASTEXITCODE
    }
    finally { $ErrorActionPreference = $savedErrorAction }
    $stdout = @($combined | Where-Object { $_ -isnot [System.Management.Automation.ErrorRecord] } | ForEach-Object { [string]$_ })
    $stderr = @($combined | Where-Object { $_ -is [System.Management.Automation.ErrorRecord] } | ForEach-Object { $_.ToString() })
    return [pscustomobject]@{ ExitCode = $code; StdOut = $stdout; StdErr = $stderr }
}

function Read-OperatorInput([string]$Prompt) {
    try {
        return [string](Read-Host -Prompt $Prompt)
    }
    catch {
        throw 'Interactive approval input is unavailable in this PowerShell host; run publish.ps1 from an interactive console. No approval was assumed.'
    }
}

function Update-RemoteAutomatedEvidence([string]$Remote, [int]$Port, [string]$Tool, [string]$Config, [string]$Scope, [string]$FeatureModule) {
    # Use the installed controller's policy parser and official refresh helper.
    # No controller upload, attestation, migration or service mutation occurs.
    $program = @'
import importlib.util, json, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("installed_release", sys.argv[1])
controller = importlib.util.module_from_spec(spec)
spec.loader.exec_module(controller)
config = controller.load_config(Path(sys.argv[2]))
current = Path(controller.get_previous(config))
version = json.loads((current / "release-manifest.json").read_text())["version"]
controller.refresh_automated_evidence(config, current, version, scope=sys.argv[3], feature_module=sys.argv[4])
'@
    # Numeric bytes avoid Windows PowerShell's native-argument quote stripping.
    $encodedProgram = 'exec(bytes([' + (([System.Text.Encoding]::UTF8.GetBytes($program)) -join ',') + ']))'
    $command = 'python3 -B -c ' + (BashQuote $encodedProgram) + ' ' + (BashQuote $Tool) + ' ' + (BashQuote $Config) + ' ' + (BashQuote $Scope) + ' ' + (BashQuote $FeatureModule)
    $result = Invoke-SshCapture $Port $Remote $command
    if ($result.ExitCode -ne 0) {
        throw ('Official automated Evidence refresh failed (exit ' + $result.ExitCode + '): ' + ((@($result.StdOut) + @($result.StdErr)) -join "`n"))
    }
}

function Get-RemoteEvidencePlan([string]$Remote, [int]$Port, [string]$Tool, [string]$Config, [string]$Scope = "FULL_RELEASE", [string]$FeatureModule = "", [switch]$RefreshIfStale) {
    $command = 'python3 ' + (BashQuote $Tool) + ' evidence-plan --config ' + (BashQuote $Config)
    if ($Scope -eq "FEATURE_RELEASE") {
        $command += ' --release-scope ' + $Scope + ' --feature-module ' + (BashQuote $FeatureModule)
    }
    $result = Invoke-SshCapture $Port $Remote $command
    $output = @($result.StdOut)
    $code = $result.ExitCode
    $text = (@($result.StdOut) + @($result.StdErr) -join "`n")
    $looksUnsupported = $code -ne 0 -and $text -match "(?im)usage:|invalid choice.*evidence-plan|unrecognized arguments|evidence-plan returned invalid JSON"
    if (-not $looksUnsupported) {
        try {
            $report = Convert-RemoteJson $output 'remote evidence-plan'
            $report | Add-Member -NotePropertyName controller_exit_code -NotePropertyValue $code -Force
            if ($RefreshIfStale -and @($report.checks | Where-Object { $_.check -eq 'automated_evidence' -and $_.status -eq 'BLOCK' }).Count -gt 0) {
                Update-RemoteAutomatedEvidence $Remote $Port $Tool $Config $Scope $FeatureModule
                # Exactly one refresh attempt. Recheck every gate; never mask a failure.
                return (Get-RemoteEvidencePlan $Remote $Port $Tool $Config $Scope $FeatureModule)
            }
            if ($report.ready -ne $true) {
                [void](TryApply-StructuredHumanEvidence $report $Remote $Port $Config)
            }
            return $report
        }
        catch {
            throw "remote evidence-plan failed: $($_.Exception.Message)"
        }
    }

    # Bootstrap compatibility for the old controller: run the active release's
    # read-only preflight directly. It does not write Evidence or register jobs.
    $fallback = 'set -eu; conf=' + (BashQuote $Config) + '; app_root=$(sed -n ' + (BashQuote 's/^APP_ROOT=//p') + ' "$conf"); env_file=$(sed -n ' + (BashQuote 's/^ENV_FILE=//p') + ' "$conf"); evidence=$(sed -n ' + (BashQuote 's/^PREFLIGHT_EVIDENCE=//p') + ' "$conf"); staging=$(sed -n ' + (BashQuote 's/^STAGING_EXISTS=//p') + ' "$conf"); set -- --root "$app_root/current" --env-file "$env_file" --evidence "$evidence" --http; if [ "$staging" = 1 ]; then peer_env=$(sed -n ' + (BashQuote 's/^PEER_ENV_FILE=//p') + ' "$conf"); peer_root=$(sed -n ' + (BashQuote 's/^PEER_ROOT=//p') + ' "$conf"); set -- "$@" --peer-env-file "$peer_env" --peer-root "$peer_root"; elif [ "$staging" = 0 ]; then set -- "$@" --staging-absent; else echo "STAGING_EXISTS is not explicit"; exit 2; fi; exec "$app_root/current/.venv/bin/python" "$app_root/current/scripts/deployment_preflight.py" "$@"'
    $fallbackResult = Invoke-SshCapture $Port $Remote $fallback
    $fallbackOutput = @($fallbackResult.StdOut)
    $fallbackCode = $fallbackResult.ExitCode
    try {
        $report = Convert-RemoteJson $fallbackOutput 'legacy active preflight'
        $report | Add-Member -NotePropertyName controller_exit_code -NotePropertyValue $fallbackCode -Force
        $report | Add-Member -NotePropertyName legacy_controller -NotePropertyValue $true -Force
        [void](TryApply-StructuredHumanEvidence $report $Remote $Port $Config)
        return $report
    }
    catch {
        throw "legacy active preflight failed: $($_.Exception.Message)"
    }
}

function Show-EvidenceBlockers($Report) {
    $humanNames = @('single_worker_and_scheduler','no_peer_pollers','separate_bot_credentials','postgres_migration_rehearsed','bale_csp_verified')
    $blocked = @($Report.checks | Where-Object { $_.status -eq 'BLOCK' })
    $human = @($blocked | Where-Object { $_.check -in $humanNames })
    $automatic = @($blocked | Where-Object { $_.check -notin $humanNames })
    Write-Host ('Evidence gate: ' + $(if ($Report.ready -eq $true) { 'PASS' } else { 'BLOCK' }))
    foreach ($item in $automatic) { Write-Host ('  automatic BLOCK ' + [string]$item.check + ': ' + [string]$item.message) }
    foreach ($item in $human) { Write-Host ('  human attestation required ' + [string]$item.check + ': ' + [string]$item.message) }
    return @{ Human = $human; Automatic = $automatic }
}

function Test-FreshEvidenceTimestamp([object]$Value) {
    try {
        $timestamp = [DateTimeOffset]::Parse([string]$Value).ToUniversalTime()
        $age = ([DateTimeOffset]::UtcNow - $timestamp).TotalSeconds
        return $age -ge 0 -and $age -le 86400
    }
    catch { return $false }
}

function Test-StructuredHumanEvidence($Evidence) {
    if ($null -eq $Evidence -or $Evidence.schema_version -ne 'advisor24-production-evidence-2' -or $Evidence.environment -ne 'production') { return $false }
    if ([string]$Evidence.reviewed_release -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$' -or [string]$Evidence.observed_release -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$') { return $false }
    if (-not (Test-FreshEvidenceTimestamp $Evidence.verified_at)) { return $false }
    $auto = $Evidence.automated
    if ($null -eq $auto -or $auto.result -ne 'PASS' -or -not (Test-FreshEvidenceTimestamp $auto.checked_at) -or [string]$auto.observed_release -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$' -or [string]$auto.manifest_sha256 -notmatch '^[0-9a-f]{64}$') { return $false }
    $autoProperties = @($auto.checks.PSObject.Properties)
    if ($autoProperties.Count -eq 0 -or @($autoProperties | Where-Object { $_.Value.status -ne 'PASS' }).Count -gt 0) { return $false }
    $scope = $Evidence.attestation_scope
    if ($null -eq $scope -or $scope.schema_version -ne 'advisor24-production-human-scope-1' -or [string]$scope.fingerprint -notmatch '^[0-9a-f]{64}$' -or [string]::IsNullOrWhiteSpace([string]$scope.declared_scope)) { return $false }
    $humanNames = @('single_worker_and_scheduler','no_peer_pollers','separate_bot_credentials','postgres_migration_rehearsed','bale_csp_verified')
    $human = $Evidence.human_attestations
    foreach ($name in $humanNames) {
        $item = $human.$name
        if ($null -eq $item -or $item.status -ne 'PASS' -or [string]$item.release_version -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$' -or [string]$item.approval_reference -notmatch '^[A-Za-z0-9._:/-]{1,160}$' -or $item.scope_schema -ne 'advisor24-production-human-scope-1' -or $item.scope_fingerprint -ne $scope.fingerprint -or -not (Test-FreshEvidenceTimestamp $item.attested_at)) { return $false }
    }
    return $true
}

function TryApply-StructuredHumanEvidence($Report, [string]$Remote, [int]$Port, [string]$Config) {
    $humanNames = @('single_worker_and_scheduler','no_peer_pollers','separate_bot_credentials','postgres_migration_rehearsed','bale_csp_verified')
    $blocked = @($Report.checks | Where-Object { $_.status -eq 'BLOCK' })
    $onlyHumanBlockers = $blocked.Count -eq $humanNames.Count -and @($blocked | Where-Object { $_.check -notin $humanNames }).Count -eq 0 -and @($blocked | Where-Object { $_.check -in $humanNames }).Count -eq $humanNames.Count
    if (-not $onlyHumanBlockers) { return $false }

    $snapshotCommand = 'evidence=$(sed -n ' + (BashQuote 's/^PREFLIGHT_EVIDENCE=//p') + ' ' + (BashQuote $Config) + '); test -n "$evidence"; cat "$evidence"'
    $snapshotResult = Invoke-SshCapture $Port $Remote $snapshotCommand
    if ($snapshotResult.ExitCode -ne 0) { throw 'Could not verify the versioned production Evidence snapshot' }
    $snapshot = Convert-RemoteJson $snapshotResult.StdOut 'versioned Evidence snapshot'
    if (-not (Test-StructuredHumanEvidence $snapshot)) { return $false }

    foreach ($item in $Report.checks) {
        if ($item.check -in $humanNames) {
            $item.status = 'PASS'
            $item.message = 'Versioned human Evidence passed freshness and scope checks; the deployment controller will revalidate before stopping services.'
        }
    }
    $Report.ready = $true
    $Report | Add-Member -NotePropertyName legacy_evidence_verified -NotePropertyValue $true -Force
    return $true
}

try {
    if (-not (Test-Path -LiteralPath $ConfigFile -PathType Leaf)) {
        throw "Configuration not found. Copy scripts/publish.config.psd1.example to scripts/publish.config.psd1."
    }
    $Config = Import-PowerShellDataFile -LiteralPath $ConfigFile
    if ($JobId -and $JobId -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$') { throw 'Invalid deployment job id' }
    if ($JobId -and ($CheckOnly -or $ApplyMigrations)) { throw '-JobId cannot be combined with -CheckOnly or -ApplyMigrations' }
    if ([bool]$MigrationApprovalReference -ne [bool]$MigrationApprovalFingerprint) { throw 'Migration approval reference and fingerprint must be supplied together' }
    if ($MigrationApprovalReference -and $MigrationApprovalReference -notmatch '^[A-Za-z0-9._:/-]{1,120}$') { throw 'Invalid migration approval reference' }
    if ($MigrationApprovalFingerprint -and $MigrationApprovalFingerprint -notmatch '^[0-9a-f]{64}$') { throw 'Invalid migration approval fingerprint' }
    if ($MigrationApprovalReference -and ($CheckOnly -or $JobId)) { throw 'Migration approval cannot be combined with -CheckOnly or -JobId' }
    if ($Scope -eq "FEATURE_RELEASE" -and [string]::IsNullOrWhiteSpace($FeatureModule)) { throw 'FEATURE_RELEASE scope requires -FeatureModule' }
    $pythonSetting = [string]$Config['Python']
    if ([string]::IsNullOrWhiteSpace($pythonSetting)) { $pythonSetting = '.venv/Scripts/python.exe' }
    $Python = Join-Path $Root $pythonSetting
    if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw "Python environment not found: $Python" }

    if ($JobId) {
        $remoteUser = Require-ConfigValue $Config 'RemoteUser'
        $remoteHost = Require-ConfigValue $Config 'RemoteHost'
        $remotePort = [int](Require-ConfigValue $Config 'RemotePort')
        $remoteTool = Require-ConfigValue $Config 'RemoteToolPath'
        $remoteConfig = Require-ConfigValue $Config 'RemoteConfig'
        $remote = "$remoteUser@$remoteHost"
        $statusCommand = 'python3 ' + (BashQuote $remoteTool) + ' job-status --config ' + (BashQuote $remoteConfig) + ' --job-id ' + (BashQuote $JobId)
        $journalCommand = 'journalctl -u ' + (BashQuote ("advisor24-release-$JobId.service")) + ' -n 80 --no-pager'
        try {
            $statusJson = & ssh.exe -p $remotePort $remote $statusCommand
            $statusExit = [int]$LASTEXITCODE
            if ($statusExit -ne 0) { throw 'status query failed' }
            $jobStatus = (($statusJson -join "`n") | ConvertFrom-Json -ErrorAction Stop)
        }
        catch {
            Write-Host "وضعیت قابل دریافت نیست؛ این خطا به معنی شکست deploy نیست. بعداً همان JobId را دوباره بررسی کنید: $JobId"
            exit 75
        }
        Write-Host ($jobStatus | ConvertTo-Json -Compress)
        if ($jobStatus.state -in @('success','failed')) {
            & ssh.exe -p $remotePort $remote $journalCommand
            if ([int]$LASTEXITCODE -ne 0) { Write-Host 'لاگ systemd فعلاً قابل دریافت نیست؛ نتیجهٔ ثبت‌شده همچنان قابل پیگیری است.' }
            if ($jobStatus.state -eq 'success') { exit 0 } else { exit 1 }
        }
        if ($jobStatus.state -in @('unknown','status_unavailable')) { exit 75 }
        if (-not $Follow) { exit 0 }
        while ($true) {
            Start-Sleep -Seconds $PollSeconds
            try {
                $statusJson = & ssh.exe -p $remotePort $remote $statusCommand
                if ([int]$LASTEXITCODE -ne 0) { throw 'status query failed' }
                $jobStatus = (($statusJson -join "`n") | ConvertFrom-Json -ErrorAction Stop)
            }
            catch {
                Write-Host "اتصال وضعیت قطع شد؛ نتیجهٔ deploy نامعلوم نیست و deploy مجدداً آغاز نمی‌شود. برای پیگیری دوباره: .\scripts\publish.ps1 -JobId $JobId -Follow"
                exit 75
            }
            Write-Host ($jobStatus | ConvertTo-Json -Compress)
            if ($jobStatus.state -in @('success','failed')) {
                & ssh.exe -p $remotePort $remote $journalCommand
                if ([int]$LASTEXITCODE -ne 0) { Write-Host 'لاگ systemd فعلاً قابل دریافت نیست؛ نتیجهٔ ثبت‌شده همچنان قابل پیگیری است.' }
                if ($jobStatus.state -eq 'success') { exit 0 } else { exit 1 }
            }
            if ($jobStatus.state -in @('unknown','status_unavailable')) { exit 75 }
        }
    }

    $remoteUser = $null; $remoteHost = $null; $remotePort = 0; $remoteTool = $null; $remoteConfig = $null; $remote = $null
    $humanAttestationReference = ''
    $humanAttestationChecks = @()
    if (-not $CheckOnly) {
        # This gate runs before tests/package creation, upload and job
        # registration. Only automated Evidence may be refreshed; no job starts.
        $remoteUser = Require-ConfigValue $Config 'RemoteUser'
        $remoteHost = Require-ConfigValue $Config 'RemoteHost'
        $remotePort = [int](Require-ConfigValue $Config 'RemotePort')
        $remoteTool = Require-ConfigValue $Config 'RemoteToolPath'
        $remoteConfig = Require-ConfigValue $Config 'RemoteConfig'
        $remote = "$remoteUser@$remoteHost"
        $evidenceReport = Get-RemoteEvidencePlan $remote $remotePort $remoteTool $remoteConfig $Scope $FeatureModule -RefreshIfStale
        $blockers = Show-EvidenceBlockers $evidenceReport
        if (@($blockers.Automatic).Count -gt 0) {
            throw 'read-only Evidence gate has automatic blockers; no package was built or uploaded'
        }
        if (@($blockers.Human).Count -gt 0) {
            $humanAttestationChecks = @($blockers.Human | ForEach-Object { [string]$_.check })
            $confirmation = Read-OperatorInput 'برای ثبت تأیید انسانی موارد بالا، در یک خط بنویسید: HUMAN_ATTESTATION_CONFIRM <reference غیرمحرمانه>'
            if ($confirmation -notmatch '^HUMAN_ATTESTATION_CONFIRM\s+([A-Za-z0-9._:/-]{1,160})$') {
                throw 'human attestation was not explicitly confirmed; no package was built or uploaded'
            }
            $humanAttestationReference = $Matches[1]
        }
    }
    $syntaxFiles = @('scripts/publish.ps1','scripts/build_release.ps1')
    foreach ($syntaxFile in $syntaxFiles) {
        $tokens = $null; $parseErrors = $null
        [void][System.Management.Automation.Language.Parser]::ParseFile((Join-Path $Root $syntaxFile), [ref]$tokens, [ref]$parseErrors)
        if ($parseErrors.Count -ne 0) { throw "PowerShell syntax invalid: $syntaxFile" }
    }
    Invoke-Step -File $Python -Arguments @('-B','-m','compileall','-q','deploy/release.py','deploy/migrate.py','scripts/deployment_preflight.py','scripts/smoke_release_pipeline.py','scripts/smoke_release_controls.py','scripts/smoke_release_flow.py') -Name 'Python syntax'

    if ($ArchivePath) {
        $archive = (Resolve-Path -LiteralPath $ArchivePath -ErrorAction Stop).Path
        $archiveName = Split-Path -Leaf $archive
        if ($archiveName -notmatch '^advisor24-[A-Za-z0-9._-]+\.zip$') { throw 'Existing release archive name failed safety validation' }
        Add-Type -AssemblyName System.IO.Compression
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $existingBundle = [System.IO.Compression.ZipFile]::OpenRead($archive)
        try {
            $manifestEntry = $existingBundle.GetEntry('release-manifest.json')
            if ($null -eq $manifestEntry) { throw 'Existing release archive has no manifest' }
            $reader = [System.IO.StreamReader]::new($manifestEntry.Open())
            try { $releaseManifest = $reader.ReadToEnd() | ConvertFrom-Json -ErrorAction Stop }
            finally { $reader.Dispose() }
            $version = [string]$releaseManifest.version
        }
        finally { $existingBundle.Dispose() }
        if ($version -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$' -or $archiveName -ne "$version.zip") { throw 'Existing release archive version does not match its manifest' }
    } else {
        $timestamp = Get-Date -Format 'yyyyMMdd-HHmmss'
        $git = (& git -C $Root rev-parse --short=12 HEAD 2>$null)
        if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($git)) { $git = 'nogit' }
        $version = "advisor24-$timestamp-$($git.Trim())"
        $archiveName = "$version.zip"
        $archive = Join-Path $Root $archiveName
    }
    $checksum = "$archive.sha256"

    Write-Host ('Advisor24: اجرای تست‌ها و preflight محلی برای نسخه ' + $version);
    $rawCommands = @($Config['TestCommands'])
    if ($rawCommands.Count -gt 0 -and $rawCommands[0] -is [string]) {
        # A single nested PowerShell array is unwrapped by Import-PowerShellDataFile.
        $commands = @(,([string[]]$rawCommands))
    } else {
        $commands = @($rawCommands)
    }
    Write-Host ('تعداد تست‌های انتشار: ' + $commands.Count);
    if ($commands.Count -eq 0) {
        $commands = @(,([string[]]@('scripts/deployment_preflight.py', '--self-test')))
    }
    if ($Scope -eq 'FEATURE_RELEASE') {
        if ($FeatureModule -eq 'search_pagination') {
            $commands = @(
                @('scripts/test_search_pagination_release.py'),
                @('scripts/smoke_link_source_pagination.py'),
                @('scripts/smoke_property_selection.py'),
                @('scripts/smoke_nightly_link_refresh.py'),
                @('scripts/smoke_release_pipeline.py'),
                @('scripts/smoke_release_controls.py'),
                @('scripts/smoke_release_flow.py'),
                @('scripts/deployment_preflight.py', '--self-test')
            )
        } elseif ($FeatureModule -eq 'ai_chat_crm') {
            $commands = @(
                @('scripts/smoke_release_pipeline.py'),
                @('scripts/smoke_release_controls.py'),
                @('scripts/smoke_release_flow.py'),
                @('scripts/deployment_preflight.py', '--self-test')
            )
        } elseif ($FeatureModule -eq 'ai_chat') {
            $commands = @(
                @('scripts/test_feature_release.py'),
                @('scripts/smoke_release_pipeline.py'),
                @('scripts/smoke_release_controls.py'),
                @('scripts/smoke_release_flow.py'),
                @('scripts/deployment_preflight.py', '--self-test'),
                @('-m', 'unittest', 'scripts.test_ai_chat'),
                @('-m', 'unittest', 'scripts.test_ai_chat_flow', 'scripts.test_ai_chat_sequential'),
                @('scripts/test_ai_chat_ui.py')
            )
        } else {
            throw "Unsupported FEATURE_RELEASE module: $FeatureModule"
        }
        if ($SkipTests) { throw 'Feature releases require all focused tests; SkipTests is not allowed' }
    }
    if ($SkipTests) {
        Write-Host 'Configured test commands were not rerun by explicit operator request.'
    } else {
        Invoke-Step -File 'powershell.exe' -Arguments @('-NoProfile', '-File', (Join-Path $PSScriptRoot 'test_publish_evidence_refresh.ps1')) -Name 'automated Evidence refresh regression'
        Invoke-Step -File $Python -Arguments @('-B', 'scripts/smoke_release_flow.py') -Name 'release flow regression'
        Invoke-Step -File $Python -Arguments @('-B', '-m', 'unittest', 'scripts.test_ai_chat_visit_report') -Name 'AI Chat visit worker regression'
        foreach ($command in $commands) {
            $stepArgs = @('-B') + [string[]]$command
            Invoke-Step -File $Python -Arguments $stepArgs -Name ("test " + ($command -join ' '))
        }
    }

    if (-not $ArchivePath) {
        $builder = Join-Path $PSScriptRoot 'build_release.ps1'
        $buildArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $builder, '-ProjectRoot', $Root, '-OutputPath', $archive, '-Version', $version, '-Scope', $Scope)
        if ($Scope -eq "FEATURE_RELEASE") {
            $buildArgs += '-FeatureModule', $FeatureModule
        }
        Invoke-Step -File 'powershell.exe' -Arguments $buildArgs -Name 'release package'
    } else {
        Write-Host "Using previously built release bundle: $archiveName"
    }
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $bundle = [System.IO.Compression.ZipFile]::OpenRead($archive)
    try {
        $entries = @($bundle.Entries | ForEach-Object FullName)
        $requiredFiles = @('release-manifest.json', 'deploy/release.py', 'scripts/deployment_preflight.py')
        if ($Scope -eq "FULL_RELEASE") {
            $requiredFiles += 'deploy/migrate.py'
        }
        foreach ($required in $requiredFiles) {
            if ($required -notin $entries) { throw "Release package is missing: $required" }
        }
        foreach ($entry in $entries) {
            if ($entry.Contains([string][char]92) -or $entry -match '(^|/)(runtime_data|private_receipts|private_catalogs|private_backups|stories|shared|cache|locks|logs|artifacts|\.ui-work|\.venv)(/|$)' -or $entry -match '(^|/)(\.env|publish\.config\.psd1)$' -or $entry -match '(?i)(^|/)[^/]+\.(bak|db|sqlite|sqlite3)(\..*)?$') {
                throw "Release package contains an invalid or private path"
            }
        }
    }
    finally { $bundle.Dispose() }
    $hash = (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant()
    "$hash *$archiveName" | Set-Content -LiteralPath $checksum -Encoding ASCII
    $validateArgs = @('-B', 'deploy/release.py', 'validate', '--archive', $archive, '--sha256', $checksum, '--release-scope', $Scope)
    if ($Scope -eq 'FEATURE_RELEASE') { $validateArgs += @('--feature-module', $FeatureModule) }
    Invoke-Step -File $Python -Arguments $validateArgs -Name 'local archive allowlist and dependency validation'

    $size = (Get-Item -LiteralPath $archive).Length
    $packageSummary = 'بسته آماده شد: {0} ({1} bytes)' -f $archive, $size
    Write-Host $packageSummary
    Write-Host "SHA-256: $hash"

    if ($CheckOnly) {
        Write-Host "نتیجه بررسی بدون انتشار: PASS؛ هیچ upload، SSH، migration یا restart انجام نشد."
        exit 0
    }

    $remoteUser = Require-ConfigValue $Config 'RemoteUser'
    $remoteHost = Require-ConfigValue $Config 'RemoteHost'
    $remotePort = [int](Require-ConfigValue $Config 'RemotePort')
    $remoteArchiveDir = Require-ConfigValue $Config 'RemoteArchiveDir'
    $remoteTool = Require-ConfigValue $Config 'RemoteToolPath'
    $remoteConfig = Require-ConfigValue $Config 'RemoteConfig'
    if ($archiveName -notmatch '^advisor24-[A-Za-z0-9._-]+\.zip$') { throw 'Generated archive name failed safety validation' }

    $remote = "$remoteUser@$remoteHost"
    $remoteArchive = "$remoteArchiveDir/$archiveName"
    $remoteChecksum = "$remoteArchive.sha256"
    $remoteToolDir = (Split-Path -Parent $remoteTool).Replace([string][char]92, [string][char]47)
    $bootstrap = 'set -e; install -d -m 700 ' + (BashQuote $remoteArchiveDir) + ' && install -d -m 750 ' + (BashQuote $remoteToolDir)
    Invoke-Step -File 'ssh.exe' -Arguments @('-p', $remotePort, $remote, $bootstrap) -Name 'remote release directory'

    Invoke-ScpUpload -Source $archive -Destination "$remote`:$remoteArchiveDir/" -Name 'archive upload'
    Invoke-ScpUpload -Source $checksum -Destination "$remote`:$remoteArchiveDir/" -Name 'checksum upload'
    $localTool = Join-Path $PSScriptRoot '..\deploy\release.py'
    $toolHash = (Get-FileHash -LiteralPath $localTool -Algorithm SHA256).Hash.ToLowerInvariant()
    $temporaryTool = "$remoteTool.new-$version"
    Invoke-ScpUpload -Source $localTool -Destination "$remote`:$temporaryTool" -Name 'temporary release tool upload'
    $activateTool = 'set -e; printf ' + (BashQuote ($toolHash + '  ' + $temporaryTool + "`n")) + ' | sha256sum -c - && python3 ' + (BashQuote $temporaryTool) + ' --help >/dev/null && chmod 750 ' + (BashQuote $temporaryTool) + '; if test -f ' + (BashQuote $remoteTool) + '; then cp -p ' + (BashQuote $remoteTool) + ' ' + (BashQuote ($remoteTool + '.before-' + $version)) + '; fi; mv -T ' + (BashQuote $temporaryTool) + ' ' + (BashQuote $remoteTool)
    Invoke-Step -File 'ssh.exe' -Arguments @('-p', $remotePort, $remote, $activateTool) -Name 'atomic release tool activation'

    if ($humanAttestationChecks.Count -gt 0) {
        # The operator has just confirmed this exact batch. The controller
        # records the attestation with the current topology fingerprint; it
        # does not refresh automated evidence or change migration state.
        $attestCommand = 'python3 ' + (BashQuote $remoteTool) + ' attest-human --config ' + (BashQuote $remoteConfig) + ' --release-version ' + (BashQuote $version) + ' --approval-reference ' + (BashQuote $humanAttestationReference)
        foreach ($checkName in $humanAttestationChecks) {
            $attestCommand += ' --check ' + (BashQuote $checkName)
        }
        Invoke-Step -File 'ssh.exe' -Arguments @('-p', $remotePort, $remote, $attestCommand) -Name 'explicit human Evidence attestation'
    }

    $validateCommand = 'python3 ' + (BashQuote $remoteTool) + ' validate --archive ' + (BashQuote $remoteArchive) + ' --sha256 ' + (BashQuote $remoteChecksum)
    if ($Scope -eq "FEATURE_RELEASE") {
        $validateCommand += ' --release-scope ' + $Scope + ' --feature-module ' + (BashQuote $FeatureModule)
    }
    Invoke-Step -File 'ssh.exe' -Arguments @('-p', $remotePort, $remote, $validateCommand) -Name 'remote package validation'

    # Plan against the real production ledger before registering or starting a
    # job.  A pending migration is the only case that asks the operator for a
    # fresh decision; the exact names, checksums and schema delta are shown in
    # this same invocation, so no second command is needed.
    $planCommand = 'python3 ' + (BashQuote $remoteTool) + ' plan-release --archive ' + (BashQuote $remoteArchive) + ' --sha256 ' + (BashQuote $remoteChecksum) + ' --config ' + (BashQuote $remoteConfig)
    if ($Scope -eq "FEATURE_RELEASE") {
        $planCommand += ' --release-scope ' + $Scope + ' --feature-module ' + (BashQuote $FeatureModule)
    }
    if ($ReviewedWebDropinSha256) {
        if ($Scope -ne 'FEATURE_RELEASE' -or $FeatureModule -notin @('ai_chat', 'ai_chat_crm') -or $ReviewedWebDropinSha256 -cnotmatch '^[0-9a-f]{64}$') { throw 'Reviewed drop-in approval requires ai_chat or ai_chat_crm feature scope and an exact lowercase SHA256' }
        $planCommand += ' --reviewed-web-dropin-sha256 ' + (BashQuote $ReviewedWebDropinSha256)
    }
    $planOutput = & ssh.exe -p $remotePort $remote $planCommand
    if ([int]$LASTEXITCODE -ne 0) { throw 'remote pre-stop migration/schema plan failed' }
    try {
        $releasePlan = (($planOutput -join "`n") | ConvertFrom-Json -ErrorAction Stop)
    }
    catch {
        throw 'remote pre-stop migration/schema plan returned invalid JSON'
    }
    if ($releasePlan.archive_sha256 -ne $hash) { throw 'remote pre-stop plan does not match the uploaded archive' }
    $pendingMigrations = @($releasePlan.pending)
    $migrationApproval = ''
    if ($pendingMigrations.Count -gt 0) {
        Write-Host 'Migration approval is required before production services can stop.'
        Write-Host ('Approval fingerprint: ' + [string]$releasePlan.approval_fingerprint)
        Write-Host 'Pending additive migrations:'
        foreach ($migrationName in $pendingMigrations) {
            $checksumProperty = $releasePlan.checksums.PSObject.Properties[$migrationName]
            $checksumValue = if ($null -eq $checksumProperty) { '<missing>' } else { [string]$checksumProperty.Value }
            Write-Host ('  ' + $migrationName + ' checksum=' + $checksumValue)
        }
        $missingJson = ($releasePlan.missing | ConvertTo-Json -Compress)
        if (-not [string]::IsNullOrWhiteSpace($missingJson) -and $missingJson -ne '{}') {
            Write-Host ('Schema delta: ' + $missingJson)
        }
        if ($MigrationApprovalReference) {
            if ($MigrationApprovalFingerprint -ne [string]$releasePlan.approval_fingerprint) {
                throw 'migration approval fingerprint does not match the live production plan; no production service was stopped'
            }
            $migrationApproval = $MigrationApprovalReference
        } else {
            $migrationApproval = Read-OperatorInput 'Enter a fresh non-secret approval reference to continue, or leave empty to cancel'
        }
        if ([string]::IsNullOrWhiteSpace($migrationApproval)) { throw 'migration approval was not provided; no production service was stopped' }
        if ($migrationApproval -notmatch '^[A-Za-z0-9._:/-]{1,120}$') { throw 'migration approval reference is invalid; no production service was stopped' }
    } elseif ($MigrationApprovalReference) {
        throw 'migration approval was provided but the live plan has no pending migrations'
    }

    # The archive digest makes this ID stable for the exact release bytes;
    # reconnecting never needs to invent a second deployment identity.
    $jobId = "$version-$($hash.Substring(0,12))"
    $jobUnit = "advisor24-release-$jobId.service"
    $jobRoot = Join-Path $env:LOCALAPPDATA 'Advisor24\publish-jobs'
    New-Item -ItemType Directory -Path $jobRoot -Force | Out-Null
    $jobRecord = [ordered]@{ job_id = $jobId; unit = $jobUnit; archive = $archiveName; created_utc = [DateTime]::UtcNow.ToString('o') }
    $jobRecordPath = Join-Path $jobRoot ($jobId + '.json')
    $utf8NoBom = [System.Text.UTF8Encoding]::new($false)
    [System.IO.File]::WriteAllText($jobRecordPath, (($jobRecord | ConvertTo-Json -Compress) + [Environment]::NewLine), $utf8NoBom)
    Write-Host "DEPLOY_JOB_ID: $jobId"
    Write-Host "برای پیگیری همین انتشار: .\scripts\publish.ps1 -JobId $jobId -Follow"

    $remoteArgs = 'deploy-job --job-id ' + (BashQuote $jobId) + ' --archive ' + (BashQuote $remoteArchive) + ' --sha256 ' + (BashQuote $remoteChecksum) + ' --config ' + (BashQuote $remoteConfig)
    if ($ReviewedWebDropinSha256) { $remoteArgs += ' --reviewed-web-dropin-sha256 ' + (BashQuote $ReviewedWebDropinSha256) }
    if ($Scope -eq "FEATURE_RELEASE") {
        $remoteArgs += ' --release-scope ' + $Scope + ' --feature-module ' + (BashQuote $FeatureModule)
    }
    if ($pendingMigrations.Count -gt 0) {
        $remoteArgs += ' --apply-migrations --migration-approval ' + (BashQuote $migrationApproval)
    }
    $unitCheck = 'systemctl show ' + (BashQuote $jobUnit) + ' -p LoadState --value'
    $priorUnit = & ssh.exe -p $remotePort $remote $unitCheck
    if ([int]$LASTEXITCODE -ne 0) { throw 'Could not verify deployment unit is unused' }
    if (($priorUnit -join '').Trim() -ne 'not-found') { throw 'Deployment unit already exists; refusing to start a duplicate' }
    $worker = '/usr/bin/python3 ' + (BashQuote $remoteTool) + ' ' + $remoteArgs
    $startCommand = 'systemd-run --quiet --no-block --unit=' + (BashQuote $jobUnit) + ' --property=Type=oneshot --property=RemainAfterExit=yes --property=WorkingDirectory=' + (BashQuote $remoteToolDir) + ' --property=StandardOutput=journal --property=StandardError=journal -- ' + $worker
    try {
        Invoke-Step -File 'ssh.exe' -Arguments @('-p', $remotePort, $remote, $startCommand) -Name 'deployment job submission'
    }
    catch {
        # systemd-run can have accepted the job just before SSH loses its
        # response. Probe the same immutable unit once; never submit again.
        $acceptedUnit = & ssh.exe -p $remotePort $remote $unitCheck
        if ([int]$LASTEXITCODE -eq 0 -and ($acceptedUnit -join '').Trim() -ne 'not-found') {
            $script:FailureCode = 1
            Write-Host "پاسخ ثبت job از SSH قطع شد؛ همان JobId پذیرفته شده است: $jobId"
        }
        else {
            throw "ثبت job تأیید نشد؛ برای جلوگیری از انتشار تکراری، همان JobId را بررسی کنید: $jobId"
        }
    }
    if ($Follow) {
        Write-Host 'در حال پیگیری همان job ثبت‌شده؛ هیچ deploy دیگری آغاز نمی‌شود.'
        $statusCommand = 'python3 ' + (BashQuote $remoteTool) + ' job-status --config ' + (BashQuote $remoteConfig) + ' --job-id ' + (BashQuote $jobId)
        $journalCommand = 'journalctl -u ' + (BashQuote $jobUnit) + ' -n 80 --no-pager'
        while ($true) {
            Start-Sleep -Seconds $PollSeconds
            try {
                $statusJson = & ssh.exe -p $remotePort $remote $statusCommand
                if ([int]$LASTEXITCODE -ne 0) { throw 'status query failed' }
                $jobStatus = (($statusJson -join "`n") | ConvertFrom-Json -ErrorAction Stop)
            }
            catch {
                Write-Host "اتصال وضعیت قطع شد؛ deploy مجدداً آغاز نمی‌شود. برای پیگیری دوباره: .\scripts\publish.ps1 -JobId $jobId -Follow"
                exit 75
            }
            Write-Host ($jobStatus | ConvertTo-Json -Compress)
            if ($jobStatus.state -in @('success','failed')) {
                & ssh.exe -p $remotePort $remote $journalCommand
                if ([int]$LASTEXITCODE -ne 0) { Write-Host 'لاگ systemd فعلاً قابل دریافت نیست؛ نتیجهٔ نهایی در job registry باقی می‌ماند.' }
                if ($jobStatus.state -eq 'success') { exit 0 } else { exit 1 }
            }
            if ($jobStatus.state -in @('unknown','status_unavailable')) { exit 75 }
        }
    }
    Write-Host 'Job ثبت شد؛ پذیرش systemd به‌تنهایی موفقیت انتشار نیست. از فرمان پیگیری بالا استفاده کنید.'
    exit 0
}
catch {
    [Console]::Error.WriteLine("انتشار متوقف شد: " + $_.Exception.Message)
    exit ([Math]::Max(1, $script:FailureCode))
}

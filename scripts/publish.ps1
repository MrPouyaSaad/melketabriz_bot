[CmdletBinding()]
param(
    [switch]$CheckOnly,
    [switch]$ApplyMigrations,
    [string]$ConfigFile = (Join-Path $PSScriptRoot 'publish.config.psd1')
)

$ErrorActionPreference = 'Stop'
$script:FailureCode = 1
$Root = (Resolve-Path -LiteralPath (Split-Path -Parent $PSScriptRoot)).Path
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

try {
    if (-not (Test-Path -LiteralPath $ConfigFile -PathType Leaf)) {
        throw "Configuration not found. Copy scripts/publish.config.psd1.example to scripts/publish.config.psd1."
    }
    $Config = Import-PowerShellDataFile -LiteralPath $ConfigFile
    $pythonSetting = [string]$Config['Python']
    if ([string]::IsNullOrWhiteSpace($pythonSetting)) { $pythonSetting = '.venv/Scripts/python.exe' }
    $Python = Join-Path $Root $pythonSetting
    if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw "Python environment not found: $Python" }
    $syntaxFiles = @('scripts/publish.ps1','scripts/build_release.ps1')
    foreach ($syntaxFile in $syntaxFiles) {
        $tokens = $null; $parseErrors = $null
        [void][System.Management.Automation.Language.Parser]::ParseFile((Join-Path $Root $syntaxFile), [ref]$tokens, [ref]$parseErrors)
        if ($parseErrors.Count -ne 0) { throw "PowerShell syntax invalid: $syntaxFile" }
    }
    Invoke-Step -File $Python -Arguments @('-B','-m','compileall','-q','deploy/release.py','deploy/migrate.py','scripts/deployment_preflight.py','scripts/smoke_release_pipeline.py','scripts/smoke_release_controls.py') -Name 'Python syntax'

    $timestamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $git = (& git -C $Root rev-parse --short=12 HEAD 2>$null)
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($git)) { $git = 'nogit' }
    $version = "advisor24-$timestamp-$($git.Trim())"
    $archiveName = "$version.zip"
    $archive = Join-Path $Root $archiveName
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
    foreach ($command in $commands) {
        $stepArgs = @('-B') + [string[]]$command
        Invoke-Step -File $Python -Arguments $stepArgs -Name ("test " + ($command -join ' '))
    }

    $builder = Join-Path $PSScriptRoot 'build_release.ps1'
    Invoke-Step -File 'powershell.exe' -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $builder, '-ProjectRoot', $Root, '-OutputPath', $archive, '-Version', $version) -Name 'release package'
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $bundle = [System.IO.Compression.ZipFile]::OpenRead($archive)
    try {
        $entries = @($bundle.Entries | ForEach-Object FullName)
        foreach ($required in @('release-manifest.json', 'deploy/release.py', 'deploy/migrate.py', 'scripts/deployment_preflight.py')) {
            if ($required -notin $entries) { throw "Release package is missing: $required" }
        }
        foreach ($entry in $entries) {
            if ($entry.Contains([string][char]92) -or $entry -match '(^|/)(runtime_data|private_receipts|private_catalogs|private_backups|stories|shared|cache|locks|logs|artifacts|\.ui-work|\.venv)(/|$)' -or $entry -match '(^|/)(\.env|publish\.config\.psd1)$') {
                throw "Release package contains an invalid or private path"
            }
        }
    }
    finally { $bundle.Dispose() }
    $hash = (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant()
    "$hash *$archiveName" | Set-Content -LiteralPath $checksum -Encoding ASCII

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

    Invoke-Step -File 'scp.exe' -Arguments @('-P', $remotePort, '--', $archive, "$remote`:$remoteArchiveDir/") -Name 'archive upload'
    Invoke-Step -File 'scp.exe' -Arguments @('-P', $remotePort, '--', $checksum, "$remote`:$remoteArchiveDir/") -Name 'checksum upload'
    $localTool = Join-Path $PSScriptRoot '..\deploy\release.py'
    $toolHash = (Get-FileHash -LiteralPath $localTool -Algorithm SHA256).Hash.ToLowerInvariant()
    $temporaryTool = "$remoteTool.new-$version"
    Invoke-Step -File 'scp.exe' -Arguments @('-P', $remotePort, '--', $localTool, "$remote`:$temporaryTool") -Name 'temporary release tool upload'
    $activateTool = 'set -e; printf ' + (BashQuote ($toolHash + '  ' + $temporaryTool + "`n")) + ' | sha256sum -c - && python3 ' + (BashQuote $temporaryTool) + ' --help >/dev/null && chmod 750 ' + (BashQuote $temporaryTool) + ' && mv -T ' + (BashQuote $temporaryTool) + ' ' + (BashQuote $remoteTool)
    Invoke-Step -File 'ssh.exe' -Arguments @('-p', $remotePort, $remote, $activateTool) -Name 'atomic release tool activation'

    $remoteArgs = 'deploy --archive ' + (BashQuote $remoteArchive) + ' --sha256 ' + (BashQuote $remoteChecksum) + ' --config ' + (BashQuote $remoteConfig)
    if ($ApplyMigrations -or $Config['ApplyMigrations'] -eq $true) {
        $approval = [string]$Config['MigrationApproval']
        if ([string]::IsNullOrWhiteSpace($approval)) { throw 'ApplyMigrations requires non-secret MigrationApproval in the local config' }
        $remoteArgs += ' --apply-migrations --migration-approval ' + (BashQuote $approval)
    }
    $remoteCommand = 'python3 ' + (BashQuote $remoteTool) + ' ' + $remoteArgs
    Invoke-Step -File 'ssh.exe' -Arguments @('-p', $remotePort, $remote, $remoteCommand) -Name 'remote deployment'

    Write-Host 'نتیجهٔ انتشار: موفق'
    Write-Host ('نسخه: ' + $version)
    Write-Host 'سلامت HTTPS، دیتابیس، storage، worker، reporter، timer و فایل‌های Mini App تأیید شد.'
    Write-Host 'بازگشت تنها با backup و schema سازگار مجاز است.'
    exit 0
}
catch {
    [Console]::Error.WriteLine("انتشار متوقف شد: " + $_.Exception.Message)
    exit ([Math]::Max(1, $script:FailureCode))
}
